import json
import logging
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path

from langchain_community.retrievers import BM25Retriever
from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings

from app.core.config import Settings, get_settings
from app.core.errors import IndexMissingError, RetrievalUnavailableError
from app.core.llm import openai_client_options
from app.rag.faiss_index import (
    assert_faiss_index_exists,
    fingerprint_index,
    load_documents_from_faiss_store,
    load_trusted_faiss_store,
)
from app.rag.models import RetrievedDocument
from app.rag.policy import (
    is_food_delivery_question,
    is_study_device_question,
    score_food_delivery_document,
    score_study_device_document,
)
from app.rag.query_preprocessing import (
    classify_retrieval_intent,
    expand_synonyms,
    normalize_for_retrieval,
)

logger = logging.getLogger(__name__)

DEFAULT_RETRIEVAL_CANDIDATE_K = 20
DEFAULT_RETRIEVAL_RRF_K = 60
INDEX_UNREADABLE_MESSAGE = "FAISS 인덱스를 읽을 수 없습니다."

RetrieveDocuments = Callable[[str], list[RetrievedDocument]]

# 검색기는 요청들이 함께 쓰므로 실패 기록을 검색기에 두지 않고 요청(컨텍스트)마다 따로 둔다.
_search_failures: ContextVar[list[str] | None] = ContextVar("search_failures", default=None)


@contextmanager
def track_search_failures() -> Iterator[list[str]]:
    """블록 안에서 실패한 검색을 모은다. 비어 있지 않으면 결과가 있어도 일부가 빠진 것이다."""
    failures: list[str] = []
    token = _search_failures.set(failures)
    try:
        yield failures
    finally:
        _search_failures.reset(token)


def _record_search_failure(name: str) -> None:
    failures = _search_failures.get()
    if failures is not None:
        failures.append(name)


def tokenize_for_bm25(text: str) -> list[str]:
    """한글은 2글자 단위로 쪼개 BM25가 조사·어미 차이("노래방에서" vs "노래방")에도 맞도록 한다.

    공백 분리만 쓰면 조사가 붙은 질문 토큰이 안내책자 표의 업종명과 일치하지 않는다.
    """
    tokens: list[str] = []
    for word in re.findall(r"[가-힣]+|[0-9a-z]+", text.lower()):
        if word[0].isascii() or len(word) == 1:
            tokens.append(word)
        else:
            tokens.extend(word[i : i + 2] for i in range(len(word) - 1))
    return tokens


def retrieved_document_from_rank(document: Document, rank: int) -> RetrievedDocument:
    return RetrievedDocument(document=document, score=max(0.0, 1.0 - (rank * 0.01)))


def clone_with_retrieved_query(
    retrieved_document: RetrievedDocument,
    query: str,
) -> RetrievedDocument:
    document = retrieved_document.document
    return RetrievedDocument(
        document=Document(
            page_content=document.page_content,
            metadata={**document.metadata, "retrieved_by_query": query},
        ),
        score=retrieved_document.score,
    )


def normalize_retrieved_documents(
    documents: list[RetrievedDocument] | list[Document],
) -> list[RetrievedDocument]:
    normalized: list[RetrievedDocument] = []
    for rank, item in enumerate(documents):
        if isinstance(item, RetrievedDocument):
            normalized.append(item)
        else:
            normalized.append(retrieved_document_from_rank(item, rank))
    return normalized


def document_key(document: Document, fallback: str) -> str:
    return str(document.metadata.get("chunk_id") or document.page_content or fallback)


def rrf_merge_documents(
    bm25_docs: list[Document],
    vector_docs: list[Document],
    *,
    alpha: float = 0.5,
    rrf_k: int = DEFAULT_RETRIEVAL_RRF_K,
    top_n: int = DEFAULT_RETRIEVAL_CANDIDATE_K,
) -> list[Document]:
    scores: dict[str, float] = {}
    documents_by_key: dict[str, Document] = {}

    for source, weight, documents in (
        ("bm25", alpha, bm25_docs),
        ("vector", 1 - alpha, vector_docs),
    ):
        for rank, document in enumerate(documents):
            key = document_key(document, f"{source}-{rank}")
            scores[key] = scores.get(key, 0.0) + weight * (1 / (rrf_k + rank + 1))
            documents_by_key.setdefault(key, document)

    ranked_keys = sorted(scores, key=lambda key: scores[key], reverse=True)
    return [documents_by_key[key] for key in ranked_keys[:top_n]]


def retrieve_bm25_expanded(
    question: str,
    bm25_retriever,
    *,
    candidate_k: int = DEFAULT_RETRIEVAL_CANDIDATE_K,
) -> list[Document]:
    bm25_retriever.k = candidate_k
    deduped: dict[str, Document] = {}
    for query in expand_synonyms(question):
        for rank, document in enumerate(bm25_retriever.invoke(query)):
            key = document_key(document, f"bm25-{query}-{rank}")
            deduped.setdefault(key, document)
    return list(deduped.values())


def _search_or_none(name: str, search: Callable[[], list[Document]]) -> list[Document] | None:
    """검색이 실패하면 로그를 남기고 None을 돌려준다. 결과가 없는 것([])과 구분한다."""
    try:
        return search()
    except Exception as exc:
        # 오류 문구에는 키 일부나 질문이 섞일 수 있어 종류만 남긴다.
        logger.warning("%s 검색 실패: %s", name, type(exc).__name__)
        _record_search_failure(name)
        return None


@dataclass(frozen=True)
class HybridRRFRetriever:
    bm25_retriever: object | None
    vector_retriever: object | None
    top_k: int
    candidate_k: int = DEFAULT_RETRIEVAL_CANDIDATE_K
    rrf_k: int = DEFAULT_RETRIEVAL_RRF_K
    # 메모리에 올린 인덱스의 식별값. 검색 캐시를 인덱스별로 나눌 때 쓴다.
    index_id: str = ""

    def invoke(self, question: str) -> list[Document]:
        normalized = normalize_for_retrieval(question)
        intent = classify_retrieval_intent(normalized)
        bm25_docs = vector_docs = None
        if self.bm25_retriever is not None:
            bm25_docs = _search_or_none(
                "키워드(BM25)",
                lambda: retrieve_bm25_expanded(normalized, self.bm25_retriever, candidate_k=self.candidate_k),
            )
        if self.vector_retriever is not None:
            vector_docs = _search_or_none("벡터(FAISS)", lambda: self.vector_retriever.invoke(normalized))

        # 한쪽이라도 검색에 성공했으면 그 결과로 답한다.
        if bm25_docs is None and vector_docs is None:
            raise RetrievalUnavailableError("PDF 검색 backend를 사용할 수 없습니다.")

        return rrf_merge_documents(
            bm25_docs or [],
            vector_docs or [],
            alpha=intent.alpha,
            rrf_k=self.rrf_k,
            top_n=max(self.top_k, self.candidate_k),
        )[: self.top_k]


def expand_to_parent(item: RetrievedDocument) -> RetrievedDocument:
    """검색된 작은 청크를 답변용 부모 절 원문으로 바꾼다. chunk_id는 부모 ID가 된다."""
    metadata = item.document.metadata
    if not metadata.get("parent_id"):
        return item
    parent_metadata = {key: value for key, value in metadata.items() if key != "parent_text"}
    parent_metadata |= {"chunk_id": metadata["parent_id"], "matched_chunk_id": metadata.get("chunk_id")}
    return item.model_copy(
        update={"document": Document(page_content=metadata["parent_text"], metadata=parent_metadata)}
    )


def _search_each_query(
    search_queries: list[str],
    retrieve_documents: RetrieveDocuments,
    per_query_k: int,
) -> list[list[RetrievedDocument]]:
    documents_by_query: list[list[RetrievedDocument]] = []
    for query in search_queries:
        try:
            documents = normalize_retrieved_documents(retrieve_documents(query))
        except RetrievalUnavailableError:
            _record_search_failure("확장 질의")
            continue
        documents_by_query.append(
            [clone_with_retrieved_query(item, query) for item in documents[:per_query_k]]
        )

    if search_queries and not documents_by_query:
        raise RetrievalUnavailableError("모든 확장 질의의 PDF 검색이 실패했습니다.")
    return documents_by_query


def _merge_into_parents(documents_by_query: list[list[RetrievedDocument]]) -> list[RetrievedDocument]:
    """질의별 결과를 순위대로 번갈아 놓고, 부모 절로 바꾼 뒤 같은 청크를 하나로 합친다."""
    merged: dict[str, RetrievedDocument] = {}
    for same_rank in zip_longest(*documents_by_query):
        for item in same_rank:
            if item is not None:
                parent = expand_to_parent(item)
                merged.setdefault(document_key(parent.document, ""), parent)
    return list(merged.values())


def _prioritize_for_question(question: str, documents: list[RetrievedDocument]) -> list[RetrievedDocument]:
    if is_food_delivery_question(question):
        score = score_food_delivery_document
    elif is_study_device_question(question):
        score = score_study_device_document
    else:
        return documents
    return sorted(documents, key=lambda item: score(item.document), reverse=True)


def retrieve_with_queries(
    question: str,
    search_queries: list[str],
    retrieve_documents: RetrieveDocuments,
    max_docs: int = 8,
    per_query_k: int = 5,
) -> list[RetrievedDocument]:
    documents_by_query = _search_each_query(search_queries, retrieve_documents, per_query_k)
    # 작게 찾고 크게 읽기: 같은 부모를 먼저 합친 뒤 max_docs를 자른다.
    # 그래야 업종 48개 같은 작은 형제 청크가 상위 자리를 다 차지하지 않는다. 부모가 없는 인덱스는 그대로다.
    merged = _merge_into_parents(documents_by_query)
    return _prioritize_for_question(question, merged)[:max_docs]


def create_ensemble_retriever(settings: Settings | None = None) -> HybridRRFRetriever:
    resolved_settings = settings or get_settings()
    candidate_k = resolved_settings.retrieval_candidate_k
    try:
        index_dir = assert_faiss_index_exists(Path(resolved_settings.faiss_index_dir))
    except IndexMissingError as exc:
        logger.warning("FAISS 인덱스가 없어 PDF 검색을 할 수 없음")
        raise IndexMissingError(
            "FAISS 인덱스가 없습니다. 먼저 python -m app.indexing.index_pdf를 실행하세요."
        ) from exc
    except RetrievalUnavailableError as exc:
        # 신뢰 경계를 벗어나거나 예상 파일이 아니면 위험한 역직렬화를 시도하지 않는다.
        logger.warning("FAISS 인덱스 사용 거부: %s", exc)
        raise RetrievalUnavailableError(INDEX_UNREADABLE_MESSAGE) from exc

    try:
        embeddings = OpenAIEmbeddings(
            model=resolved_settings.openai_embedding_model,
            **openai_client_options(resolved_settings),
        )
        index_id = fingerprint_index(index_dir)
        vector_store = load_trusted_faiss_store(index_dir, embeddings)
        vector_retriever = vector_store.as_retriever(search_kwargs={"k": candidate_k})
        try:
            bm25_documents = load_documents_from_faiss_store(vector_store)
        except IndexMissingError:
            logger.warning("FAISS 인덱스에 문서가 없어 키워드(BM25) 검색 없이 벡터 검색만 사용")
            bm25_documents = []
    except Exception as exc:
        # 손상되거나 호환되지 않는 FAISS 파일은 사용하지 않는다.
        logger.warning("FAISS 인덱스 로드 실패: %s", type(exc).__name__)
        raise RetrievalUnavailableError(INDEX_UNREADABLE_MESSAGE) from exc

    bm25_retriever = None
    if bm25_documents:
        bm25_retriever = BM25Retriever.from_documents(bm25_documents, preprocess_func=tokenize_for_bm25)
        bm25_retriever.k = candidate_k

    return HybridRRFRetriever(
        bm25_retriever=bm25_retriever,
        vector_retriever=vector_retriever,
        top_k=resolved_settings.retrieval_top_k,
        candidate_k=candidate_k,
        rrf_k=resolved_settings.retrieval_rrf_k,
        index_id=index_id,
    )


# 검색기는 FAISS 로드와 BM25 생성에 수 초가 걸려 프로세스당 한 번 만들어 재사용한다.
# 인덱스 파일을 다시 만들면 서버를 재시작해야 반영된다. 생성이 실패하면 저장하지 않아 다음 요청에서 다시 시도한다.
_SHARED_RETRIEVERS: dict[tuple, HybridRRFRetriever] = {}
_SHARED_RETRIEVERS_LOCK = threading.Lock()


def get_shared_retriever(settings: Settings) -> HybridRRFRetriever:
    key = (
        str(settings.faiss_index_dir),
        settings.openai_embedding_model,
        settings.retrieval_top_k,
        settings.retrieval_candidate_k,
        settings.retrieval_rrf_k,
    )
    # 서버 시작 직후 동시 요청이 각자 인덱스를 읽지 않도록 생성 구간만 잠근다.
    with _SHARED_RETRIEVERS_LOCK:
        if key not in _SHARED_RETRIEVERS:
            _SHARED_RETRIEVERS[key] = create_ensemble_retriever(settings)
        return _SHARED_RETRIEVERS[key]


def search_cache_key(question: str, settings: Settings) -> str:
    """같은 인덱스와 검색 설정으로 찾은 결과만 다시 쓰게 하는 캐시 키.

    디스크가 아니라 메모리의 인덱스 기준이다. 재시작 전에는 디스크의 인덱스가 바뀌어도 이전 인덱스로 검색한다.
    """
    return json.dumps(
        [
            question.strip(),
            get_shared_retriever(settings).index_id,
            settings.openai_embedding_model,
            settings.retrieval_top_k,
            settings.retrieval_candidate_k,
            settings.retrieval_rrf_k,
        ],
        ensure_ascii=False,
    )


def retrieve_pdf_documents_with_ensemble(
    question: str,
    settings: Settings | None = None,
) -> list[RetrievedDocument]:
    resolved_settings = settings or get_settings()
    retriever = get_shared_retriever(resolved_settings)
    documents = retriever.invoke(question)[: resolved_settings.retrieval_top_k]
    return normalize_retrieved_documents(documents)

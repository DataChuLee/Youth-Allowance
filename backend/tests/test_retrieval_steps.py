"""PDF 검색 단계의 동작을 고정한다: 검색기 조립, 한쪽 검색 실패, 확장 질의 결과 합치기."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.documents import Document

from app.core.errors import IndexMissingError, RetrievalUnavailableError
from app.rag import retrieval
from app.rag.models import RetrievedDocument
from app.rag.retrieval import (
    HybridRRFRetriever,
    create_ensemble_retriever,
    retrieve_with_queries,
)

SETTINGS = SimpleNamespace(
    openai_api_key="test-key",
    llm_timeout_seconds=30,
    llm_max_retries=1,
    openai_embedding_model="test-embedding-model",
    faiss_index_dir=Path("index"),
    retrieval_top_k=3,
    retrieval_candidate_k=7,
    retrieval_rrf_k=11,
)


def make_document(chunk_id: str, text: str = "본문") -> Document:
    return Document(page_content=text, metadata={"chunk_id": chunk_id})


def ids(items: list) -> list[str]:
    return [getattr(item, "document", item).metadata["chunk_id"] for item in items]


class FakeSearch:
    def __init__(self, *documents: Document, error: Exception | None = None) -> None:
        self.documents = list(documents)
        self.error = error
        self.k = 0

    def invoke(self, _query: str) -> list[Document]:
        if self.error:
            raise self.error
        return self.documents


@pytest.fixture
def index(monkeypatch):
    """검증을 통과한 인덱스가 store를 돌려주는 상태로 만든다."""
    vector = FakeSearch(make_document("vector"))
    store = SimpleNamespace(docstore=SimpleNamespace(_dict={}), as_retriever=lambda **_kwargs: vector)
    monkeypatch.setattr(retrieval, "OpenAIEmbeddings", lambda **_kwargs: object())
    monkeypatch.setattr(retrieval, "assert_faiss_index_exists", lambda path: path)
    monkeypatch.setattr(retrieval, "fingerprint_index", lambda _path: "index-id")
    monkeypatch.setattr(retrieval, "load_trusted_faiss_store", lambda _path, _embeddings: store)
    return SimpleNamespace(store=store, vector=vector)


def test_ensemble_uses_both_searches_with_settings(index) -> None:
    index.store.docstore._dict = {"1": make_document("doc")}

    retriever = create_ensemble_retriever(SETTINGS)

    assert retriever.vector_retriever is index.vector
    assert ids(retriever.bm25_retriever.docs) == ["doc"]
    assert retriever.bm25_retriever.k == 7
    assert (retriever.top_k, retriever.candidate_k, retriever.rrf_k) == (3, 7, 11)


def test_ensemble_uses_vector_search_only_when_docstore_is_empty(index) -> None:
    retriever = create_ensemble_retriever(SETTINGS)

    assert retriever.vector_retriever is index.vector
    assert retriever.bm25_retriever is None


def fail(error: Exception):
    def raise_error(*_args, **_kwargs):
        raise error

    return raise_error


@pytest.mark.parametrize(
    ("broken", "error", "expected", "message"),
    [
        ("assert_faiss_index_exists", IndexMissingError("x"), IndexMissingError, "app.indexing.index_pdf"),
        ("assert_faiss_index_exists", RetrievalUnavailableError("x"), RetrievalUnavailableError, "읽을 수 없습니다"),
        ("load_trusted_faiss_store", ValueError("x"), RetrievalUnavailableError, "읽을 수 없습니다"),
        ("load_trusted_faiss_store", IndexMissingError("x"), RetrievalUnavailableError, "읽을 수 없습니다"),
        ("OpenAIEmbeddings", ValueError("x"), RetrievalUnavailableError, "읽을 수 없습니다"),
        ("load_documents_from_faiss_store", ValueError("x"), RetrievalUnavailableError, "읽을 수 없습니다"),
    ],
)
def test_ensemble_reports_why_index_cannot_be_used(index, monkeypatch, broken, error, expected, message) -> None:
    monkeypatch.setattr(retrieval, broken, fail(error))

    with pytest.raises(expected, match=message):
        create_ensemble_retriever(SETTINGS)


@pytest.mark.parametrize(
    ("bm25", "vector", "expected"),
    [
        (FakeSearch(error=RuntimeError()), FakeSearch(make_document("v")), ["v"]),
        (None, FakeSearch(make_document("v")), ["v"]),
        (FakeSearch(make_document("b")), None, ["b"]),
        (FakeSearch(), FakeSearch(error=RuntimeError()), []),
        (FakeSearch(error=RuntimeError()), None, None),
        (None, None, None),
    ],
)
def test_hybrid_search_fails_only_when_no_search_succeeds(bm25, vector, expected) -> None:
    retriever = HybridRRFRetriever(bm25_retriever=bm25, vector_retriever=vector, top_k=5)

    if expected is None:
        with pytest.raises(RetrievalUnavailableError):
            retriever.invoke("신청 자격")
    else:
        assert ids(retriever.invoke("신청 자격")) == expected


def test_hybrid_search_cuts_merged_results_to_top_k() -> None:
    bm25 = FakeSearch(make_document("b1"), make_document("b2"))
    vector = FakeSearch(make_document("v1"), make_document("v2"))

    results = HybridRRFRetriever(bm25_retriever=bm25, vector_retriever=vector, top_k=3, candidate_k=9).invoke("신청 자격")

    assert len(results) == 3
    assert bm25.k == 9


@pytest.mark.parametrize(("top_k", "candidate_k", "top_n"), [(3, 9, 9), (9, 3, 9)])
def test_hybrid_search_merges_with_question_weight_and_settings(monkeypatch, top_k, candidate_k, top_n) -> None:
    merged_with: dict[str, object] = {}
    monkeypatch.setattr(retrieval, "classify_retrieval_intent", lambda _question: SimpleNamespace(alpha=0.9))
    monkeypatch.setattr(retrieval, "rrf_merge_documents", lambda *_docs, **options: merged_with.update(options) or [])

    HybridRRFRetriever(FakeSearch(), FakeSearch(), top_k=top_k, candidate_k=candidate_k, rrf_k=11).invoke("신청 자격")

    assert merged_with == {"alpha": 0.9, "rrf_k": 11, "top_n": top_n}


def search_from(results: dict[str, list[Document] | Exception]):
    def search(query: str) -> list[RetrievedDocument]:
        found = results[query]
        if isinstance(found, Exception):
            raise found
        return found

    return search


def test_queries_skip_unavailable_searches() -> None:
    search = search_from({"a": RetrievalUnavailableError("x"), "b": [make_document("1")]})

    results = retrieve_with_queries("질문", ["a", "b"], search)

    assert ids(results) == ["1"]
    assert results[0].document.metadata["retrieved_by_query"] == "b"


def test_queries_fail_when_every_search_is_unavailable() -> None:
    search = search_from({"a": RetrievalUnavailableError("x"), "b": RetrievalUnavailableError("x")})

    with pytest.raises(RetrievalUnavailableError, match="모든 확장 질의"):
        retrieve_with_queries("질문", ["a", "b"], search)


def test_queries_do_not_hide_missing_index() -> None:
    with pytest.raises(IndexMissingError):
        retrieve_with_queries("질문", ["a"], search_from({"a": IndexMissingError("x")}))


def test_queries_interleave_uneven_results_and_apply_limits() -> None:
    search = search_from(
        {
            "a": [make_document(f"a{n}") for n in range(4)],
            "b": [make_document("b0")],
            "c": [],
        }
    )

    assert ids(retrieve_with_queries("질문", ["a", "b", "c"], search, per_query_k=3)) == ["a0", "b0", "a1", "a2"]
    assert ids(retrieve_with_queries("질문", ["a", "b", "c"], search, max_docs=2)) == ["a0", "b0"]


@pytest.mark.parametrize(
    ("question", "relevant"),
    [
        ("배달앱으로 음식 주문해도 돼?", "식비 생활비"),
        ("노트북 사도 돼?", "태블릿 노트북 의자"),
    ],
)
def test_queries_move_relevant_documents_first_before_limit(question, relevant) -> None:
    documents = [make_document("x", "기타"), make_document("y", "기타"), make_document("hit", relevant)]
    search = search_from({"a": documents})

    assert ids(retrieve_with_queries(question, ["a"], search, max_docs=2)) == ["hit", "x"]
    assert ids(retrieve_with_queries("신청 자격", ["a"], search, max_docs=2)) == ["x", "y"]


def test_no_queries_return_no_documents() -> None:
    assert retrieve_with_queries("질문", [], search_from({})) == []


def test_first_hit_is_kept_when_queries_find_the_same_document() -> None:
    search = search_from({"a": [make_document("same", "먼저")], "b": [make_document("same", "나중")]})

    results = retrieve_with_queries("질문", ["a", "b"], search)

    assert [item.document.page_content for item in results] == ["먼저"]
    assert results[0].document.metadata["retrieved_by_query"] == "a"


def warnings_from(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == retrieval.logger.name and r.levelname == "WARNING"]


SECRET_ERROR = RuntimeError("Incorrect API key provided: sk-secret, 질문: 신청 자격")


@pytest.mark.parametrize(
    ("bm25", "vector", "failed"),
    [
        (FakeSearch(error=SECRET_ERROR), FakeSearch(make_document("v")), ["키워드(BM25)"]),
        (FakeSearch(make_document("b")), FakeSearch(error=SECRET_ERROR), ["벡터(FAISS)"]),
        (FakeSearch(error=SECRET_ERROR), FakeSearch(error=SECRET_ERROR), ["키워드(BM25)", "벡터(FAISS)"]),
        (FakeSearch(), FakeSearch(), []),
    ],
)
def test_failed_search_is_logged_without_error_details(caplog, bm25, vector, failed) -> None:
    retriever = HybridRRFRetriever(bm25_retriever=bm25, vector_retriever=vector, top_k=5)

    try:
        retriever.invoke("신청 자격")
    except RetrievalUnavailableError:
        pass

    # 오류 문구에는 키 일부나 질문이 섞일 수 있어 종류만 남긴다.
    assert warnings_from(caplog) == [f"{name} 검색 실패: RuntimeError" for name in failed]
    assert "sk-secret" not in caplog.text
    assert "신청 자격" not in caplog.text


def test_unreadable_index_is_logged_without_error_details(index, monkeypatch, caplog) -> None:
    monkeypatch.setattr(retrieval, "load_trusted_faiss_store", fail(SECRET_ERROR))

    with pytest.raises(RetrievalUnavailableError):
        create_ensemble_retriever(SETTINGS)

    assert warnings_from(caplog) == ["FAISS 인덱스 로드 실패: RuntimeError"]
    assert "sk-secret" not in caplog.text


def test_rejected_index_is_logged_with_reason(index, monkeypatch, caplog) -> None:
    monkeypatch.setattr(retrieval, "assert_faiss_index_exists", fail(RetrievalUnavailableError("범위를 벗어났습니다.")))

    with pytest.raises(RetrievalUnavailableError):
        create_ensemble_retriever(SETTINGS)

    assert warnings_from(caplog) == ["FAISS 인덱스 사용 거부: 범위를 벗어났습니다."]


def test_missing_keyword_documents_are_logged(index, caplog) -> None:
    create_ensemble_retriever(SETTINGS)

    assert warnings_from(caplog) == ["FAISS 인덱스에 문서가 없어 키워드(BM25) 검색 없이 벡터 검색만 사용"]


def test_missing_index_is_logged(index, monkeypatch, caplog) -> None:
    monkeypatch.setattr(retrieval, "assert_faiss_index_exists", fail(IndexMissingError("x")))

    with pytest.raises(IndexMissingError):
        create_ensemble_retriever(SETTINGS)

    assert warnings_from(caplog) == ["FAISS 인덱스가 없어 PDF 검색을 할 수 없음"]

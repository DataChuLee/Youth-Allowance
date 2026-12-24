"""검색 캐시는 서버가 실제로 읽은 인덱스와 검색 설정별로 나눈다."""

from pathlib import Path

import pytest
from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.core.config import Settings
from app.core.errors import IndexMissingError
from app.graph import workflow
from app.graph.state import GraphState
from app.rag import faiss_index, retrieval
from app.rag.retrieval import search_cache_key

EMBEDDINGS = DeterministicFakeEmbedding(size=8)


@pytest.fixture
def index_dir(monkeypatch, tmp_path) -> Path:
    monkeypatch.setattr(faiss_index, "TRUSTED_FAISS_INDEX_ROOT", tmp_path)
    monkeypatch.setattr(retrieval, "OpenAIEmbeddings", lambda **_kwargs: EMBEDDINGS)
    path = tmp_path / "index"
    write_index(path, "처음 본문")
    return path


def write_index(path: Path, text: str) -> None:
    FAISS.from_documents([Document(page_content=text, metadata={"chunk_id": text})], EMBEDDINGS).save_local(str(path))


def make_settings(index_dir: Path, **overrides) -> Settings:
    return Settings(_env_file=None, openai_api_key="test-key", faiss_index_dir=index_dir, **overrides)


def restart_server() -> None:
    retrieval._SHARED_RETRIEVERS.clear()


def test_key_changes_after_restart_with_new_index(index_dir) -> None:
    settings = make_settings(index_dir)
    before = search_cache_key("질문", settings)

    write_index(index_dir, "바뀐 본문")
    # 서버는 재시작 전까지 메모리의 이전 인덱스로 검색하므로 키도 이전 것이어야 한다.
    assert search_cache_key("질문", settings) == before

    restart_server()
    assert search_cache_key("질문", settings) != before


def test_key_is_reused_after_restart_with_same_index(index_dir) -> None:
    before = search_cache_key("질문", make_settings(index_dir))
    restart_server()
    assert search_cache_key("질문", make_settings(index_dir)) == before


@pytest.mark.parametrize(
    "changed",
    [{"openai_embedding_model": "other"}, {"retrieval_top_k": 3}, {"retrieval_candidate_k": 9}, {"retrieval_rrf_k": 7}],
)
def test_key_changes_with_search_settings(index_dir, changed) -> None:
    assert search_cache_key("질문", make_settings(index_dir, **changed)) != search_cache_key("질문", make_settings(index_dir))


def test_key_ignores_surrounding_spaces_but_not_question(index_dir) -> None:
    settings = make_settings(index_dir)
    assert search_cache_key(" 질문 ", settings) == search_cache_key("질문", settings)
    assert search_cache_key("다른 질문", settings) != search_cache_key("질문", settings)


class SpyCache:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def get(self, _key: str):
        self.calls.append("get")

    def set(self, _key: str, _results: list) -> None:
        self.calls.append("set")


def test_cache_is_not_used_when_index_is_missing(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(faiss_index, "TRUSTED_FAISS_INDEX_ROOT", tmp_path)
    settings = make_settings(tmp_path / "none")
    cache = SpyCache()
    monkeypatch.setattr(workflow, "get_query_cache", lambda: cache)
    node = workflow.retrieve_pdf_node(
        lambda _q: pytest.fail("인덱스가 없으면 검색하지 않는다"), settings, True, lambda q: search_cache_key(q, settings)
    )

    state = node(GraphState(question="질문"))

    with pytest.raises(IndexMissingError):
        search_cache_key("질문", settings)
    assert cache.calls == []
    assert state.retrieved_documents == []
    assert state.evidence.is_sufficient is False

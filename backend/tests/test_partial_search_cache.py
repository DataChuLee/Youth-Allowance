"""일부 검색이 실패한 결과는 캐시에 저장하지 않는다. 저장하면 장애가 풀린 뒤에도 TTL 동안 품질이 낮은 답이 나간다."""

from threading import Barrier, Thread
from types import SimpleNamespace

import pytest
from langchain_core.documents import Document

from app.graph import workflow
from app.graph.state import GraphState
from app.rag.retrieval import (
    HybridRRFRetriever,
    RetrievalUnavailableError,
    normalize_retrieved_documents,
    track_search_failures,
)

SETTINGS = SimpleNamespace(retrieval_top_k=5)
FAIL_ALWAYS = ("신청 자격", "제출 서류")


class FakeCache:
    def __init__(self) -> None:
        self.saved: dict[str, list] = {}

    def get(self, query: str):
        return self.saved.get(query)

    def set(self, query: str, results: list) -> None:
        self.saved[query] = results


class FakeSearch:
    def __init__(self, name: str, *, fails_on: tuple[str, ...] = ()) -> None:
        self.document = Document(page_content=name, metadata={"chunk_id": name})
        self.fails_on = fails_on

    def invoke(self, query: str) -> list[Document]:
        if query in self.fails_on:
            raise RuntimeError("검색 장애")
        return [self.document]


@pytest.fixture
def cache(monkeypatch) -> FakeCache:
    fake = FakeCache()
    monkeypatch.setattr(workflow, "get_query_cache", lambda: fake)
    return fake


def run_node(bm25: FakeSearch, vector: FakeSearch, *, expand: bool = True) -> list[str]:
    retriever = HybridRRFRetriever(bm25_retriever=bm25, vector_retriever=vector, top_k=5)
    node = workflow.retrieve_pdf_node(
        lambda query: normalize_retrieved_documents(retriever.invoke(query)), SETTINGS, expand, str.strip
    )
    state = node(GraphState(question="신청 자격", search_queries=["신청 자격", "제출 서류"]))
    return sorted(item.document.metadata["chunk_id"] for item in state.retrieved_documents)


@pytest.mark.parametrize("expand", [True, False])
def test_complete_result_is_cached(cache, expand) -> None:
    assert run_node(FakeSearch("b"), FakeSearch("v"), expand=expand) == ["b", "v"]
    assert list(cache.saved) == ["신청 자격"]


@pytest.mark.parametrize("expand", [True, False])
@pytest.mark.parametrize(("failing", "found"), [("b", ["v"]), ("v", ["b"])])
def test_result_is_answered_but_not_cached_when_one_search_fails(cache, failing, found, expand) -> None:
    searches = [FakeSearch(name, fails_on=FAIL_ALWAYS if name == failing else ()) for name in ("b", "v")]

    assert run_node(*searches, expand=expand) == found
    assert cache.saved == {}


def test_result_is_not_cached_when_one_query_is_unavailable(cache) -> None:
    def search(query: str):
        if query == "제출 서류":
            raise RetrievalUnavailableError("x")
        return normalize_retrieved_documents(FakeSearch("b").invoke(query))

    state = workflow.retrieve_pdf_node(search, SETTINGS, True, str.strip)(
        GraphState(question="신청 자격", search_queries=["신청 자격", "제출 서류"])
    )

    assert len(state.retrieved_documents) == 1
    assert cache.saved == {}


def test_next_request_is_cached_after_recovery(cache) -> None:
    run_node(FakeSearch("b"), FakeSearch("v", fails_on=("신청 자격",)))
    run_node(FakeSearch("b"), FakeSearch("v"))

    assert list(cache.saved) == ["신청 자격"]


def test_failures_of_concurrent_requests_are_not_mixed() -> None:
    # 검색기는 프로세스가 함께 쓰므로, 다른 요청의 실패가 섞이면 안 된다.
    retriever = HybridRRFRetriever(FakeSearch("b"), FakeSearch("v", fails_on=("실패",)), top_k=5)
    inside = Barrier(2, timeout=5)
    failed: dict[str, bool] = {}

    def request(query: str) -> None:
        with track_search_failures() as failures:
            inside.wait()
            retriever.invoke(query)
            inside.wait()
            failed[query] = bool(failures)

    threads = [Thread(target=request, args=(query,)) for query in ("실패", "정상")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert failed == {"실패": True, "정상": False}


@pytest.mark.parametrize("planner_fails", [True, False])
def test_result_is_cached_only_when_queries_were_planned(cache, planner_fails) -> None:
    def plan(question: str) -> list[str]:
        if planner_fails:
            raise TimeoutError
        return [question, "제출 서류"]

    state = workflow.plan_queries_node(plan)(GraphState(question="신청 자격"))
    search = FakeSearch("b")
    state = workflow.retrieve_pdf_node(
        lambda query: normalize_retrieved_documents(search.invoke(query)), SETTINGS, True, str.strip
    )(state)

    assert len(state.retrieved_documents) == 1
    assert bool(cache.saved) is not planner_fails

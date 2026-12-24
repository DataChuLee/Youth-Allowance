"""LLM이 느리거나 실패할 때: 제한 시간, 질문 길이, 장애 안내 답, 실패 로그(core/SPEC.md)."""

import logging

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from pydantic import ValidationError

from app.api import routes
from app.core.config import Settings
from app.core.llm import LLMStageError
from app.graph import workflow
from app.graph.workflow import resolve_chat_graph_dependencies, run_chat_graph
from app.main import app
from app.ontology.rag import service
from app.ontology.rag.answer import OntologyAnswer
from app.ontology.rag.linker import OntologyLink
from app.ontology.rag.service import OntologyAnswerer
from app.rag import generation, retrieval
from app.rag.blocker_check import create_blocker_confirmer
from app.rag.llm import create_json_chain
from app.rag.models import EvidenceDecision, IntentDecision, PolicyBlocker, RetrievedDocument
from app.rag.prompts import INTENT_CLASSIFIER, POLICY_CONTEXT

OUTAGE = "일시적인 오류로 답을 확인하지 못했습니다. 잠시 후 다시 질문해 주세요."
CHAT_PATHS = ("/api/v1/chat", "/api/v1/chat/stream", "/chat")
QUESTION = "상담 센터 운영 안내"
SECRET = "sk-secret 질문이 섞인 오류"


def fail(*_args, **_kwargs):
    raise TimeoutError(SECRET)


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, openai_api_key="test-key", app_env="production", **overrides)


# ---- 제한 시간·재시도 ----


@pytest.fixture
def clients(monkeypatch) -> dict:
    """질문 처리에 쓰는 모든 OpenAI 클라이언트의 (타임아웃, 재시도)를 모은다."""

    def collect(settings: Settings) -> dict[str, tuple]:
        found: dict[str, tuple] = {}
        chain = create_json_chain(settings, "m", INTENT_CLASSIFIER)
        found["json"] = chain.steps[1]
        found["answer"] = generation.create_answer_llm(settings, POLICY_CONTEXT)

        created: list = []

        class Recorded(ChatOpenAI):
            def __init__(self, **kwargs) -> None:
                super().__init__(**kwargs)
                created.append(self)

        monkeypatch.setattr("langchain_openai.ChatOpenAI", Recorded)
        service.create_answerer(settings)
        found["link"], found["explain"] = created

        embeddings: list = []

        def record(**kwargs):
            embeddings.append(OpenAIEmbeddings(**kwargs))
            raise RuntimeError("인덱스는 읽지 않는다")

        monkeypatch.setattr(retrieval, "assert_faiss_index_exists", lambda path: path)
        monkeypatch.setattr(retrieval, "fingerprint_index", lambda _path: "id")
        monkeypatch.setattr(retrieval, "OpenAIEmbeddings", record)
        with pytest.raises(retrieval.RetrievalUnavailableError):
            retrieval.create_ensemble_retriever(settings)
        found["embedding"] = embeddings[0]
        return {name: (client.request_timeout, client.max_retries) for name, client in found.items()}

    return collect


def test_clients_default_to_30_seconds_and_one_retry(clients) -> None:
    assert clients(make_settings()) == dict.fromkeys(("json", "answer", "link", "explain", "embedding"), (30, 1))


def test_clients_follow_configured_timeout_and_retries(clients) -> None:
    settings = make_settings(LLM_TIMEOUT_SECONDS="7.5", LLM_MAX_RETRIES="0")
    assert set(clients(settings).values()) == {(7.5, 0)}


@pytest.mark.parametrize(
    "bad", [{"LLM_TIMEOUT_SECONDS": "0"}, {"LLM_TIMEOUT_SECONDS": "-1"}, {"LLM_TIMEOUT_SECONDS": "inf"}, {"LLM_MAX_RETRIES": "-1"}]
)
def test_invalid_timeout_or_retries_fail_at_startup(bad) -> None:
    with pytest.raises(ValidationError):
        make_settings(**bad)


# ---- 질문 길이 ----


class Answerer:
    """온톨로지 답변기 대신 정해진 종류의 답을 준다."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.questions: list[str] = []

    def answer(self, question: str, *, link_text: str | None = None) -> OntologyAnswer:
        self.questions.append(question)
        return OntologyAnswer(action="x", verdict="unclear", answer="조회 답", kind=self.kind)

    def guidance(self) -> OntologyAnswer:
        return OntologyAnswer(action="guidance", verdict="unclear", answer="안내 답", kind="guidance")

    def outage(self) -> OntologyAnswer:
        return OntologyAnswer(action="guidance", verdict="unclear", answer=OUTAGE, kind="guidance")


@pytest.fixture
def client(monkeypatch):
    def make(answerer) -> TestClient:
        monkeypatch.setattr(routes, "get_chat_answerer", lambda: answerer)
        monkeypatch.setattr(routes, "get_intent_classifier", lambda: lambda _q: IntentDecision(intent="rag"))
        return TestClient(app, raise_server_exceptions=False)

    return make


@pytest.mark.parametrize("path", CHAT_PATHS)
def test_question_of_1000_characters_is_answered(client, path) -> None:
    answerer = Answerer("lookup")
    # 앞뒤 공백은 길이에 넣지 않는다.
    response = client(answerer).post(path, json={"question": f"  {'가' * 1000}\n"})

    assert response.status_code == 200
    assert answerer.questions == ["가" * 1000]


@pytest.mark.parametrize("path", CHAT_PATHS)
def test_question_over_1000_characters_is_rejected_before_llm(client, path) -> None:
    answerer = Answerer("lookup")
    response = client(answerer).post(path, json={"question": "가" * 1001})

    assert response.status_code == 400
    assert response.json() == {"code": "invalid_request", "message": "질문은 1,000자까지 입력할 수 있습니다."}
    assert answerer.questions == []


# ---- RAG 단계 실패 ----


@pytest.fixture
def rag(monkeypatch):
    """검색은 성공하고 LLM 단계는 테스트가 정하는 실제 서비스용 그래프."""
    document = Document(page_content="본문", metadata={"chunk_id": "c1", "page": 1})
    monkeypatch.setenv("APP_ENV", "production")
    settings = make_settings()
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    monkeypatch.setattr(workflow, "get_query_cache", lambda: workflow_cache())
    monkeypatch.setattr(workflow, "search_cache_key", lambda question, _settings: question)
    monkeypatch.setattr(workflow, "build_search_queries", lambda question, **_kwargs: [question])
    monkeypatch.setattr(
        workflow, "retrieve_pdf_documents_with_ensemble",
        lambda _q, _s: [RetrievedDocument(document=document, score=1.0)],
    )
    monkeypatch.setattr(
        workflow, "grade_pdf_evidence",
        lambda *_a, **_k: EvidenceDecision(is_sufficient=True, support_level="direct", source_chunk_ids=["c1"]),
    )
    return settings


def workflow_cache():
    from app.rag.cache import DisabledQueryCache

    return DisabledQueryCache()


def failing_stream(*_args, **_kwargs):
    yield "앞부분"
    fail()


@pytest.mark.parametrize("path", ["/api/v1/chat", "/api/v1/chat/stream"])
@pytest.mark.parametrize("stage", ["근거 평가", "답변 생성"])
def test_rag_llm_failure_returns_outage_answer(client, rag, monkeypatch, caplog, path, stage) -> None:
    if stage == "근거 평가":
        monkeypatch.setattr(workflow, "grade_pdf_evidence", fail)
    else:
        monkeypatch.setattr(workflow, "generate_policy_context_answer", fail)
        monkeypatch.setattr(workflow, "stream_policy_context_answer", failing_stream)

    response = client(Answerer("defer_to_rag")).post(path, json={"question": QUESTION})

    assert response.status_code == 200
    assert OUTAGE in response.text
    assert "insufficient_pdf_evidence" in response.text
    assert "앞부분" not in response.text
    assert_logged(caplog, stage)


def test_error_that_is_not_an_llm_failure_is_not_hidden(client, rag, monkeypatch) -> None:
    # 코드 오류까지 장애 안내로 바꾸면 버그가 드러나지 않는다.
    monkeypatch.setattr(workflow, "resolve_policy_decision", fail)
    response = client(Answerer("defer_to_rag")).post("/api/v1/chat", json={"question": QUESTION})
    assert response.status_code == 500


def test_run_chat_graph_still_raises_so_benchmarks_can_count_failures(rag, monkeypatch) -> None:
    monkeypatch.setattr(workflow, "grade_pdf_evidence", fail)
    with pytest.raises(LLMStageError) as raised:
        run_chat_graph(QUESTION, classify_intent=lambda _q: IntentDecision(intent="rag"), settings=rag)
    assert raised.value.stage == "근거 평가"
    assert isinstance(raised.value.__cause__, TimeoutError)


# ---- 실패 로그 ----


def assert_logged(caplog, stage: str) -> None:
    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING and r.name.startswith("app.")]
    assert messages == [f"LLM 단계 실패: {stage} (TimeoutError)"]
    assert "sk-secret" not in caplog.text
    assert QUESTION not in caplog.text


class EmptyLayer:
    """이름·별칭과 문의처가 없는 온톨로지."""

    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: []


def test_link_failure_returns_outage_answer_without_rag(client, monkeypatch, caplog) -> None:
    monkeypatch.setattr(service, "alias_hits", lambda _layer, _question: [])
    monkeypatch.setattr(OntologyAnswerer, "system_prompt", lambda _self, _hints: "")
    monkeypatch.setattr("app.graph.workflow.run_chat_graph", lambda *_a, **_k: pytest.fail("RAG를 부르면 안 된다"))
    monkeypatch.setattr(service, "compose_guidance_answer", lambda _layer, *, hits=(), headline: OntologyAnswer(
        action="guidance", verdict="unclear", answer=headline, kind="guidance"))

    response = client(OntologyAnswerer(EmptyLayer(), fail)).post("/api/v1/chat", json={"question": QUESTION})

    assert response.json()["answer"] == OUTAGE
    assert response.json()["status"] == "insufficient_pdf_evidence"
    assert_logged(caplog, "온톨로지 연결")


def test_explanation_failure_is_logged_and_keeps_verdict(monkeypatch, caplog) -> None:
    answerer = OntologyAnswerer(EmptyLayer(), fail, explain=fail)
    answerer.layer = type("Layer", (), {"run_action": lambda *_a, **_k: {"result": {}}})()
    monkeypatch.setattr(service, "compose_answer", lambda *_a, **_k: OntologyAnswer("x", "allowed", "가능합니다."))
    monkeypatch.setattr(service, "to_action_payload", lambda *_a: ("x", {}, []))

    result = answerer._answer(QUESTION, OntologyLink(action="find_round"), [])

    assert result.answer == "가능합니다."
    assert_logged(caplog, "보조 설명")


def test_chat_intent_failure_is_logged(client, monkeypatch, caplog) -> None:
    chat = client(Answerer("lookup"))
    monkeypatch.setattr(routes, "get_intent_classifier", lambda: fail)
    assert chat.post("/api/v1/chat", json={"question": QUESTION}).status_code == 200
    assert_logged(caplog, "의도 분류")


def test_graph_intent_failure_is_logged(rag, caplog) -> None:
    run_chat_graph(QUESTION, classify_intent=fail, generate_policy_answer=lambda _q, _d: "답", settings=rag)
    assert_logged(caplog, "의도 분류")


def test_query_planner_failure_is_logged(rag, monkeypatch, caplog) -> None:
    monkeypatch.setattr(workflow, "build_search_queries", fail)
    run_chat_graph(
        QUESTION, classify_intent=lambda _q: IntentDecision(intent="rag"),
        generate_policy_answer=lambda _q, _d: "답", settings=rag,
    )
    assert_logged(caplog, "검색어 생성")


def test_blocker_check_failure_is_logged_and_keeps_block(monkeypatch, caplog) -> None:
    monkeypatch.setattr(ChatOpenAI, "_generate", fail)
    blockers = [PolicyBlocker(key="k", label="간편결제", message="불가")]
    assert create_blocker_confirmer(make_settings())(QUESTION, blockers) == blockers
    assert_logged(caplog, "사용 제한 확인")


def test_injected_retrieval_does_not_use_shared_cache() -> None:
    dependencies = resolve_chat_graph_dependencies(retrieve_documents=lambda _q: [], settings=make_settings())
    assert dependencies.build_cache_key is None

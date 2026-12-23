"""RAG 스트림 준비(prepare_chat_stream)와 실제 서비스용 의존성 조립의 동작을 고정한다."""

import pytest
from langchain_core.documents import Document

from app.core.config import Settings
from app.graph import workflow
from app.graph.workflow import prepare_chat_stream, resolve_chat_graph_dependencies, run_chat_graph
from app.rag.models import IntentDecision, RetrievedDocument
from app.rules.mapper import RuleMatch

QUESTION = "청년수당 카드는 어디에 쓸 수 있어?"


def make_settings(app_env: str = "test", **overrides) -> Settings:
    return Settings(_env_file=None, openai_api_key="test-key", app_env=app_env, **overrides)


def retrieve(content: str = "생활비는 카드로 결제할 수 있습니다.", score: float = 0.9):
    document = Document(page_content=content, metadata={"source": "guide.pdf", "page": 12, "chunk_id": "c1"})
    return lambda _question: [RetrievedDocument(document=document, score=score)]


@pytest.fixture
def streams(monkeypatch) -> list[tuple]:
    """답변 스트림 함수를 가짜로 바꾸고 호출 인자를 모은다."""
    calls: list[tuple] = []

    def fake(kind: str):
        def stream(question, documents, settings):
            calls.append((kind, question, [d.metadata["chunk_id"] for d in documents], settings))
            return iter([kind, " 답변"])

        return stream

    monkeypatch.setattr(workflow, "stream_pdf_answer", fake("pdf"))
    monkeypatch.setattr(workflow, "stream_policy_context_answer", fake("policy"))
    return calls


def test_stream_with_evidence_streams_pdf_answer_with_sources(streams) -> None:
    settings = make_settings()
    prepared = prepare_chat_stream(QUESTION, retrieve_documents=retrieve(), settings=settings)

    assert list(prepared.chunks) == ["pdf", " 답변"]
    assert streams == [("pdf", QUESTION, ["c1"], settings)]
    assert [(s.chunk_id, s.page) for s in prepared.sources] == [("c1", 12)]
    assert (prepared.status, prepared.needs_external_search, prepared.intent) == ("answered_from_pdf", False, "rag")


def test_stream_with_policy_generator_streams_policy_answer(streams) -> None:
    prepared = prepare_chat_stream(
        QUESTION,
        retrieve_documents=retrieve(),
        generate_policy_answer=lambda _question, _documents: pytest.fail("스트림에서는 부르지 않는다"),
        settings=make_settings(),
    )

    assert list(prepared.chunks) == ["policy", " 답변"]
    assert streams[0][:3] == ("policy", QUESTION, ["c1"])


def test_stream_passes_only_last_four_history_messages(streams) -> None:
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"메시지{i}"} for i in range(6)]

    prepare_chat_stream(QUESTION, retrieve_documents=retrieve(), history=history, settings=make_settings())

    assert streams[0][1] == (
        "[이전 대화]\n사용자: 메시지2\n챗봇: 메시지3\n사용자: 메시지4\n챗봇: 메시지5\n\n"
        f"[현재 질문]\n{QUESTION}"
    )


@pytest.mark.parametrize(
    ("question", "overrides", "status"),
    [
        ("안녕?", {"classify_intent": lambda _q: IntentDecision(intent="general_answer")}, "general_answer"),
        (QUESTION, {"retrieve_documents": lambda _q: []}, "insufficient_pdf_evidence"),
        (QUESTION, {"retrieve_documents": retrieve(score=0.01)}, "insufficient_pdf_evidence"),
        (
            "청년수당으로 카카오페이 결제해도 돼?",
            {"retrieve_documents": retrieve("카카오페이, 네이버페이 등 간편결제는 사용 불가합니다.")},
            "blocked_by_policy",
        ),
        (
            "국민연금 청년수당으로 내도 돼요?",
            {"map_rules": lambda _q: RuleMatch(domain="spending", rule_id="pension")},
            "blocked_by_policy",
        ),
    ],
    ids=["general", "no-documents", "low-score", "blocked", "rule"],
)
def test_stream_without_generation_matches_plain_response(streams, question, overrides, status) -> None:
    overrides = {"retrieve_documents": retrieve(), **overrides, "settings": make_settings()}
    prepared = prepare_chat_stream(question, **overrides)
    response = run_chat_graph(question, generate_answer=lambda _q, _d: "pdf 답변", **overrides)

    assert "".join(prepared.chunks) == response.answer
    assert (prepared.sources, prepared.status, prepared.needs_external_search, prepared.intent) == (
        response.sources, response.status, response.needs_external_search, response.intent,
    )
    assert response.status == status
    assert streams == []


def test_stream_uses_injected_evidence_grader(streams) -> None:
    prepared = prepare_chat_stream(
        QUESTION,
        retrieve_documents=retrieve(),
        grade_evidence=lambda _q, _docs: {"is_sufficient": False, "reason": "근거 부족"},
        settings=make_settings(),
    )

    assert prepared.status == "insufficient_pdf_evidence"
    assert streams == []


def test_stream_uses_injected_blocker_confirmer(streams) -> None:
    candidate_counts: list[int] = []

    def dismiss_all(_question, blockers):
        candidate_counts.append(len(blockers))
        return []

    prepared = prepare_chat_stream(
        "청년수당으로 카카오페이 결제해도 돼?",
        retrieve_documents=retrieve("카카오페이, 네이버페이 등 간편결제는 사용 불가합니다."),
        confirm_blockers=dismiss_all,
        settings=make_settings(),
    )

    assert candidate_counts and candidate_counts[0] > 0
    assert prepared.status == "answered_from_pdf"
    assert "".join(prepared.chunks) == "pdf 답변"


def test_stream_searches_with_injected_query_plan(streams) -> None:
    searched: list[str] = []
    find = retrieve()

    def record(query):
        searched.append(query)
        return find(query)

    prepare_chat_stream(
        QUESTION,
        retrieve_documents=record,
        plan_search_queries=lambda _q: ["질의1", "질의2"],
        settings=make_settings(),
    )

    assert searched == ["질의1", "질의2"]


@pytest.fixture
def factories(monkeypatch) -> dict[str, object]:
    made = {name: object() for name in ("create_intent_classifier", "create_blocker_confirmer", "create_rule_mapper")}
    for name, value in made.items():
        monkeypatch.setattr(workflow, name, lambda _settings, value=value: value)
    return made


@pytest.mark.parametrize("rules_enabled", [True, False])
@pytest.mark.parametrize("blocker_check_enabled", [True, False])
def test_service_dependencies_use_llm_steps(factories, monkeypatch, rules_enabled, blocker_check_enabled) -> None:
    settings = make_settings(
        "development", rules_enabled=rules_enabled, blocker_check_enabled=blocker_check_enabled
    )
    monkeypatch.setattr(workflow, "build_search_queries", lambda q, settings: ["planned", q, settings])
    monkeypatch.setattr(workflow, "grade_pdf_evidence", lambda q, docs, settings: ("graded", q, docs, settings))
    monkeypatch.setattr(workflow, "retrieve_pdf_documents_with_ensemble", lambda q, settings: ("found", q, settings))

    resolved = resolve_chat_graph_dependencies("질문", settings=settings)

    assert resolved.classify_intent is factories["create_intent_classifier"]
    assert resolved.plan_search_queries("질문") == ["planned", "질문", settings]
    assert resolved.grade_evidence("질문", []) == ("graded", "질문", [], settings)
    assert resolved.retrieve_documents("질문") == ("found", "질문", settings)
    assert resolved.confirm_blockers is (factories["create_blocker_confirmer"] if blocker_check_enabled else None)
    assert resolved.map_rules is (factories["create_rule_mapper"] if rules_enabled else None)
    assert resolved.use_query_expansion is True
    assert resolved.use_policy_context_generation is True


@pytest.mark.parametrize(("app_env", "inject"), [("test", False), ("test", True), ("development", True)])
def test_offline_dependencies_do_not_use_llm_steps(factories, app_env, inject) -> None:
    resolved = resolve_chat_graph_dependencies(
        "질문",
        settings=make_settings(app_env, rules_enabled=True),
        retrieve_documents=retrieve() if inject else None,
    )

    assert resolved.classify_intent("질문").intent == "rag"
    assert resolved.plan_search_queries("질문") == ["질문"]
    assert (resolved.grade_evidence, resolved.confirm_blockers, resolved.map_rules) == (None, None, None)
    assert resolved.use_query_expansion is (not inject)
    assert resolved.use_policy_context_generation is False

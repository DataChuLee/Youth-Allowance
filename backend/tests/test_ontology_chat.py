"""질문 종류별 담당 — /chat 라우팅 테스트(chat/routing.py · api/routes.py).

| 질문 종류 | 담당 | 실패 시 |
|---|---|---|
| 판정 질문 | 온톨로지만 | 안내 답(RAG 호출 없음) |
| 정보 질문 | 온톨로지 조회 먼저 | 기존 RAG. 단 RAG가 가능/불가 결론을 내면 안내 답 |
| 인사·일반 대화 | 기존 일반 답변 | — |

status 매핑: judgment prohibited → blocked_by_policy, judgment·lookup → answered_from_pdf,
guidance → insufficient_pdf_evidence + needs_external_search, RAG는 그대로.

실제 저장소 데이터를 module scope로 tmp에 빌드한 레이어 + 가짜 link·가짜 의도 분류·가짜 RAG를 쓴다.
실제 OpenAI·FAISS는 호출하지 않는다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.schemas import ChatResponse, Source
from app.chat.routing import prepare_ontology_chat_stream, run_ontology_chat
from app.core.config import BACKEND_DIR, get_settings
from app.core.errors import IndexMissingError
from app.graph.workflow import PreparedChatStream
from app.main import app
from app.ontology.handlers import HANDLERS
from app.ontology.layer import OntologyLayer
from app.ontology.loader import build_ontology_db
from app.ontology.rag.linker import OntologyLink
from app.ontology.rag.service import OntologyAnswerer
from app.rag.generation import build_general_answer
from app.rag.models import IntentDecision

ONTOLOGY_DIR = BACKEND_DIR / "app" / "ontology"
SCHEMA_PATH = ONTOLOGY_DIR / "schema.yaml"
INSTANCES_DIR = ONTOLOGY_DIR / "instances"

GUIDANCE_FIRST_LINE = "안내책자 기준으로 확인할 수 없는 질문입니다."
OUTAGE_FIRST_LINE = "일시적인 오류로 답을 확인하지 못했습니다. 잠시 후 다시 질문해 주세요."
LOOKUP_FIRST_LINE = "안내책자 기준 안내입니다."
TEMPLATE_PROHIBITED = "안내책자 기준으로 불가합니다."
KEYBOARD_QUESTION = "쿠팡에서 키보드를 구매하려고 하는데 청년수당으로 구매 가능해?"
INFO_QUESTION = "계좌 개설은 어떻게 해요?"

PROHIBITED_LINK = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01", payment_id="PAY-EASYPAY-01")
CONDITIONAL_LINK = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-TRANSFER-01")
RECORD_LOOKUP = OntologyLink(action="lookup_objects", object_ids=["OBL-RECORD-01"], question_type="info")
INFO_NONE = OntologyLink(action="none", question_type="info")
TOSS_LINK = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-EASYPAY-01")


# ---- fixture·가짜 ----


@pytest.fixture(scope="module")
def real_db(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("ontology_chat")
    db_path = directory / "ontology.db"
    result = build_ontology_db(SCHEMA_PATH, INSTANCES_DIR, db_path, directory / "build_audit.db")
    assert result.ok, result.errors
    return db_path


@pytest.fixture
def layer(real_db: Path, tmp_path: Path) -> OntologyLayer:
    return OntologyLayer(real_db, tmp_path / "audit.db", handlers=HANDLERS)


class FakeLink:
    def __init__(self, link: OntologyLink) -> None:
        self.link = link
        self.calls: list[tuple[str, str]] = []

    def __call__(self, system_prompt: str, question: str) -> OntologyLink:
        self.calls.append((system_prompt, question))
        return self.link


class CountingAnswerer:
    """실제 OntologyAnswerer를 감싸 answer() 호출 수를 센다. 다른 속성(layer 등)은 그대로 넘긴다."""

    def __init__(self, inner: OntologyAnswerer) -> None:
        self.inner = inner
        self.questions: list[str] = []
        self.link_texts: list[str | None] = []

    def answer(self, question: str, *, link_text: str | None = None):
        self.questions.append(question)
        self.link_texts.append(link_text)
        return self.inner.answer(question, link_text=link_text)

    def __getattr__(self, name: str):
        return getattr(self.inner, name)


def make_answerer(layer: OntologyLayer, link: OntologyLink) -> tuple[CountingAnswerer, FakeLink]:
    fake = FakeLink(link)
    return CountingAnswerer(OntologyAnswerer(layer, link=fake)), fake


class FakeClassifier:
    def __init__(self, intent: str = "rag") -> None:
        self.intent = intent
        self.calls: list[str] = []

    def __call__(self, question: str) -> IntentDecision:
        self.calls.append(question)
        return IntentDecision(intent=self.intent, reason="fake")


RAG_SOURCE = Source(type="pdf", title="청년수당 참여자 안내책자", page=15, excerpt="계좌 개설 관련 문단",
                    chunk_id="pdf-page-15-chunk-1", score=0.8)


def rag_response(answer: str = "계좌는 신한은행 앱에서 개설합니다.", status: str = "answered_from_pdf") -> ChatResponse:
    return ChatResponse(answer=answer, sources=[RAG_SOURCE], status=status,
                        needs_external_search=status == "insufficient_pdf_evidence", intent="rag")


class FakeRagChat:
    def __init__(self, response: ChatResponse | None = None, error: Exception | None = None) -> None:
        self.response = response or rag_response()
        self.error = error
        self.calls: list[tuple[str, list]] = []

    def __call__(self, question: str, history: list | None = None) -> ChatResponse:
        self.calls.append((question, history))
        if self.error is not None:
            raise self.error
        return self.response


class FakeRagStream:
    def __init__(self, chunks: list[str] | None = None, status: str = "answered_from_pdf", error: Exception | None = None) -> None:
        self.chunks = chunks if chunks is not None else ["계좌는 ", "신한은행 앱에서 ", "개설합니다."]
        self.status = status
        self.error = error
        self.calls: list[tuple[str, list]] = []

    def __call__(self, question: str, history: list | None = None) -> PreparedChatStream:
        self.calls.append((question, history))
        if self.error is not None:
            raise self.error
        return PreparedChatStream(chunks=iter(self.chunks), sources=[RAG_SOURCE], status=self.status,
                                  needs_external_search=False, intent="rag")


def chat(question: str, answerer, *, history: list | None = None, intent: str = "rag", rag: FakeRagChat | None = None):
    rag = rag or FakeRagChat()
    classifier = FakeClassifier(intent)
    response = run_ontology_chat(question, history or [], answerer=answerer, classify_intent=classifier, rag_chat=rag)
    return response, rag, classifier


def stream(question: str, answerer, *, history: list | None = None, intent: str = "rag", rag: FakeRagStream | None = None):
    rag = rag or FakeRagStream()
    prepared = prepare_ontology_chat_stream(question, history or [], answerer=answerer,
                                            classify_intent=FakeClassifier(intent), rag_stream=rag)
    return prepared, rag


def assert_guidance(response: ChatResponse) -> None:
    assert response.status == "insufficient_pdf_evidence"
    assert response.needs_external_search is True
    assert response.intent == "rag"
    assert response.answer.splitlines()[0] == GUIDANCE_FIRST_LINE


# ---- run_ontology_chat: 일반 대화 ----


def test_chat_greeting_returns_general_answer_without_calling_answerer(layer) -> None:
    answerer, fake = make_answerer(layer, CONDITIONAL_LINK)
    response, rag, classifier = chat("안녕", answerer, intent="general_answer")
    assert response == ChatResponse(answer=build_general_answer("안녕"), sources=[], status="general_answer",
                                    needs_external_search=False, intent="general_answer")
    assert answerer.questions == []
    assert fake.calls == []
    assert rag.calls == []
    assert len(classifier.calls) == 1


# ---- run_ontology_chat: kind별 매핑 ----


def test_chat_judgment_prohibited_maps_to_blocked_by_policy(layer) -> None:
    answerer, _ = make_answerer(layer, PROHIBITED_LINK)
    response, rag, _ = chat(KEYBOARD_QUESTION, answerer)
    assert response.status == "blocked_by_policy"
    assert response.needs_external_search is False
    assert response.intent == "rag"
    assert response.answer.startswith(TEMPLATE_PROHIBITED)
    assert 12 in {s.page for s in response.sources}
    assert rag.calls == []


def test_chat_judgment_conditional_maps_to_answered_from_pdf(layer) -> None:
    answerer, _ = make_answerer(layer, CONDITIONAL_LINK)
    response, rag, _ = chat("월세 계좌이체 돼?", answerer)
    assert response.status == "answered_from_pdf"
    assert response.needs_external_search is False
    assert response.answer.startswith("안내책자 기준으로 조건부로 가능합니다.")
    assert rag.calls == []


def test_chat_lookup_maps_to_answered_from_pdf(layer) -> None:
    answerer, _ = make_answerer(layer, RECORD_LOOKUP)
    response, rag, _ = chat("자기성장기록서 언제 써요?", answerer)
    assert response.status == "answered_from_pdf"
    assert response.needs_external_search is False
    assert response.answer.splitlines()[0] == LOOKUP_FIRST_LINE
    assert "매월 11일 ~ 다음달 10일" in response.answer
    assert 20 in {s.page for s in response.sources}
    assert rag.calls == []


def test_chat_guidance_maps_to_insufficient_evidence_and_skips_rag(layer) -> None:
    answerer, fake = make_answerer(layer, TOSS_LINK)
    response, rag, _ = chat("토스페이로 월세 내도 돼?", answerer)
    assert_guidance(response)
    assert "토스페이" in response.answer
    assert "1566-3344" in response.answer
    assert 12 in {s.page for s in response.sources}
    assert rag.calls == []
    assert fake.calls == []


@pytest.mark.parametrize(
    ("question", "link"),
    [
        ("토스페이로 월세 내도 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01")),
        ("계좌이체로 월세 내도 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-CARD-01")),
        ("이거 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-NOPE-01")),
        ("이거 돼?", OntologyLink(action="none", question_type="judgment")),
    ],
    ids=["unverified_alias", "payment_mismatch", "unknown_id", "action_none_judgment"],
)
def test_chat_judgment_failure_never_calls_rag(layer, question, link) -> None:
    answerer, _ = make_answerer(layer, link)
    response, rag, _ = chat(question, answerer)
    assert_guidance(response)
    assert rag.calls == []


def test_chat_passes_history_augmented_question_to_answerer(layer) -> None:
    answerer, fake = make_answerer(layer, INFO_NONE)
    history = [{"role": "user", "content": "청년수당 계좌 관련 질문"}, {"role": "assistant", "content": "이전 답변 내용"}]
    chat(INFO_QUESTION, answerer, history=history)
    # 별칭·미확인 표현 검사는 지금 질문만, 연결 LLM에는 대화 기록을 붙인 문장을 준다.
    assert answerer.questions == [INFO_QUESTION]
    linked = fake.calls[0][1]
    assert INFO_QUESTION in linked
    assert "청년수당 계좌 관련 질문" in linked
    assert "이전 답변 내용" in linked


def test_chat_without_history_passes_question_as_is(layer) -> None:
    answerer, _ = make_answerer(layer, CONDITIONAL_LINK)
    chat("월세 계좌이체 돼?", answerer)
    assert answerer.questions == ["월세 계좌이체 돼?"]


# ---- run_ontology_chat: defer_to_rag + 결론 가드 ----


def test_chat_defer_to_rag_returns_rag_response_unchanged(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    expected = rag_response()
    history = [{"role": "user", "content": "이전 질문"}]
    response, rag, _ = chat(INFO_QUESTION, answerer, history=history, rag=FakeRagChat(expected))
    assert response == expected
    assert rag.calls == [(INFO_QUESTION, history)]


def test_chat_rag_insufficient_evidence_becomes_guidance_with_contact(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    insufficient = rag_response("안내책자에서 해당 내용을 확인하지 못했습니다.", status="insufficient_pdf_evidence")
    response, _, _ = chat(INFO_QUESTION, answerer, rag=FakeRagChat(insufficient))
    assert_guidance(response)
    assert "1566-3344" in response.answer


def test_chat_empty_lookup_defers_to_rag(layer) -> None:
    answerer, _ = make_answerer(layer, OntologyLink(action="lookup_objects", object_ids=[], question_type="info"))
    response, rag, _ = chat(INFO_QUESTION, answerer)
    assert len(rag.calls) == 1
    assert response == rag.response


@pytest.mark.parametrize(
    "rag_answer",
    ["월세는 계좌이체로 가능합니다.", "간편결제는 불가합니다.", "토스페이는 사용할 수 없습니다.",
     "키보드는 구매 가능해요.", "간편결제로는 사용하실 수 없습니다.", "그 카드로는 결제할 수 없습니다.",
     "월세는 안 됩니다.", "계좌이체도 허용됩니다.", "유흥업종은 제한됩니다.", "청년수당으로 쓸 수 있습니다.",
     "병원비는 지원 대상이 아닙니다.", "청년수당으로 사용하셔도 됩니다.", "그 카드로 쓰셔도 괜찮습니다.",
     "온라인에서도 이용하실 수 있습니다.", "학원비는 지원됩니다."],
)
def test_chat_rag_answer_with_verdict_phrase_is_replaced_by_guidance(layer, rag_answer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    response, rag, _ = chat(INFO_QUESTION, answerer, rag=FakeRagChat(rag_response(rag_answer)))
    assert len(rag.calls) == 1
    assert_guidance(response)
    assert rag_answer not in response.answer


def test_chat_rag_blocked_by_policy_is_replaced_by_guidance(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    blocked = rag_response("안내책자 근거를 기준으로 보면 해당 방식은 사용하기 어렵습니다.", status="blocked_by_policy")
    response, _, _ = chat(INFO_QUESTION, answerer, rag=FakeRagChat(blocked))
    assert_guidance(response)
    assert "사용하기 어렵습니다" not in response.answer


def test_chat_rag_index_missing_returns_guidance(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    rag = FakeRagChat(error=IndexMissingError("index missing"))
    response, _, _ = chat(INFO_QUESTION, answerer, rag=rag)
    assert len(rag.calls) == 1
    assert_guidance(response)


# ---- prepare_ontology_chat_stream ----


def joined(prepared: PreparedChatStream) -> tuple[list[str], str]:
    chunks = list(prepared.chunks)
    return chunks, "".join(chunks)


@pytest.mark.parametrize(
    ("question", "link"),
    [
        (KEYBOARD_QUESTION, PROHIBITED_LINK),
        ("자기성장기록서 언제 써요?", RECORD_LOOKUP),
        ("토스페이로 월세 내도 돼?", TOSS_LINK),
    ],
    ids=["judgment", "lookup", "guidance"],
)
def test_stream_matches_chat_answer_and_emits_lines(layer, question, link) -> None:
    expected, _, _ = chat(question, make_answerer(layer, link)[0])
    prepared, rag = stream(question, make_answerer(layer, link)[0])
    chunks, text = joined(prepared)
    assert text == expected.answer
    assert chunks == expected.answer.splitlines(keepends=True)
    assert prepared.status == expected.status
    assert prepared.needs_external_search == expected.needs_external_search
    assert prepared.intent == expected.intent
    assert prepared.sources == expected.sources
    assert rag.calls == []


def test_stream_greeting_returns_general_answer_without_answerer(layer) -> None:
    answerer, _ = make_answerer(layer, CONDITIONAL_LINK)
    prepared, rag = stream("안녕", answerer, intent="general_answer")
    _, text = joined(prepared)
    assert text == build_general_answer("안녕")
    assert prepared.status == "general_answer"
    assert prepared.intent == "general_answer"
    assert answerer.questions == []
    assert rag.calls == []


def test_stream_defer_to_rag_passes_rag_stream_through(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    history = [{"role": "user", "content": "이전 질문"}]
    prepared, rag = stream(INFO_QUESTION, answerer, history=history)
    _, text = joined(prepared)
    assert text == "계좌는 신한은행 앱에서 개설합니다."
    assert prepared.status == "answered_from_pdf"
    assert prepared.sources == [RAG_SOURCE]
    assert rag.calls == [(INFO_QUESTION, history)]


def test_stream_rag_verdict_phrase_is_replaced_by_guidance(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    prepared, _ = stream(INFO_QUESTION, answerer, rag=FakeRagStream(["월세는 ", "계좌이체로 ", "가능합니다."]))
    _, text = joined(prepared)
    assert text.splitlines()[0] == GUIDANCE_FIRST_LINE
    assert "가능합니다" not in text
    assert prepared.status == "insufficient_pdf_evidence"
    assert prepared.needs_external_search is True


def test_stream_rag_blocked_by_policy_is_replaced_by_guidance(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    prepared, _ = stream(INFO_QUESTION, answerer, rag=FakeRagStream(["사용하기 어렵습니다."], status="blocked_by_policy"))
    _, text = joined(prepared)
    assert text.splitlines()[0] == GUIDANCE_FIRST_LINE
    assert prepared.status == "insufficient_pdf_evidence"


def test_stream_rag_index_missing_returns_guidance(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    prepared, _ = stream(INFO_QUESTION, answerer, rag=FakeRagStream(error=IndexMissingError("index missing")))
    _, text = joined(prepared)
    assert text.splitlines()[0] == GUIDANCE_FIRST_LINE
    assert prepared.status == "insufficient_pdf_evidence"
    assert prepared.needs_external_search is True


def test_stream_judgment_failure_never_calls_rag(layer) -> None:
    answerer, _ = make_answerer(layer, OntologyLink(action="evaluate_spending", target_id="SPD-NOPE-01"))
    prepared, rag = stream("이거 돼?", answerer)
    _, text = joined(prepared)
    assert text.splitlines()[0] == GUIDANCE_FIRST_LINE
    assert rag.calls == []


# ---- API: /api/v1/chat · /chat/stream · legacy /chat ----


class SpyChat:
    def __init__(self, response: ChatResponse) -> None:
        self.response = response
        self.calls: list[tuple[tuple, dict]] = []

    def __call__(self, *args, **kwargs) -> ChatResponse:
        self.calls.append((args, kwargs))
        return self.response


def _question_and_history(call: tuple[tuple, dict]) -> tuple[str, list]:
    args, kwargs = call
    question = args[0] if args else kwargs["question"]
    history = args[1] if len(args) > 1 else kwargs["history"]
    return question, history


@pytest.fixture
def fake_answerer(monkeypatch):
    sentinel = object()
    monkeypatch.setattr("app.api.routes.get_chat_answerer", lambda: sentinel)
    return sentinel


API_RESPONSE = ChatResponse(answer="안내책자 기준 안내입니다.\n- 자기성장기록서", sources=[RAG_SOURCE],
                            status="answered_from_pdf", needs_external_search=False, intent="rag")


def test_api_chat_uses_run_ontology_chat_with_answerer(monkeypatch, fake_answerer) -> None:
    spy = SpyChat(API_RESPONSE)
    monkeypatch.setattr("app.api.routes.run_ontology_chat", spy)
    history = [{"role": "user", "content": "이전 질문"}]

    response = TestClient(app).post("/api/v1/chat", json={"question": "  기록서 언제 써요?  ", "thread_id": "tab-1", "history": history})

    assert response.status_code == 200
    assert ChatResponse.model_validate(response.json()) == API_RESPONSE
    assert len(spy.calls) == 1
    question, passed_history = _question_and_history(spy.calls[0])
    assert question == "기록서 언제 써요?"
    assert passed_history == history
    kwargs = spy.calls[0][1]
    assert kwargs["answerer"] is fake_answerer
    assert callable(kwargs["classify_intent"])
    assert callable(kwargs["rag_chat"])


def test_api_legacy_chat_uses_run_ontology_chat(monkeypatch, fake_answerer) -> None:
    spy = SpyChat(API_RESPONSE)
    monkeypatch.setattr("app.api.routes.run_ontology_chat", spy)

    response = TestClient(app).post("/chat", json={"question": "기존 클라이언트 질문"})

    assert response.status_code == 200
    assert response.json()["answer"] == API_RESPONSE.answer
    assert response.headers["deprecation"] == "true"
    assert len(spy.calls) == 1


def test_api_chat_stream_uses_prepare_ontology_chat_stream(monkeypatch, fake_answerer) -> None:
    answer = "안내책자 기준 안내입니다.\n- 자기성장기록서 작성·제출\n  · 기한: 매월 11일 ~ 다음달 10일"
    calls: list[tuple[tuple, dict]] = []

    def fake_prepare(*args, **kwargs) -> PreparedChatStream:
        calls.append((args, kwargs))
        return PreparedChatStream(chunks=iter(answer.splitlines(keepends=True)), sources=[RAG_SOURCE],
                                  status="answered_from_pdf", needs_external_search=False, intent="rag")

    monkeypatch.setattr("app.api.routes.prepare_ontology_chat_stream", fake_prepare)

    response = TestClient(app).post("/api/v1/chat/stream", json={"question": "기록서 언제 써요?"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    tokens = [data["text"] for name, data in events if name == "token"]
    done = [data for name, data in events if name == "done"]
    assert "".join(tokens) == answer
    assert len(done) == 1
    parsed = ChatResponse.model_validate(done[0])
    assert parsed.answer == answer
    assert parsed.status == "answered_from_pdf"
    assert len(calls) == 1
    assert calls[0][1]["answerer"] is fake_answerer
    assert callable(calls[0][1]["classify_intent"])
    assert callable(calls[0][1]["rag_stream"])


def test_api_chat_stream_with_real_ontology_stream_round_trips(monkeypatch, layer) -> None:
    answerer, _ = make_answerer(layer, RECORD_LOOKUP)

    def fake_prepare(question, history, **kwargs) -> PreparedChatStream:
        return prepare_ontology_chat_stream(question, history, answerer=answerer,
                                            classify_intent=FakeClassifier(), rag_stream=FakeRagStream())

    monkeypatch.setattr("app.api.routes.get_chat_answerer", lambda: answerer)
    monkeypatch.setattr("app.api.routes.prepare_ontology_chat_stream", fake_prepare)

    response = TestClient(app).post("/api/v1/chat/stream", json={"question": "자기성장기록서 언제 써요?"})

    events = parse_sse(response.text)
    tokens = "".join(data["text"] for name, data in events if name == "token")
    done = ChatResponse.model_validate(next(data for name, data in events if name == "done"))
    assert tokens == done.answer
    assert done.status == "answered_from_pdf"
    assert "매월 11일 ~ 다음달 10일" in done.answer


def parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        name, data = None, None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[len("event: "):]
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        if name is not None:
            events.append((name, data))
    return events


# ---- /health: ontology_db 기준 ----


@pytest.fixture
def health_env(monkeypatch, tmp_path):
    class EnabledCache:
        enabled = True

    monkeypatch.setattr("app.api.routes.get_query_cache", lambda: EnabledCache())

    def apply(db_path: Path, *, faiss: bool) -> None:
        faiss_dir = tmp_path / "faiss_health"
        faiss_dir.mkdir(exist_ok=True)
        if faiss:
            (faiss_dir / "index.faiss").write_bytes(b"x")
        monkeypatch.setenv("FAISS_INDEX_DIR", str(faiss_dir))
        monkeypatch.setenv("ONTOLOGY_DB_PATH", str(db_path))
        get_settings.cache_clear()

    yield apply
    get_settings.cache_clear()


def test_health_with_ontology_db_and_missing_faiss_is_ok(real_db, health_env) -> None:
    health_env(real_db, faiss=False)

    body = TestClient(app).get("/health").json()

    assert body["dependencies"]["ontology_db"] == "ok"
    assert body["dependencies"]["faiss_index"] == "missing"
    assert body["status"] == "ok"


def test_health_with_missing_ontology_db_and_faiss_present_is_degraded(tmp_path, health_env) -> None:
    health_env(tmp_path / "missing.db", faiss=True)

    body = TestClient(app).get("/health").json()

    assert body["dependencies"]["ontology_db"] == "missing"
    assert body["dependencies"]["faiss_index"] == "ok"
    assert body["status"] == "degraded"


# ---- 리뷰 반영: 판정 질문이 RAG로 새지 않는다 ----


@pytest.mark.parametrize(
    ("question", "link"),
    [
        # LLM이 판정 질문인데 조회 액션을 골랐고 조회도 실패
        ("월세 계좌이체 돼?", OntologyLink(action="lookup_objects", object_ids=["OBL-NOPE-01"], question_type="judgment")),
        # LLM이 지출 질문을 정보 질문으로 잘못 표시(확정 이름이 질문에 있다)
        ("월세 계좌이체 돼?", OntologyLink(action="none", question_type="info")),
        # 확정 이름은 없지만 판정 표현이 있다
        ("쿠팡에서 키보드 사도 돼?", OntologyLink(action="none", question_type="info")),
        ("이거 청년수당으로 구매 가능해?", OntologyLink(action="lookup_objects", object_ids=[], question_type="info")),
    ],
    ids=["judgment_lookup_fail", "info_label_with_verified_hit", "info_label_with_judgment_phrase", "lookup_empty_judgment_phrase"],
)
def test_chat_mislabeled_judgment_question_never_calls_rag(layer, question, link) -> None:
    answerer, _ = make_answerer(layer, link)
    response, rag, _ = chat(question, answerer)
    assert_guidance(response)
    assert rag.calls == []


def test_chat_judgment_phrase_check_uses_current_question_only(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    history = [{"role": "user", "content": "월세 계좌이체 돼?"}, {"role": "assistant", "content": "조건부로 가능합니다."}]
    response, rag, _ = chat(INFO_QUESTION, answerer, history=history)
    assert len(rag.calls) == 1
    assert response == rag.response


def test_chat_classifier_error_continues_to_answerer(layer) -> None:
    answerer, _ = make_answerer(layer, PROHIBITED_LINK)

    def broken(_question: str) -> IntentDecision:
        raise RuntimeError("classifier down")

    response = run_ontology_chat(KEYBOARD_QUESTION, [], answerer=answerer, classify_intent=broken, rag_chat=FakeRagChat())
    assert response.status == "blocked_by_policy"
    assert answerer.questions == [KEYBOARD_QUESTION]


def test_stream_classifier_error_continues_to_answerer(layer) -> None:
    answerer, _ = make_answerer(layer, PROHIBITED_LINK)

    def broken(_question: str) -> IntentDecision:
        raise RuntimeError("classifier down")

    prepared = prepare_ontology_chat_stream(KEYBOARD_QUESTION, [], answerer=answerer, classify_intent=broken,
                                            rag_stream=FakeRagStream())
    assert prepared.status == "blocked_by_policy"


class BrokenChunks(FakeRagStream):
    def __call__(self, question: str, history: list | None = None) -> PreparedChatStream:
        self.calls.append((question, history))

        def chunks():
            yield "계좌는 "
            raise RuntimeError("llm stream cut")

        return PreparedChatStream(chunks=chunks(), sources=[RAG_SOURCE], status="answered_from_pdf",
                                  needs_external_search=False, intent="rag")


def test_stream_rag_chunk_error_returns_outage_answer(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    prepared, rag = stream(INFO_QUESTION, answerer, rag=BrokenChunks())
    assert len(rag.calls) == 1
    _, text = joined(prepared)
    assert text.splitlines()[0] == OUTAGE_FIRST_LINE
    assert "1566-3344" in text
    assert prepared.status == "insufficient_pdf_evidence"


def test_stream_rag_insufficient_evidence_becomes_guidance(layer) -> None:
    answerer, _ = make_answerer(layer, INFO_NONE)
    prepared, _ = stream(INFO_QUESTION, answerer, rag=FakeRagStream(["확인하지 못했습니다."], status="insufficient_pdf_evidence"))
    _, text = joined(prepared)
    assert text.splitlines()[0] == GUIDANCE_FIRST_LINE
    assert "1566-3344" in text


# ---- 조회 답 결론 가드(사용자 결정 2026-12-03) ----

VERDICT_FAQ = "FAQ-P31Q5-01"  # 답이 "가능합니다. ..."로 시작하는 판정문 FAQ(reviewed, 31쪽)


def _draft_variant(tmp_path_factory, name: str, draft_ids: set[str]) -> OntologyLayer:
    """실제 데이터에서 일부 객체만 draft로 되돌린 DB. 사람 검토 후에도 draft 경로를 확인한다."""
    import yaml

    directory = tmp_path_factory.mktemp(name)
    instances = directory / "instances"
    instances.mkdir()
    for path in sorted(INSTANCES_DIR.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for obj in doc.get("objects") or []:
            if obj["id"] in draft_ids:
                obj["review_status"] = "draft"
        (instances / path.name).write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    result = build_ontology_db(SCHEMA_PATH, instances, directory / "ontology.db", directory / "build_audit.db")
    assert result.ok, result.errors
    return OntologyLayer(directory / "ontology.db", directory / "audit.db", handlers=HANDLERS)


@pytest.fixture(scope="module")
def medical_draft_layer(tmp_path_factory) -> OntologyLayer:
    """의료비(SPD-MEDICAL-01)만 draft. draft 판정 경로(unclear → 안내 답)."""
    return _draft_variant(tmp_path_factory, "medical_draft", {"SPD-MEDICAL-01"})


@pytest.fixture(scope="module")
def faq_draft_layer(tmp_path_factory) -> OntologyLayer:
    """판정문 FAQ(FAQ-P31Q5-01)만 draft. 사람 검토(2026-12-03) 후에도 draft 판정문 제외 경로를 확인한다."""
    return _draft_variant(tmp_path_factory, "faq_draft", {VERDICT_FAQ})


def test_chat_judgment_lookup_of_only_verdict_faq_returns_guidance_without_rag(faq_draft_layer) -> None:
    link = OntologyLink(action="lookup_objects", object_ids=[VERDICT_FAQ], question_type="info")
    answerer, _ = make_answerer(faq_draft_layer, link)
    response, rag, _ = chat("다른 돈이랑 섞어 써도 돼?", answerer)
    assert_guidance(response)
    assert rag.calls == []
    assert "가능합니다" not in response.answer


def test_chat_info_lookup_of_only_draft_verdict_faq_defers_to_rag(faq_draft_layer) -> None:
    # 판정 신호가 없는 정보 질문: draft 판정문은 보여주지 않고 RAG(결론 가드 있음)가 보완한다.
    link = OntologyLink(action="lookup_objects", object_ids=[VERDICT_FAQ], question_type="info")
    answerer, _ = make_answerer(faq_draft_layer, link)
    response, rag, _ = chat("다른 계좌 돈과 합쳐 쓰는 것에 대해 알려줘", answerer)
    assert len(rag.calls) == 1
    assert response == rag.response


def test_chat_info_lookup_shows_reviewed_procedure_even_with_restriction_words(layer) -> None:
    # PRC-LOSSREPORT-01은 reviewed이고 "취소·수정 불가"는 절차 조건이다. 정보 질문에는 그대로 보여준다.
    link = OntologyLink(action="lookup_objects", object_ids=["PRC-LOSSREPORT-01"], question_type="info")
    answerer, _ = make_answerer(layer, link)
    response, rag, _ = chat("자격상실신고 방법 알려줘", answerer)
    assert rag.calls == []
    assert response.status == "answered_from_pdf"
    assert response.answer.splitlines()[0] == LOOKUP_FIRST_LINE


def test_chat_judgment_lookup_of_reviewed_procedure_with_verdict_returns_guidance(layer) -> None:
    link = OntologyLink(action="lookup_objects", object_ids=["PRC-LOSSREPORT-01"], question_type="info")
    answerer, _ = make_answerer(layer, link)
    response, rag, _ = chat("자격상실신고 취소 가능해?", answerer)
    assert_guidance(response)
    assert rag.calls == []


def test_chat_lookup_drops_verdict_faq_but_keeps_other_objects(faq_draft_layer) -> None:
    link = OntologyLink(action="lookup_objects", object_ids=[VERDICT_FAQ, "OBL-RECORD-01"], question_type="info")
    answerer, _ = make_answerer(faq_draft_layer, link)
    response, rag, _ = chat("자기성장기록서 알려줘", answerer)
    assert response.status == "answered_from_pdf"
    assert rag.calls == []
    assert response.answer.splitlines()[0] == LOOKUP_FIRST_LINE
    assert "매월 11일" in response.answer
    assert "가능합니다" not in response.answer
    faq = faq_draft_layer.get_object(VERDICT_FAQ)
    faq_only = {c["id"] for c in faq["citations"]} - {c["id"] for c in faq_draft_layer.get_object("OBL-RECORD-01")["citations"]}
    shown = {(s.page, s.excerpt) for s in response.sources}
    for cid in faq_only:
        citation = faq_draft_layer.get_object(cid)
        assert (citation.get("page"), citation.get("quote")) not in shown


def test_chat_info_lookup_shows_reviewed_verdict_faq(layer) -> None:
    # 사람 검토로 reviewed가 된 FAQ는 판정 신호 없는 정보 질문이면 책자 답(31쪽)을 그대로 보여준다.
    link = OntologyLink(action="lookup_objects", object_ids=[VERDICT_FAQ], question_type="info")
    answerer, _ = make_answerer(layer, link)
    response, rag, _ = chat("다른 계좌 돈과 합쳐 쓰는 것에 대해 알려줘", answerer)
    assert rag.calls == []
    assert response.status == "answered_from_pdf"
    assert "제3자 계좌" in response.answer
    assert 31 in {s.page for s in response.sources}


def test_chat_judgment_lookup_of_reviewed_verdict_faq_returns_guidance(layer) -> None:
    # reviewed여도 판정 질문에는 판정문을 조회 답으로 내지 않는다(strict).
    link = OntologyLink(action="lookup_objects", object_ids=[VERDICT_FAQ], question_type="info")
    answerer, _ = make_answerer(layer, link)
    response, rag, _ = chat("다른 돈이랑 섞어 써도 돼?", answerer)
    assert_guidance(response)
    assert rag.calls == []


def test_chat_lookup_of_both_rename_faqs_cites_pages_30_and_31(layer) -> None:
    # 책자 30쪽(개인정보 변경)과 31쪽(계좌·은행 정보 불일치)이 같은 질문에 서로 다른 답을 준다.
    link = OntologyLink(action="lookup_objects", object_ids=["FAQ-P30Q2-01", "FAQ-P31Q2-01"], question_type="info")
    answerer, _ = make_answerer(layer, link)
    response, rag, _ = chat("개명시 어떻게 알려야 하나요?", answerer)
    assert rag.calls == []
    assert response.status == "answered_from_pdf"
    assert "seoul_youth@seoul.go.kr" in response.answer
    assert "02-6023-8530" in response.answer
    assert {30, 31} <= {s.page for s in response.sources}


def test_chat_draft_category_unclear_returns_guidance_without_rag(medical_draft_layer) -> None:
    answerer, _ = make_answerer(medical_draft_layer, OntologyLink(action="evaluate_spending", target_id="SPD-MEDICAL-01"))
    response, rag, _ = chat("병원비도 돼?", answerer)
    assert_guidance(response)
    assert rag.calls == []

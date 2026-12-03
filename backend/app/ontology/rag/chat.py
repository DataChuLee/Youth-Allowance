"""챗봇(/chat·/chat/stream) 진입점: 질문 종류별 담당.

- 인사·일반 대화: 기존 일반 답변(의도 분류는 기존 rag/intent.py)
- 판정 질문: 온톨로지만. 판정하지 못하면 안내 답(RAG로 보내지 않는다)
- 정보 질문: 온톨로지 조회 → 못 찾으면 기존 RAG(정보 모드). RAG가 가능/불가 결론을 내거나 근거를 못 찾으면 안내 답으로 바꾼다
요청·응답·스트림 형식(ChatResponse, PreparedChatStream)은 기존과 같다.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator

from app.api.schemas import ChatResponse
from app.core.errors import IndexMissingError
from app.graph.state import IntentDecision
from app.graph.workflow import PreparedChatStream, _augment_question_with_history
from app.ontology.rag.answer import OntologyAnswer
from app.rag.generation import build_general_answer

ClassifyIntent = Callable[[str], IntentDecision]
RagChat = Callable[[str, list[dict]], ChatResponse]
RagStream = Callable[[str, list[dict]], PreparedChatStream]

# 정보 질문을 맡은 RAG 답변에 이런 판정 표현이 있으면 결론을 낸 것으로 보고 안내 답으로 바꾼다.
# 정보 답변에 흔한 "~할 수 있습니다"는 막지 않고, 쓰기·결제 동사와 붙은 경우만 판정으로 본다.
RAG_VERDICT_PATTERN = re.compile(
    r"가능|불가|수\s?없|(사용|쓸|쓰실|구매|구입|결제|살|사실|낼|내실|지출)(하실|할)?\s?수\s?있"
    r"|안\s?(됩|돼|되)|허용|금지|제한|대상이\s?아닙|인정되지\s?않|해당하지\s?않")


def _general(question: str) -> ChatResponse:
    return ChatResponse(answer=build_general_answer(question), sources=[], status="general_answer",
                        needs_external_search=False, intent="general_answer")


def to_chat_response(answer: OntologyAnswer) -> ChatResponse:
    """온톨로지 답(judgment·lookup·guidance)을 기존 응답 형식으로 바꾼다."""
    if answer.kind == "guidance":
        status, external = "insufficient_pdf_evidence", True
    elif answer.kind == "judgment" and answer.verdict == "prohibited":
        status, external = "blocked_by_policy", False
    else:
        status, external = "answered_from_pdf", False
    return ChatResponse(answer=answer.answer, sources=answer.sources, status=status,
                        needs_external_search=external, intent="rag")


def rag_needs_guidance(response: ChatResponse) -> bool:
    """RAG 답을 안내 답으로 바꿔야 하는가: 판정 결론을 냈거나(blocked_by_policy·판정 표현) 근거를 못 찾았다(문의처를 붙이려고)."""
    if response.status in ("blocked_by_policy", "insufficient_pdf_evidence"):
        return True
    return bool(RAG_VERDICT_PATTERN.search(response.answer or ""))


def _is_general(question: str, classify_intent: ClassifyIntent) -> bool:
    try:
        return classify_intent(question).intent == "general_answer"
    except Exception:
        return False  # 의도 분류가 실패하면 기존처럼 정책 질문으로 보고 계속한다


def _route(question: str, history: list[dict], *, answerer, classify_intent: ClassifyIntent):
    """('general'|'ontology'|'rag', 응답 또는 온톨로지 답)."""
    if _is_general(question, classify_intent):
        return "general", _general(question)
    answer = answerer.answer(question, link_text=_augment_question_with_history(question, history))
    if answer.kind == "defer_to_rag":
        return "rag", answer
    return "ontology", to_chat_response(answer)


def _guidance_response(answerer) -> ChatResponse:
    return to_chat_response(answerer.guidance())


def run_ontology_chat(question: str, history: list[dict], *, answerer, classify_intent: ClassifyIntent,
                      rag_chat: RagChat) -> ChatResponse:
    route, value = _route(question, history, answerer=answerer, classify_intent=classify_intent)
    if route != "rag":
        return value
    try:
        response = rag_chat(question, history)
    except IndexMissingError:
        return _guidance_response(answerer)  # PDF 인덱스가 없으면 정보 질문 보완을 못 한다
    return _guidance_response(answerer) if rag_needs_guidance(response) else response


def _lines(text: str) -> Iterator[str]:
    yield from text.splitlines(keepends=True)


def prepare_ontology_chat_stream(question: str, history: list[dict], *, answerer, classify_intent: ClassifyIntent,
                                 rag_stream: RagStream) -> PreparedChatStream:
    route, value = _route(question, history, answerer=answerer, classify_intent=classify_intent)
    if route == "rag":
        try:
            prepared = rag_stream(question, history)
        except IndexMissingError:
            value = _guidance_response(answerer)
        else:
            value = _checked_stream(prepared, answerer)
    return PreparedChatStream(chunks=_lines(value.answer), sources=value.sources, status=value.status,
                              needs_external_search=value.needs_external_search, intent=value.intent)


def _checked_stream(prepared: PreparedChatStream, answerer) -> ChatResponse:
    """RAG 스트림을 다 받아 결론 가드를 적용한다(판정 표현은 끝까지 봐야 알 수 있어 버퍼링한다. 정보 질문만 이 경로로 온다).

    StreamingResponse를 만들기 전에 실행되므로, 스트림 도중 오류가 HTTP 500이 되지 않게 안내 답으로 바꾼다.
    """
    try:
        text = "".join(prepared.chunks)
    except Exception:
        return _guidance_response(answerer)
    candidate = ChatResponse(answer=text, sources=prepared.sources, status=prepared.status,
                             needs_external_search=prepared.needs_external_search, intent=prepared.intent)
    return _guidance_response(answerer) if rag_needs_guidance(candidate) else candidate


def rag_info_mode_dependencies():
    """정보 질문용 기존 RAG 호출(rules 분기 끔, 의도 분류는 이미 했으니 다시 하지 않음)."""
    from app.core.config import get_settings
    from app.graph.workflow import prepare_chat_stream, run_chat_graph

    settings = get_settings().model_copy(update={"rules_enabled": False})
    skip_intent = lambda _q: IntentDecision(intent="rag", reason="ontology router")  # noqa: E731

    def rag_chat(question: str, history: list[dict]) -> ChatResponse:
        return run_chat_graph(question, classify_intent=skip_intent, settings=settings, history=history)

    def rag_stream(question: str, history: list[dict]) -> PreparedChatStream:
        return prepare_chat_stream(question, classify_intent=skip_intent, settings=settings, history=history)

    return rag_chat, rag_stream

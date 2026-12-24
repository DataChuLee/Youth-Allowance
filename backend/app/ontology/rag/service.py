"""질문 → 연결 → 판정·조회 → 답변. 질문 종류별 담당(계획 2026-12-02):

- 판정 질문(가능 여부·자격·상실·성공금·회차): 온톨로지만 답한다. 판정하지 못하면 안내 답(guidance)이고 RAG로 보내지 않는다.
- 정보 질문(내용·기간·방법·연락처): 온톨로지 조회(lookup)를 먼저 하고, 못 찾으면 defer_to_rag로 기존 RAG에 맡긴다.
  단, 판정 대상의 확정 이름이나 판정 표현이 질문에 있으면 LLM 표시와 상관없이 안내 답이다(may_defer_to_rag).
- 연결 자체가 실패하면(LLM 오류 등) 질문 종류를 모르니 안전한 쪽인 안내 답으로 간다.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable

from app.core.errors import AppError
from app.core.llm import log_llm_failure, openai_client_options
from app.ontology.rag.answer import (
    GUIDANCE_HEADLINE,
    LOOKUP_ACTION,
    OUTAGE_HEADLINE,
    OntologyAnswer,
    compose_answer,
    compose_guidance_answer,
    compose_lookup_answer,
    defer_to_rag_answer,
    guard_explanation,
    split_lookup_objects,
)
from app.ontology.rag.linker import (
    JUDGMENT_ACTIONS,
    OntologyLink,
    alias_hits,
    booklet_year,
    build_catalog,
    has_unconfirmed_term,
    to_action_payload,
)
from app.ontology.rag.prompts import EXPLAIN, LINK

logger = logging.getLogger(__name__)

LinkFn = Callable[[str, str], OntologyLink]
ExplainFn = Callable[[str, str], str]


class OntologyAnswerer:
    def __init__(self, layer, link: LinkFn, explain: ExplainFn | None = None) -> None:
        self.layer = layer
        self.link = link
        self.explain = explain

    def system_prompt(self, hints: list[str]) -> str:
        year = booklet_year(self.layer)
        year_line = f"- {year}년 기준 날짜다. 연도가 없으면 {year}년으로 본다.\n" if year else ""
        prompt = LINK.system.format(catalog=build_catalog(self.layer), year_line=year_line)
        if hints:
            prompt += "\n\n질문에 그대로 나온 목록 표현: " + ", ".join(hints)
        return prompt

    def answer(self, question: str, *, link_text: str | None = None) -> OntologyAnswer:
        """항상 답을 돌려준다(kind: judgment·lookup·guidance·defer_to_rag).

        별칭·미확인 표현·판정 표현 검사는 지금 질문(question)만 본다. 연결 LLM에는 대화 기록을 붙인 link_text를 준다.
        """
        try:
            hits = alias_hits(self.layer, question)
        except AppError:
            return self.guidance()  # DB 없음 등
        # 책자만으로 같은 범주라고 확정할 수 없는 표현은 판정 질문으로 보고 안내 답을 준다(RAG로 보내지 않는다).
        if has_unconfirmed_term(hits):
            return self.guidance(hits)
        try:
            link = self.link(self.system_prompt([f"{h.term}({h.object_id})" for h in hits if h.verified]), link_text or question)
        except Exception as exc:
            # 연결 실패: 질문 종류를 모르니 RAG로 보내지 않는다. 책자에 답이 없는 것처럼 말하지도 않는다.
            log_llm_failure(logger, "온톨로지 연결", exc)
            return self.outage()
        if link.unverified_alias:
            return self.guidance(hits)
        if link.action == LOOKUP_ACTION:
            return self._lookup(question, link, hits) or self._fallback(question, link, hits)
        if link.action in JUDGMENT_ACTIONS:
            return self._judge(question, link, hits) or self.guidance(hits)
        return self._fallback(question, link, hits)  # action none

    def _fallback(self, question: str, link: OntologyLink, hits) -> OntologyAnswer:
        """온톨로지로 답하지 못했을 때: 정보 질문만 RAG에 맡기고, 판정 신호가 하나라도 있으면 안내 답."""
        return defer_to_rag_answer() if may_defer_to_rag(question, link, hits) else self.guidance(hits)

    def guidance(self, hits=()) -> OntologyAnswer:
        """안내 답(안내책자로 확인할 수 없음 + 데이터의 문의처). 챗봇 라우터도 쓴다."""
        return self._guidance(GUIDANCE_HEADLINE, hits)

    def outage(self) -> OntologyAnswer:
        """LLM 장애로 답을 확인하지 못했을 때의 안내 답(일시적인 오류 + 문의처)."""
        return self._guidance(OUTAGE_HEADLINE)

    def _guidance(self, headline: str, hits=()) -> OntologyAnswer:
        try:
            return compose_guidance_answer(self.layer, hits=hits, headline=headline)
        except AppError:
            # DB를 읽을 수 없으면 문의처도 데이터에서 못 찾는다. 고정 안내 문장만 준다.
            return OntologyAnswer(action="guidance", verdict="unclear", answer=headline, kind="guidance")

    def _lookup(self, question: str, link: OntologyLink, hits) -> OntologyAnswer | None:
        """온톨로지 조회. 못 찾으면 None(호출한 쪽 _fallback이 RAG에 맡길지 안내 답을 줄지 정한다).

        질문에 판정 신호가 있으면(strict) reviewed 객체의 판정 표현도 빼고, 모두 빠지면 RAG로 보내지 않고 안내 답이다.
        판정 신호가 없는 정보 질문은 draft 판정문만 빼고, 모두 빠지면 _fallback(RAG 보완, 결론 가드 있음)으로 간다.
        """
        if not link.object_ids:
            return None
        try:
            result = self.layer.run_action(LOOKUP_ACTION, {"object_ids": link.object_ids}, actor="agent")["result"]
        except AppError:
            return None  # LLM이 없는 ID·조회 대상이 아닌 타입을 냈다
        strict = not may_defer_to_rag(question, link, hits)
        shown, dropped = split_lookup_objects(result, strict=strict)
        if dropped and not shown and strict:
            return self.guidance(hits)
        return compose_lookup_answer(self.layer, result, strict=strict)

    def _judge(self, question: str, link: OntologyLink, hits) -> OntologyAnswer | None:
        """판정 질문. 판정하지 못하면 None(호출한 쪽이 안내 답으로 바꾼다)."""
        try:
            return self._answer(question, link, hits)
        except AppError:
            return None  # 없는 ID·허용값 밖·판정 오류

    def _reconcile_payment(self, link: OntologyLink, hits) -> OntologyLink | None:
        """결제수단 칸을 질문의 확정 결제수단과 맞춘다. 맞출 수 없으면 None(판정하지 않음)."""
        if link.action != "evaluate_spending":
            return link
        verified = sorted({h.object_id for h in hits if h.verified
                           and (self.layer.get_object(h.object_id) or {}).get("type") == "PaymentMethod"})
        if verified:
            if link.payment_id is None and len(verified) == 1:
                return link.model_copy(update={"payment_id": verified[0]})  # LLM이 비워도 질문의 결제수단으로
            if link.payment_id not in verified:
                return None
            return link
        if link.payment_id is None and link.payment_mentioned:
            return None  # 결제수단을 말했지만 목록의 결제수단으로 고르지 못했다(예: 데이터에 없는 페이)
        return link

    def _answer(self, question: str, link: OntologyLink, hits) -> OntologyAnswer | None:
        link = self._reconcile_payment(link, hits)
        if link is None:
            return None
        converted = to_action_payload(self.layer, link)
        if converted is None:
            return None
        action, payload, assumed = converted
        result = self.layer.run_action(action, payload, actor="agent")["result"]  # 없는 ID·허용값 밖이면 AppError
        composed = compose_answer(self.layer, action, result, assumed, payment_given="payment_id" in payload)
        # 불가 판정에는 보조 설명을 붙이지 않는다(다른 결제 경로를 권하는 등 반대 결론이 섞일 수 있어서).
        if composed is None or self.explain is None or composed.verdict == "prohibited":
            return composed
        try:
            raw = self.explain(EXPLAIN.system, EXPLAIN.user.format(question=question, verdict=composed.answer))
        except Exception as exc:
            log_llm_failure(logger, "보조 설명", exc)
            return composed  # 보조 설명은 덧붙이는 것이라 실패하면 템플릿 결론만 준다
        extra = guard_explanation(composed.verdict, raw)
        if extra:
            composed.answer = f"{composed.answer}\n\n{extra}"
        return composed


# 판정 질문에 흔한 표현. LLM이 정보 질문으로 표시해도 이런 표현이 있으면 RAG로 보내지 않는다(안전장치).
JUDGMENT_PHRASE = re.compile(
    r"가능|되나요|될까요|되는지|돼\s*\?|돼요\s*\?|사도|써도|내도|해도|할\s?수\s?있|살\s?수\s?있|받을\s?수\s?있"
    r"|쓸\s?수\s?있|낼\s?수\s?있|괜찮|되냐|됨\s*\?|지원(해|되)")


def may_defer_to_rag(question: str, link: OntologyLink, hits) -> bool:
    """RAG에 맡겨도 되는 정보 질문인가. 아래가 모두 맞을 때만 True다.

    - LLM이 정보 질문으로 표시했고 판정 액션을 고르지 않았다
    - 질문에 판정 대상(지출 항목·결제수단·제한 업종·계좌 행위)의 확정 이름이 없다
    - 질문에 판정 표현(가능·되나요·사도 등)이 없다
    """
    if link.question_type != "info" or link.action in JUDGMENT_ACTIONS:
        return False
    if any(h.verified for h in hits):
        return False
    return not JUDGMENT_PHRASE.search(question)


def create_answerer(settings=None) -> OntologyAnswerer:
    """실제 OpenAI 모델을 쓰는 답변기(로컬 실행용)."""
    from langchain_openai import ChatOpenAI

    from app.core.config import get_settings
    from app.ontology.api import default_handlers
    from app.ontology.layer import OntologyLayer

    resolved = settings or get_settings()
    layer = OntologyLayer(resolved.ontology_db_path, resolved.ontology_audit_db_path, default_handlers())
    options = openai_client_options(resolved)
    linker = ChatOpenAI(model=resolved.openai_rule_mapper_model, temperature=0, metadata=LINK.metadata, **options
                        ).with_structured_output(OntologyLink, method="function_calling")
    writer = ChatOpenAI(model=resolved.openai_answer_model or resolved.openai_chat_model, temperature=0,
                        metadata=EXPLAIN.metadata, **options)

    def link(system: str, question: str) -> OntologyLink:
        return OntologyLink.model_validate(linker.invoke([("system", system), ("human", LINK.user.format(question=question))]))

    def explain(system: str, text: str) -> str:
        return str(writer.invoke([("system", system), ("human", text)]).content)

    return OntologyAnswerer(layer, link, explain)

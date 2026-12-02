"""질문 → 연결 → 판정 → 답변. 연결·판정이 안 되면 None을 돌려 기존 RAG로 넘길 수 있게 한다."""

from __future__ import annotations

from collections.abc import Callable

from app.core.errors import AppError
from app.ontology.rag.answer import OntologyAnswer, compose_answer, guard_explanation
from app.ontology.rag.linker import (
    LINK_SYSTEM_PROMPT,
    OntologyLink,
    alias_hits,
    booklet_year,
    build_catalog,
    has_unconfirmed_term,
    to_action_payload,
)

LinkFn = Callable[[str, str], OntologyLink]
ExplainFn = Callable[[str, str], str]

EXPLAIN_SYSTEM_PROMPT = """너는 서울시 청년수당 안내 챗봇이다. 아래 판정 결론은 이미 정해졌고 바꿀 수 없다.
결론을 반복하거나 뒤집지 말고, 사용자가 실제로 하면 되는 일을 1~2문장으로 덧붙여라(예: 결제 방법, 준비할 것).
판정과 근거에 없는 사실은 지어내지 마라."""


class OntologyAnswerer:
    def __init__(self, layer, link: LinkFn, explain: ExplainFn | None = None) -> None:
        self.layer = layer
        self.link = link
        self.explain = explain

    def system_prompt(self, hints: list[str]) -> str:
        year = booklet_year(self.layer)
        year_line = f"- {year}년 기준 날짜다. 연도가 없으면 {year}년으로 본다.\n" if year else ""
        prompt = LINK_SYSTEM_PROMPT.format(catalog=build_catalog(self.layer), year_line=year_line)
        if hints:
            prompt += "\n\n질문에 그대로 나온 목록 표현: " + ", ".join(hints)
        return prompt

    def answer(self, question: str) -> OntologyAnswer | None:
        try:
            return self._answer(question)
        except AppError:
            return None  # DB 없음·핸들러 실패 등: 판정하지 않고 기존 RAG로 넘긴다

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

    def _answer(self, question: str) -> OntologyAnswer | None:
        hits = alias_hits(self.layer, question)
        # 책자만으로 같은 범주라고 확정할 수 없는 표현이 있으면(확정된 이름으로 따로 잡히지 않는 한) 판정하지 않는다.
        if has_unconfirmed_term(hits):
            return None
        link = self.link(self.system_prompt([f"{h.term}({h.object_id})" for h in hits if h.verified]), question)
        if link.unverified_alias:
            return None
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
        extra = guard_explanation(composed.verdict, self.explain(EXPLAIN_SYSTEM_PROMPT, f"질문: {question}\n\n판정:\n{composed.answer}"))
        if extra:
            composed.answer = f"{composed.answer}\n\n{extra}"
        return composed


def create_answerer(settings=None) -> OntologyAnswerer:
    """실제 OpenAI 모델을 쓰는 답변기(로컬 실행용)."""
    from langchain_openai import ChatOpenAI

    from app.core.config import get_settings
    from app.ontology.api import default_handlers
    from app.ontology.layer import OntologyLayer

    resolved = settings or get_settings()
    layer = OntologyLayer(resolved.ontology_db_path, resolved.ontology_audit_db_path, default_handlers())
    linker = ChatOpenAI(api_key=resolved.openai_api_key, model=resolved.openai_rule_mapper_model, temperature=0
                        ).with_structured_output(OntologyLink, method="function_calling")
    writer = ChatOpenAI(api_key=resolved.openai_api_key, model=resolved.openai_answer_model or resolved.openai_chat_model, temperature=0)

    def link(system: str, question: str) -> OntologyLink:
        return OntologyLink.model_validate(linker.invoke([("system", system), ("human", question)]))

    def explain(system: str, text: str) -> str:
        return str(writer.invoke([("system", system), ("human", text)]).content)

    return OntologyAnswerer(layer, link, explain)

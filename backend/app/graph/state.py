from typing import Any, Literal

from pydantic import BaseModel, Field

from app.api.schemas import Source
from app.rag.models import EvidenceDecision, PolicyDecision, RetrievedDocument


class GraphState(BaseModel):
    question: str
    intent: Literal["general_answer", "rag"] = "rag"
    search_queries: list[str] = Field(default_factory=list)
    retrieved_documents: list[RetrievedDocument] = Field(default_factory=list)
    evidence: EvidenceDecision = Field(default_factory=EvidenceDecision)
    policy: PolicyDecision = Field(default_factory=PolicyDecision)
    answer: str = ""
    sources: list[Source] = Field(default_factory=list)
    status: Literal[
        "general_answer",
        "answered_from_pdf",
        "insufficient_pdf_evidence",
        "blocked_by_policy",
    ] = "insufficient_pdf_evidence"
    needs_external_search: bool = True
    # 규칙 계층이 결론을 냈을 때만 채운다(app.rules.handlers.RuleVerdict). None이면 RAG 경로로 간다.
    rule_verdict: Any = None
    rule_domain: str = ""
    # 요청에 포함된 최근 대화 문맥이며 그래프 실행이 끝나면 폐기한다.
    messages: list[dict] = Field(default_factory=list)

    model_config = {"arbitrary_types_allowed": True}

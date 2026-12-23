"""RAG 단계(검색·근거 판단·의도 분류·정책 판단)가 주고받는 타입."""

from typing import Literal

from langchain_core.documents import Document
from pydantic import BaseModel, Field


class RetrievedDocument(BaseModel):
    document: Document
    score: float

    model_config = {"arbitrary_types_allowed": True}


class EvidenceDecision(BaseModel):
    is_sufficient: bool = False
    support_level: Literal["direct", "inferable", "insufficient"] = "insufficient"
    reason: str = ""
    source_chunk_ids: list[str] = Field(default_factory=list)


class IntentDecision(BaseModel):
    intent: Literal["general_answer", "rag"] = "rag"
    reason: str = ""


class PolicyBlocker(BaseModel):
    key: str
    label: str
    message: str
    source_chunk_ids: list[str] = Field(default_factory=list)


class PolicyDecision(BaseModel):
    decision: Literal["blocked", "conditional", "insufficient"] = "insufficient"
    reason: str = ""
    matched_blockers: list[PolicyBlocker] = Field(default_factory=list)
    source_chunk_ids: list[str] = Field(default_factory=list)

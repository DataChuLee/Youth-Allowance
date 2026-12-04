"""질문을 온톨로지 액션과 입력에 연결한다.

1. 이름·별칭 정확 일치(alias_hits): 빠른 후보이자, 책자만으로 확정할 수 없는 표현(unverified_aliases)을 거르는 장치
2. LLM이 정해진 칸(OntologyLink)을 채운다. 고르는 ID는 build_catalog 목록 안이고, 결론은 정하지 않는다
3. to_action_payload가 액션 입력으로 바꾸고, 실제 검증은 레이어의 run_action이 한다(없는 ID·허용값 밖이면 거부)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from app.ontology.handlers.lookup import lookup_target_types

LINKABLE_TYPES = ("SpendingCategory", "PaymentMethod", "RestrictedIndustry", "AccountAction")
ActionName = Literal[
    "check_eligibility", "evaluate_spending", "check_loss", "calc_employment_bonus", "find_round", "explain_exceptions",
    "lookup_objects", "none",
]
QuestionType = Literal["judgment", "info", "general"]
JUDGMENT_ACTIONS = frozenset(
    {"check_eligibility", "evaluate_spending", "check_loss", "calc_employment_bonus", "find_round", "explain_exceptions"}
)


class OntologyLink(BaseModel):
    question_type: QuestionType = Field(
        default="judgment",
        description="judgment=가능 여부·자격·상실·성공금·회차 판정, info=내용·기간·방법·연락처 등 정보, general=인사·잡담",
    )
    action: ActionName = Field(description="판정 액션 또는 정보 질문의 lookup_objects. 맞는 대상이 없으면 none")
    object_ids: list[str] = Field(default_factory=list, description="lookup_objects: 정보를 보여줄 목록의 객체 ID")
    target_id: str | None = Field(default=None, description="evaluate_spending: 목록의 지출 항목·업종·계좌 행위 ID")
    payment_id: str | None = Field(default=None, description="evaluate_spending: 질문에 나온 결제수단 ID. 없으면 null")
    object_id: str | None = Field(default=None, description="explain_exceptions: 예외를 설명할 객체 ID")
    age: int | None = Field(default=None, description="질문에 나온 만 나이")
    is_veteran: bool | None = Field(default=None, description="제대군인이면 true")
    residence_seoul: bool | None = Field(default=None, description="서울 거주 여부가 질문에 나오면 true/false")
    income_band: str | None = Field(default=None, description="le_50 | gt_50_le_150 | gt_150 (중위소득 %)")
    employment_status: str | None = Field(default=None, description="unemployed | short_term | employed")
    student_status: str | None = Field(default=None, description="none | enrolled | on_leave | grad_school | open_university | expected_graduate")
    flags: list[str] = Field(default_factory=list, description="insured_worker | similar_program | past_participant | basic_livelihood | unemployment_benefit | military")
    event: str | None = Field(default=None, description="check_loss 사건: employment | startup | further_education | relocation | enlistment | similar_program | unemployment_benefit | voluntary_quit")
    education_kind: str | None = Field(default=None, description="check_loss 진학일 때 학교 종류(student_status 값)")
    report_date: str | None = Field(default=None, description="calc_employment_bonus: 자격상실 신고일 YYYY-MM-DD")
    date: str | None = Field(default=None, description="find_round: 날짜 YYYY-MM-DD")
    unverified_alias: bool = Field(default=False, description="목록의 [미확인 표현]으로만 연결했으면 true")
    payment_mentioned: bool = Field(default=False, description="질문에 결제수단(카드·이체·페이 등)이 나오면 true. payment_id를 못 골라도 true로 둔다")


@dataclass(frozen=True)
class AliasHit:
    object_id: str
    term: str
    verified: bool


def _compact(text: str) -> str:
    # 띄어쓰기만 다른 표현("토스 페이")도 같은 표현으로 본다.
    return "".join(text.split())


def alias_hits(layer, question: str) -> list[AliasHit]:
    """질문에 이름·별칭이 들어 있는 객체(띄어쓰기 무시). 미확인 표현은 verified=False."""
    compact = _compact(question)
    hits: list[AliasHit] = []
    for type_name in LINKABLE_TYPES:
        for obj in layer.get_objects(type_name):
            for term in [*(obj.get("names") or []), *(obj.get("aliases") or [])]:
                if term and _compact(term) in compact:
                    hits.append(AliasHit(obj["id"], term, True))
            for term in obj.get("unverified_aliases") or []:
                if term and _compact(term) in compact:
                    hits.append(AliasHit(obj["id"], term, False))
    return hits


def has_unconfirmed_term(hits: list[AliasHit]) -> bool:
    """책자만으로 확정할 수 없는 표현이 가리키는 객체가, 질문의 확정된 이름으로는 잡히지 않으면 True.

    예: "토스페이로 월세" — 월세는 확정이지만 토스페이(간편결제 미확인 표현)는 확정이 아니라 결론이 바뀔 수 있다.
    """
    verified = {h.object_id for h in hits if h.verified}
    return any(not h.verified and h.object_id not in verified for h in hits)


def _line(obj: dict) -> str:
    names = [*(obj.get("names") or []), *(obj.get("aliases") or [])]
    line = f"- {obj['id']}: {', '.join(names)}"
    if obj.get("unverified_aliases"):
        line += f" [미확인 표현: {', '.join(obj['unverified_aliases'])}]"
    return line


def build_catalog(layer) -> str:
    """LLM 프롬프트용 목록. ID와 이름만 주고 결론 값(verdict 등)은 주지 않는다."""
    sections = [("결제수단(payment_id)", "PaymentMethod"), ("지출 항목(target_id)", "SpendingCategory"),
                ("계좌 행위(target_id)", "AccountAction"), ("카드 사용 불가 업종(target_id)", "RestrictedIndustry")]
    lines: list[str] = []
    for title, type_name in sections:
        lines.append(f"[{title}]")
        lines += [_line(obj) for obj in layer.get_objects(type_name)]
    lines.append("[자격 상실 사건(event)]")
    lines += [f"- {obj['event']}: {', '.join(obj.get('names') or [])}" for obj in layer.get_objects("LossReason")]
    lines.append("[예외 설명 대상(object_id)]")
    for type_name in ("Requirement", "Exclusion", "LossReason", "Obligation"):
        lines += [f"- {obj['id']}: {', '.join(obj.get('names') or [])}" for obj in layer.get_objects(type_name)]
    lines.append("[정보 조회 대상(object_ids)]")
    for type_name in sorted(lookup_target_types(layer)):
        lines += [f"- {obj['id']}: {', '.join(obj.get('names') or [])}" for obj in layer.get_objects(type_name)]
    return "\n".join(lines)


LINK_SYSTEM_PROMPT = """너는 서울시 청년수당 질문을 온톨로지 판정 액션과 입력에 연결하는 분류기다. 결론(가능/불가)은 정하지 않는다.

question_type:
- judgment: 가능 여부("~해도 되나요/돼요/가능한가요/받을 수 있나요"), 신청 자격, 자격 상실, 취업성공금 금액·지급일, 특정 날짜의 회차
- info: 내용·기간·방법·절차·연락처·서류 목록처럼 정보를 묻는 질문. action은 lookup_objects, object_ids는 [정보 조회 대상]에서 고른다(없으면 빈 목록)
- general: 인사·잡담

액션:
- evaluate_spending: 무엇을 사거나 내는 데 청년수당을 써도 되는지(지출 가능 여부). target_id는 목록의 지출 항목·계좌 행위·업종 ID, payment_id는 질문에 나온 결제수단 ID(없으면 null)
- check_eligibility: 신청 자격이 되는지. 질문에 나온 사실만 채운다(나이·제대군인·거주·소득 구간·고용 상태·학적·flags)
- check_loss: 참여 중 어떤 일이 생기면 자격을 잃는지. event와 진학이면 education_kind
- calc_employment_bonus: 취업성공금이 얼마이고 언제 나오는지. report_date(YYYY-MM-DD)
- find_round: 날짜 기준 회차·자기성장기록서 작성 기간·지급일. date(YYYY-MM-DD)
- explain_exceptions: 어떤 규칙에 어떤 예외가 있는지. object_id
- lookup_objects: 정보 질문. object_ids
- none: 위에 해당하지 않거나 목록에 맞는 대상이 없음

연결 원칙:
- 목록의 이름·표현과 뜻이 같은 경우만 연결한다. 책자에 없는 물건은 목록 항목의 범주에 분명히 들 때만 연결한다.
- 질문에 결제수단이 나오면 payment_mentioned=true로 두고, 목록에 맞는 결제수단이 있으면 payment_id에 넣는다.
- 질문 속 표현이 [미확인 표현]에만 해당하면 그 항목에 연결하고 unverified_alias=true로 둔다.
- 카드 결제는 청년수당 체크카드, 계좌에서 보내는 돈은 계좌이체, 개인 돈으로 먼저 내고 돌려받기는 보전이다.
{year_line}
목록:
{catalog}"""


def booklet_year(layer) -> int | None:
    years = [p.get("booklet_year") for p in layer.get_objects("Program")]
    return years[0] if len(years) == 1 else None


def eligibility_defaults(layer) -> dict:
    """질문에 없는 자격 입력을 채울 통과값. 나이는 데이터의 나이 요건 하한을 쓴다(코드에 숫자를 두지 않는다)."""
    ages = [r.get("min_value") for r in layer.get_objects("Requirement", filters={"kind": "age"})]
    # 나이 요건이 정확히 하나일 때만 쓴다(데이터가 늘어 모호해지면 기본값을 두지 않는다).
    age = int(ages[0]) if len(ages) == 1 and ages[0] is not None else None
    return {"residence_seoul": True, "income_band": "gt_50_le_150", "employment_status": "unemployed",
            "student_status": "none", "age": age}


ACTION_FIELDS = {
    "evaluate_spending": ("target_id", "payment_id"),
    "check_loss": ("event", "education_kind"),
    "calc_employment_bonus": ("report_date",),
    "find_round": ("date",),
    "explain_exceptions": ("object_id",),
    "lookup_objects": ("object_ids",),
}
ELIGIBILITY_FIELDS = ("age", "is_veteran", "residence_seoul", "income_band", "employment_status", "student_status", "flags")


def to_action_payload(layer, link: OntologyLink) -> tuple[str, dict, list[str]] | None:
    """(액션, 입력, 가정한 입력 필드). 연결할 액션이 없으면 None."""
    if link.action == "none":
        return None
    values = link.model_dump()
    if link.action == "check_eligibility":
        payload = {k: values[k] for k in ELIGIBILITY_FIELDS if values[k] not in (None, [])}
        assumed = []
        for key, default in eligibility_defaults(layer).items():
            if key not in payload and default is not None:
                payload[key] = default
                assumed.append(key)
        if "flags" not in payload:
            # 제외 대상(기초생활수급·실업급여·유사 사업 등)을 묻지 않았으니 해당하지 않는다고 확정할 수 없다.
            assumed.append("flags")
        return link.action, payload, assumed
    payload = {k: values[k] for k in ACTION_FIELDS[link.action] if values[k] is not None}
    return link.action, payload, []

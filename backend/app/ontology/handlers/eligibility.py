"""check_eligibility: 신청 자격 판정(책자 7쪽).

순서는 SPEC ④대로 요건 평가 → 제외 대상 → 예외(override)다. 예외에 해당해도 다른 확인이 남으므로
allowed가 아니라 conditional을 준다(rules 기준선과 같다).
"""

from __future__ import annotations

from typing import Any

from app.ontology.handlers.common import citation_ids_of, is_reviewed, triggers_match

FAIL, EXCEPTION, PASS, UNKNOWN = "fail", "exception", "pass", "unknown"

# 소득 구간의 (하한 초과, 상한 이하). 요건의 min_value(초과)·max_value(이하)와 비교한다.
# 입력 enum(le_50 등)의 뜻을 정한 값이다. 책자의 소득 기준이 바뀌면 이 표와 schema.yaml의 enum을 함께 바꾼다.
INCOME_BANDS = {"le_50": (0.0, 50.0), "gt_50_le_150": (50.0, 150.0), "gt_150": (150.0, float("inf"))}


def _exceptions(layer, target_id: str, payload: dict, effects: set[str]) -> list[dict]:
    """대상을 가리키는 예외 중 입력이 trigger에 맞고 효과가 effects인 것."""
    return [
        link["object"] for link in layer.links_of(target_id, "exception_of", reverse=True)
        if link["object"].get("effect") in effects and triggers_match(link["object"].get("triggers"), payload)
    ]


def _check_age(layer, req: dict, payload: dict) -> tuple[str, dict | None]:
    age = payload["age"]
    if req.get("min_value") is not None and age < req["min_value"]:
        return FAIL, None
    if req.get("max_value") is not None and age > req["max_value"]:
        # 상한을 넘으면 상한을 늘리는 예외(제대군인 등)를 본다.
        for exc in _exceptions(layer, req["id"], payload, {"extend"}):
            if exc.get("max_value") is not None and age <= exc["max_value"]:
                return EXCEPTION, exc
        return FAIL, None
    return PASS, None


def income_in_range(band: str, minimum: float | None, maximum: float | None) -> bool:
    low, high = INCOME_BANDS[band]
    return (minimum is None or low >= minimum) and (maximum is None or high <= maximum)


def _check_income(layer, req: dict, payload: dict) -> tuple[str, dict | None]:
    return (PASS if income_in_range(payload["income_band"], req.get("min_value"), req.get("max_value")) else FAIL), None


def _check_employment(layer, req: dict, payload: dict) -> tuple[str, dict | None]:
    status = payload["employment_status"]
    if status == "unemployed":
        return PASS, None
    for exc in _exceptions(layer, req["id"], payload, {"allow", "allow_if"}):
        return EXCEPTION, exc
    return FAIL, None


def _check_residence(layer, req: dict, payload: dict) -> tuple[str, dict | None]:
    return (PASS if payload["residence_seoul"] else FAIL), None


def _check_education(layer, req: dict, payload: dict) -> tuple[str, dict | None]:
    # 학력 요건(졸업·졸업 예정)은 재학·휴학 제외 대상으로 판정한다. 여기서는 통과로 둔다.
    return PASS, None


# 요건 kind → 입력 확인. kind enum은 schema.yaml에 고정이다(계획의 하드코딩 경계).
REQUIREMENT_CHECKS = {
    "age": _check_age,
    "income": _check_income,
    "employment": _check_employment,
    "residence": _check_residence,
    "education": _check_education,
}


def decide(effects: list[str]) -> str:
    if FAIL in effects:
        return "prohibited"
    if UNKNOWN in effects:
        return "unclear"
    if EXCEPTION in effects:
        return "conditional"
    return "allowed"


def check_eligibility(layer, payload: dict[str, Any]) -> dict:
    payload = {**payload, "flags": payload.get("flags") or []}
    matched: list[dict] = []
    conditions: list[str] = []
    used: list[dict] = []

    def record(obj: dict, effect: str, exc: dict | None = None) -> None:
        # 판정에 쓴 객체(요건·제외와 그 결과를 바꾼 예외)가 draft면 확정하지 않는다(SPEC 질문 2).
        # 통과도 확인된 데이터로만 센다: draft 요건을 통과해도 allowed가 아니라 unclear다.
        if not is_reviewed(obj) or (exc is not None and not is_reviewed(exc)):
            effect = UNKNOWN
        matched.append({"id": obj["id"], "effect": effect})
        used.append(obj)
        if exc is not None:
            exc_reviewed = is_reviewed(exc)
            # draft 예외는 확정되지 않았으니 effect를 unknown으로 두고 조건 문장도 내보내지 않는다.
            matched.append({"id": exc["id"], "effect": EXCEPTION if exc_reviewed else UNKNOWN})
            used.append(exc)
            if exc_reviewed and exc.get("condition"):
                conditions.append(exc["condition"])

    for req in layer.get_objects("Requirement"):
        check = REQUIREMENT_CHECKS.get(req.get("kind"))
        effect, exc = check(layer, req, payload) if check else (UNKNOWN, None)
        record(req, effect, exc)

    for exclusion in layer.get_objects("Exclusion"):
        if not triggers_match(exclusion.get("triggers"), payload):
            continue
        exceptions = _exceptions(layer, exclusion["id"], payload, {"allow", "allow_if"})
        record(exclusion, EXCEPTION if exceptions else FAIL, exceptions[0] if exceptions else None)

    flagged = [m for m in matched if m["effect"] != PASS]
    return {
        "verdict": decide([m["effect"] for m in matched]),
        "matched": flagged,
        "conditions": conditions,
        "object_ids": [m["id"] for m in flagged],
        "citation_ids": citation_ids_of(*[o for o in used if any(m["id"] == o["id"] for m in flagged)]),
    }

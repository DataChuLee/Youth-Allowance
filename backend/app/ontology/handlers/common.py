"""판정 핸들러가 함께 쓰는 순수 함수.

핸들러는 객체 ID를 코드에 쓰지 않는다. 객체는 속성(kind·event 등)과 링크로 찾고,
판정 기준값은 데이터에서 읽는다(SPEC ④, 계획의 하드코딩 경계).
"""

from __future__ import annotations

from typing import Any, Iterable

# 결제수단을 모를 때 가장 유리한 결과를 고르는 순서(rules 기준선과 같다). unclear가 prohibited보다 앞이다.
VERDICT_PREFERENCE = ("allowed", "conditional", "unclear", "prohibited")
REVIEWED = "reviewed"


def best_verdict(verdicts: Iterable[str]) -> str:
    present = set(verdicts)
    return next((v for v in VERDICT_PREFERENCE if v in present), "unclear")


def is_reviewed(obj: dict | None) -> bool:
    return bool(obj) and obj.get("review_status") == REVIEWED


def _match_one(trigger: str, payload: dict[str, Any]) -> bool:
    """"필드=값" 하나를 입력과 비교한다. list 입력은 포함 여부, bool은 true/false 문자열로 본다."""
    field, _, expected = trigger.partition("=")
    if field not in payload or payload[field] is None:
        return False
    actual = payload[field]
    if isinstance(actual, list):
        return expected in actual
    if isinstance(actual, bool):
        return expected.lower() == str(actual).lower()
    return str(actual) == expected


def triggers_match(triggers: list[str] | None, payload: dict[str, Any]) -> bool:
    """triggers 중 하나라도 입력과 맞으면 True."""
    return any(_match_one(t, payload) for t in triggers or [])


def citation_ids_of(*objects: dict | None, extra: Iterable[str] = ()) -> list[str]:
    """객체들의 근거와 추가 근거 ID를 순서를 지켜 중복 없이 모은다."""
    seen: dict[str, None] = {}
    for obj in objects:
        for citation in (obj or {}).get("citations") or []:
            seen.setdefault(citation["id"], None)
    for cid in extra:
        seen.setdefault(cid, None)
    return list(seen)

"""calc_employment_bonus: 취업성공금 계산(책자 8·9·20·23·30·31·33쪽).

계산(SPEC ②의 취업성공금 계산):
0. 신고일이 1회차 특례 기준일(first_round_cutoff, 4/21) 이하면 미참여 처리라 금액은 unclear다.
1. 지급일 D: 신고일이 기준일(cutoff_day, 10일) 이하면 그 달 회차 지급일, 넘으면 다음 달 회차 지급일.
2. 남은 회차 = 전체 회차 − (D보다 앞선 회차 수)
3. 남은 회차가 full_if_remaining(1) 이하면 1회분 전액, 아니면 남은 회차 × 1회분 × ratio(50%).
   해당 달에 회차가 없으면 0원이다.
지급일은 회차표(PaymentRound)를 따른다. 9·33쪽 예시의 8월 29일은 근거로 함께 준다.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from app.ontology.handlers.common import citation_ids_of, is_reviewed


def _next_month(day: dt.date) -> tuple[int, int]:
    return (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)


def compute_bonus(report: dt.date, pay_dates: list[dt.date], *, amount: int, ratio: float, cutoff_day: int,
                  full_if_remaining: int, first_round_cutoff: dt.date | None) -> dict:
    """순수 계산. pay_dates는 회차 지급일 목록."""
    if first_round_cutoff is not None and report <= first_round_cutoff:
        return {"status": "unclear", "amount": None, "pay_date": None, "remaining_rounds": None}
    year, month = (report.year, report.month) if report.day <= cutoff_day else _next_month(report)
    pay_date = next((d for d in sorted(pay_dates) if (d.year, d.month) == (year, month)), None)
    if pay_date is None:
        return {"status": "none", "amount": 0, "pay_date": None, "remaining_rounds": 0}
    remaining = len(pay_dates) - sum(1 for d in pay_dates if d < pay_date)
    value = amount if remaining <= full_if_remaining else round(remaining * amount * ratio)
    return {"status": "ok", "amount": value, "pay_date": pay_date.isoformat(), "remaining_rounds": remaining}


def calc_employment_bonus(layer, payload: dict[str, Any]) -> dict:
    report = dt.date.fromisoformat(payload["report_date"])
    reasons = layer.get_objects("LossReason", filters={"event": "employment"})
    # 검토 중인 제도(status=planned)는 판정에 쓰지 않는다(SPEC ②).
    benefits = [link["object"] for r in reasons for link in layer.links_of(r["id"], "triggers_benefit")
                if link["object"].get("status") != "planned"]
    rounds = [link["object"] for p in layer.get_objects("Program") for link in layer.links_of(p["id"], "has_round")]
    if not benefits or not rounds:
        return {"status": "unclear", "amount": None, "pay_date": None, "remaining_rounds": None,
                "benefit_id": None, "citation_ids": []}
    benefit = benefits[0]
    # 계산 기준값은 데이터에만 있다. 하나라도 비어 있으면 코드의 대체값 없이 unclear로 둔다.
    if any(benefit.get(key) is None for key in ("amount", "ratio", "cutoff_day", "full_if_remaining")):
        return {"status": "unclear", "amount": None, "pay_date": None, "remaining_rounds": None,
                "benefit_id": benefit["id"], "citation_ids": citation_ids_of(benefit)}
    cutoff = benefit.get("first_round_cutoff")
    result = compute_bonus(
        report,
        [dt.date.fromisoformat(r["pay_date"]) for r in rounds],
        amount=benefit["amount"],
        ratio=benefit["ratio"],
        cutoff_day=benefit["cutoff_day"],
        full_if_remaining=benefit["full_if_remaining"],
        first_round_cutoff=dt.date.fromisoformat(cutoff) if cutoff else None,
    )
    if not is_reviewed(benefit) or not all(is_reviewed(r) for r in rounds):
        result.update(status="unclear", amount=None)
    used_round = next((r for r in rounds if r["pay_date"] == result["pay_date"]), None)
    return {**result, "benefit_id": benefit["id"], "citation_ids": citation_ids_of(benefit, used_round)}

"""find_round: 날짜로 회차·자기성장기록서 작성 기간·다음 지급일 조회(책자 8·20·23쪽)."""

from __future__ import annotations

from typing import Any

from app.ontology.handlers.common import citation_ids_of, is_reviewed


def find_round(layer, payload: dict[str, Any]) -> dict:
    day = payload["date"]  # ISO 문자열끼리 비교해도 날짜 순서와 같다
    rounds = sorted(
        (link["object"] for p in layer.get_objects("Program") for link in layer.links_of(p["id"], "has_round")),
        key=lambda r: r["round_no"],
    )
    current = next((r for r in rounds if r["report_start"] <= day <= r["report_end"]), None)
    upcoming = next((r for r in rounds if r["pay_date"] >= day), None)
    # 판정에 쓴 회차가 draft면 status=unclear로 알린다(값은 참고용으로 준다).
    used = [r for r in (current, upcoming) if r is not None]
    return {
        "status": "ok" if all(is_reviewed(r) for r in used) else "unclear",
        "round_id": current["id"] if current else None,
        "round_no": current["round_no"] if current else None,
        "report_start": current["report_start"] if current else None,
        "report_end": current["report_end"] if current else None,
        "next_pay_date": upcoming["pay_date"] if upcoming else None,
        "citation_ids": citation_ids_of(current, upcoming),
    }

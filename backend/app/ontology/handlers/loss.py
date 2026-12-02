"""check_loss: 자격 상실 판정(책자 9·33쪽)."""

from __future__ import annotations

from typing import Any

from app.ontology.handlers.common import citation_ids_of, is_reviewed, triggers_match


def check_loss(layer, payload: dict[str, Any]) -> dict:
    reasons = layer.get_objects("LossReason", filters={"event": payload["event"]})
    if not reasons:
        return {"status": "unclear", "loss_reason_id": None, "report_type": None, "procedure_ids": [],
                "bonus_eligible": False, "citation_ids": []}
    reason = reasons[0]

    # 예외(예: 방송통신대 진학)에 해당하면 자격이 유지된다.
    exceptions = [
        link["object"] for link in layer.links_of(reason["id"], "exception_of", reverse=True)
        if link["object"].get("effect") == "maintain" and triggers_match(link["object"].get("triggers"), payload)
    ]
    procedures = [
        proc["object"]["id"]
        for obligation in layer.links_of(reason["id"], "requires")
        for proc in layer.links_of(obligation["object"]["id"], "has_procedure")
    ]
    # 검토 중인 제도(status=planned)는 성공금 대상 판정에 쓰지 않는다.
    benefits = [b for b in layer.links_of(reason["id"], "triggers_benefit") if b["object"].get("status") != "planned"]

    if exceptions:
        status = "maintained" if is_reviewed(exceptions[0]) else "unclear"
    else:
        status = "lost" if is_reviewed(reason) else "unclear"
    return {
        "status": status,
        "loss_reason_id": reason["id"],
        "report_type": reason.get("report_type"),
        "procedure_ids": [] if status == "maintained" else procedures,
        "bonus_eligible": status == "lost" and bool(benefits),
        "citation_ids": citation_ids_of(reason, *exceptions),
    }

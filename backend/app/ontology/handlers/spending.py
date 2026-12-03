"""evaluate_spending: 지출 판정(책자 8·12·13·14·16·17·18·31쪽).

판정 순서(SPEC ④):
1. 결제수단의 blanket_verdict(항목과 무관, 예: 간편결제)
2. 사용 불가 업종(대상이 업종이거나 belongs_to_industry) × 카드 → prohibited
3. 대상이 계좌 행위면 그 verdict. 단, 결제수단을 주었고 계좌 행위 × 그 결제수단의 payment_rule이 있으면 그 규칙
4. 카드면 지출 항목의 card_verdict
5. 카드 외 경로는 명시된 payment_rule(unclear도 명시값)
6. payment_rule이 없으면 결제수단의 default_verdict
7. 그것도 없으면 unclear
결제수단을 모르면 카드·계좌이체·보전을 모두 판정해 가장 유리한 결과를 고른다(rules 기준선).
"""

from __future__ import annotations

from typing import Any

from app.ontology.errors import OntologyInvalidError, OntologyNotFoundError
from app.ontology.handlers.common import best_verdict, citation_ids_of, is_reviewed

TARGET_TYPES = {"SpendingCategory", "RestrictedIndustry", "AccountAction"}
CANDIDATE_KINDS = ("card", "transfer", "reimbursement")
CARD = "card"


def _blocked_by_card(layer, method: dict, target: dict) -> bool:
    blocked = {link["object"]["id"] for link in layer.links_of(method["id"], "blocked_at")}
    if target["type"] == "RestrictedIndustry":
        return target["id"] in blocked
    industries = {link["object"]["id"] for link in layer.links_of(target["id"], "belongs_to_industry")}
    return bool(industries & blocked)


def _evidence(layer, target: dict, method: dict) -> list[dict]:
    return [
        {"id": link["object"]["id"], "required": link["props"].get("required", "always"),
         "review_status": link["object"].get("review_status")}
        for link in layer.links_of(target["id"], "requires_evidence")
        if link["props"].get("via") == method["id"]
    ]


def _rule_for(layer, target: dict, method: dict) -> dict | None:
    """대상 × 결제수단의 payment_rule 링크(데이터). 없으면 None."""
    rules = [link for link in layer.links_of(target["id"], "payment_rule") if link["object"]["id"] == method["id"]]
    return rules[0] if rules else None


def evaluate(layer, target: dict, method: dict) -> dict:
    """대상 × 결제수단 하나의 판정."""
    result = {"verdict": "unclear", "payment_id": method["id"], "condition": None, "evidence": [],
              "citation_ids": citation_ids_of(target, method)}

    def done(verdict: str, *, condition: str | None = None, extra: list[str] = (), basis: dict | None = None) -> dict:
        # 판정 근거 객체가 draft면 확정하지 않는다(SPEC 질문 2).
        if basis is not None and not is_reviewed(basis):
            verdict = "unclear"
        result.update(verdict=verdict, condition=condition, citation_ids=citation_ids_of(target, method, extra=extra))
        return result

    if method.get("blanket_verdict"):
        return done(method["blanket_verdict"], basis=method)
    if method.get("kind") == CARD and _blocked_by_card(layer, method, target):
        return done("prohibited", basis=method)
    if method.get("kind") == CARD:
        if target["type"] == "SpendingCategory":
            return done(target["card_verdict"], condition=target.get("condition"), basis=target)
        return done("unclear")  # 막히지 않은 업종 자체는 판정 근거가 없다

    rule = _rule_for(layer, target, method)
    if rule is not None:
        result["evidence"] = _evidence(layer, target, method)
        return done(rule["props"]["verdict"], condition=rule["props"].get("condition"),
                    extra=rule["citation_ids"], basis=target)
    if method.get("default_verdict"):
        return done(method["default_verdict"], basis=method)
    return done("unclear")


def evaluate_spending(layer, payload: dict[str, Any]) -> dict:
    target = layer.get_object(payload["target_id"])
    if target is None:
        raise OntologyNotFoundError("없는 지출 대상입니다.")
    if target["type"] not in TARGET_TYPES:
        raise OntologyInvalidError("지출 대상은 지출 항목·사용 불가 업종·계좌 행위여야 합니다.")

    method = None
    if payload.get("payment_id"):
        method = layer.get_object(payload["payment_id"])
        if method is None:
            raise OntologyNotFoundError("없는 결제수단입니다.")
        if method["type"] != "PaymentMethod":
            raise OntologyInvalidError("payment_id는 결제수단이어야 합니다.")

    if target["type"] == "AccountAction":
        # 계좌 행위는 결제수단과 무관한 판정이다. 다만 결제수단을 주면 1단계(일괄 금지)를 먼저 적용한다.
        if method is not None and method.get("blanket_verdict"):
            return {"target_id": target["id"], **evaluate(layer, target, method)}
        # 계좌 행위 × 결제수단 규칙이 데이터에 있으면 그것을 따른다(예: 잔액 초과 이체 + 보전 = 불가, 18쪽).
        rule = _rule_for(layer, target, method) if method is not None else None
        if rule is not None:
            verdict = rule["props"]["verdict"] if is_reviewed(target) else "unclear"
            return {"verdict": verdict, "target_id": target["id"], "payment_id": method["id"],
                    "condition": rule["props"].get("condition"), "evidence": [],
                    "citation_ids": citation_ids_of(target, method, extra=rule["citation_ids"])}
        verdict = target["verdict"] if is_reviewed(target) else "unclear"
        return {"verdict": verdict, "target_id": target["id"], "payment_id": None,
                "condition": target.get("condition"), "evidence": [], "citation_ids": citation_ids_of(target)}

    if method is not None:
        candidates = [evaluate(layer, target, method)]
    else:
        methods = [m for kind in CANDIDATE_KINDS for m in layer.get_objects("PaymentMethod", filters={"kind": kind})]
        candidates = [evaluate(layer, target, m) for m in methods]

    best = best_verdict(c["verdict"] for c in candidates)
    chosen = next(c for c in candidates if c["verdict"] == best) if candidates else {
        "verdict": "unclear", "payment_id": None, "condition": None, "evidence": [], "citation_ids": citation_ids_of(target)}
    return {"target_id": target["id"], **chosen}

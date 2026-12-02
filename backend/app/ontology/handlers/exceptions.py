"""explain_exceptions: 대상에 걸린 예외 사슬 설명(예: 재학생 제외 → 방송통신대 예외)."""

from __future__ import annotations

from typing import Any

from app.ontology.errors import OntologyNotFoundError
from app.ontology.handlers.common import citation_ids_of

MAX_DEPTH = 3


def explain_exceptions(layer, payload: dict[str, Any]) -> dict:
    target = layer.get_object(payload["object_id"])
    if target is None:
        raise OntologyNotFoundError("없는 객체입니다.")

    chain: list[dict] = []
    used: list[dict] = [target]
    seen: set[str] = set()

    def walk(object_id: str, depth: int) -> None:
        if depth > MAX_DEPTH:
            return
        for link in layer.links_of(object_id, "exception_of", reverse=True):
            exc = link["object"]
            if exc["id"] in seen:
                continue
            seen.add(exc["id"])
            targets = [t["object"]["id"] for t in layer.links_of(exc["id"], "exception_of")]
            chain.append({"id": exc["id"], "effect": exc.get("effect"), "condition": exc.get("condition"), "targets": targets})
            used.append(exc)
            walk(exc["id"], depth + 1)

    walk(target["id"], 1)
    targets_of_target = []
    if target["type"] == "Exception":
        targets_of_target = [t["object"]["id"] for t in layer.links_of(target["id"], "exception_of")]
    return {"object_id": target["id"], "targets": targets_of_target, "chain": chain, "citation_ids": citation_ids_of(*used)}

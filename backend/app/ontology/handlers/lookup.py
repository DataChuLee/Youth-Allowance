"""lookup_objects: 정보 질문 조회(기간·방법·연락처 등).

무엇을 보여줄지는 메타데이터가 정한다: label_ko가 있는 공개 속성만 돌려준다.
조회할 수 있는 객체 타입도 액션 input_schema의 target_types(메타데이터)에 있다.
"""

from __future__ import annotations

from typing import Any

from app.ontology.errors import OntologyInvalidError, OntologyNotFoundError
from app.ontology.handlers.common import citation_ids_of

HANDLER_KEY = "lookup"


def lookup_target_types(layer) -> set[str]:
    """조회 답을 줄 수 있는 객체 타입(액션 input_schema의 target_types)."""
    action = next((a for a in layer.metadata().action_types.values() if a["handler_key"] == HANDLER_KEY), None)
    spec = (action or {}).get("input_schema", {}).get("object_ids", {})
    return set(spec.get("target_types") or [])


def _labels(layer) -> dict[str, list[tuple[str, str]]]:
    """객체 타입 → [(속성 이름, 표시 이름)] (label_ko가 있는 공개 속성만, 정의 순서)."""
    return {
        t["name"]: [(p["name"], p["label_ko"]) for p in t["properties"] if p.get("label_ko") and p.get("public", True)]
        for t in layer.list_types()["object_types"]
    }


def lookup_objects(layer, payload: dict[str, Any]) -> dict:
    targets = lookup_target_types(layer)
    labels = _labels(layer)
    objects, used = [], []
    for object_id in dict.fromkeys(payload["object_ids"]):
        obj = layer.get_object(object_id)
        if obj is None:
            raise OntologyNotFoundError("없는 객체입니다.")
        if obj["type"] not in targets:
            raise OntologyInvalidError("조회 답을 줄 수 없는 객체 타입입니다. 판정 질문은 판정 액션을 쓰세요.")
        fields = [{"label": label, "value": obj[name]} for name, label in labels.get(obj["type"], []) if obj.get(name) not in (None, [], "")]
        objects.append({
            "id": obj["id"],
            "type": obj["type"],
            "name": (obj.get("names") or [obj["id"]])[0],
            "fields": fields,
            # 검토 중인 제도(status=planned)는 확정 사실처럼 말하지 않도록 표시한다.
            "planned": obj.get("status") == "planned",
            "review_status": obj.get("review_status"),
        })
        used.append(obj)
    return {"status": "ok" if objects else "none", "objects": objects, "citation_ids": citation_ids_of(*used)}

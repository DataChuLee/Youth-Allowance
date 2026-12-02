"""인스턴스 데이터를 메타데이터로 검증하는 순수 함수.

적재 전에 실행한다. 허용값·필수값·범위·타입·ID 규칙·링크 대상을 확인하고,
하나라도 errors가 있으면 적재하지 않는다(loader가 기존 DB를 그대로 둔다).
warnings(근거 Citation 누락)는 적재를 막지 않고 리포트로만 남긴다.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from app.ontology.schema import ObjectTypeDef, PropertyDef, Schema

CITATION_TYPE = "Citation"
# 객체 dict에서 속성이 아닌 키
RESERVED_OBJECT_KEYS = frozenset({"id", "type", "citations"})
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Violation:
    code: str
    ref: str
    message: str


def link_id(link_type: str, from_id: str, to_id: str) -> str:
    """(링크 타입, from, to)로 만든 결정적 ID. 다시 적재해도 같은 링크는 같은 ID다."""
    digest = hashlib.sha1(f"{link_type}|{from_id}|{to_id}".encode("utf-8")).hexdigest()
    return f"LNK-{digest[:12]}"


def is_iso_date(value: Any) -> bool:
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return True
    if isinstance(value, str) and ISO_DATE.match(value):
        try:
            dt.date.fromisoformat(value)
        except ValueError:
            return False
        return True
    return False


def _type_ok(prop: PropertyDef, value: Any) -> bool:
    datatype = prop.datatype
    if datatype in ("string", "text", "enum"):
        return isinstance(value, str)
    if datatype == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if datatype == "float":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if datatype == "bool":
        return isinstance(value, bool)
    if datatype == "date":
        return is_iso_date(value)
    if datatype == "list":
        return isinstance(value, list)
    return True  # json: 무엇이든 JSON으로 저장 가능한 값


def check_value(prop: PropertyDef, value: Any, ref: str) -> list[Violation]:
    """속성 하나의 값을 정의(datatype·허용값·범위)로 검사한다."""
    if not _type_ok(prop, value):
        return [Violation("bad_type", ref, f"{prop.name}: {prop.datatype} 값이 아니다 ({value!r})")]
    if prop.allowed is not None:
        values = value if prop.datatype == "list" else [value]
        bad = [v for v in values if v not in prop.allowed]
        if bad:
            return [Violation("not_allowed", ref, f"{prop.name}: 허용값 밖 {bad}")]
    if prop.datatype in ("int", "float"):
        if (prop.min is not None and value < prop.min) or (prop.max is not None and value > prop.max):
            return [Violation("out_of_range", ref, f"{prop.name}: {value}가 범위 [{prop.min}, {prop.max}] 밖")]
    return []


def _check_properties(defs: dict[str, PropertyDef], values: dict[str, Any], ref: str, exempt: frozenset[str]) -> list[Violation]:
    errors: list[Violation] = []
    for key, value in values.items():
        prop = defs.get(key)
        if prop is None:
            errors.append(Violation("unknown_property", ref, f"정의되지 않은 속성 {key!r}"))
        elif value is not None:
            errors.extend(check_value(prop, value, ref))
    for name, prop in defs.items():
        if prop.required and name not in exempt and values.get(name) is None:
            errors.append(Violation("missing_required", ref, f"필수 속성 {name!r}가 없다"))
    return errors


def object_property_defs(schema: Schema, object_type: ObjectTypeDef) -> dict[str, PropertyDef]:
    """객체 타입이 가질 수 있는 속성(공통 + 타입별). 타입별 정의가 공통을 덮어쓴다."""
    defs = {p.name: p for p in schema.common_properties}
    defs.update({p.name: p for p in object_type.properties})
    return defs


def _common_exempt(schema: Schema, type_name: str) -> frozenset[str]:
    # Citation은 근거 자체라 이름(names) 같은 공통 필수 속성을 요구하지 않는다.
    if type_name == CITATION_TYPE:
        return frozenset(p.name for p in schema.common_properties)
    return frozenset()


def _validate_object(schema: Schema, obj: dict[str, Any], id_pattern: re.Pattern[str]) -> list[Violation]:
    object_id = str(obj.get("id", ""))
    type_name = obj.get("type")
    object_type = schema.object_type(type_name) if isinstance(type_name, str) else None
    if object_type is None:
        return [Violation("unknown_type", object_id, f"정의되지 않은 객체 타입 {type_name!r}")]

    errors: list[Violation] = []
    if not id_pattern.match(object_id):
        errors.append(Violation("bad_id", object_id, f"ID 규칙에 맞지 않는다: {object_id!r}"))
    elif object_id.split("-", 1)[0] != object_type.prefix:
        errors.append(Violation("prefix_mismatch", object_id, f"{type_name}의 접두사는 {object_type.prefix}다"))

    values = {k: v for k, v in obj.items() if k not in RESERVED_OBJECT_KEYS}
    errors.extend(_check_properties(object_property_defs(schema, object_type), values, object_id, _common_exempt(schema, type_name)))
    return errors


def _citation_violations(ref: str, citations: Any, citation_ids: set[str]) -> list[Violation]:
    if citations is None:
        return []
    if not isinstance(citations, list):
        return [Violation("bad_type", ref, "citations는 목록이어야 한다")]
    return [Violation("unknown_citation", ref, f"없는 Citation {c!r}") for c in citations if c not in citation_ids]


def validate_instances(schema: Schema, objects: list[dict], links: list[dict]) -> tuple[list[Violation], list[Violation]]:
    """(errors, warnings)를 돌려준다. 입력은 바꾸지 않는다."""
    id_pattern = re.compile(schema.id_pattern)
    errors: list[Violation] = []
    warnings: list[Violation] = []

    id_counts = Counter(str(o.get("id", "")) for o in objects)
    for object_id, count in id_counts.items():
        if count > 1:
            errors.append(Violation("duplicate_id", object_id, f"ID가 {count}번 나온다"))

    types_by_id = {str(o.get("id", "")): o.get("type") for o in objects}
    citation_ids = {oid for oid, t in types_by_id.items() if t == CITATION_TYPE}

    for obj in objects:
        object_id = str(obj.get("id", ""))
        errors.extend(_validate_object(schema, obj, id_pattern))
        errors.extend(_citation_violations(object_id, obj.get("citations"), citation_ids))
        if obj.get("type") != CITATION_TYPE and not obj.get("citations"):
            warnings.append(Violation("missing_citation", object_id, "근거 Citation이 없다"))

    seen_links: set[tuple[str, str, str]] = set()
    for index, link in enumerate(links):
        errors.extend(_validate_link(schema, link, index, types_by_id, citation_ids))
        # 명시 링크끼리만 본다. 객체 citations가 만드는 cited_by는 loader가 명시 링크와 합친다.
        key = (str(link.get("type")), str(link.get("from")), str(link.get("to")))
        if key in seen_links:
            # 같은 (타입, from, to)는 같은 링크 ID라 하나가 조용히 사라진다.
            errors.append(Violation("duplicate_link", f"{key[0]}:{key[1]}->{key[2]}", "같은 링크가 두 번 나온다"))
        seen_links.add(key)
    return errors, warnings


def _validate_link(schema: Schema, link: dict, index: int, types_by_id: dict[str, Any], citation_ids: set[str]) -> list[Violation]:
    name = link.get("type")
    from_id, to_id = str(link.get("from", "")), str(link.get("to", ""))
    ref = f"{name}:{from_id}->{to_id}" if name else f"link[{index}]"
    link_type = schema.link_type(name) if isinstance(name, str) else None
    if link_type is None:
        return [Violation("unknown_link_type", ref, f"정의되지 않은 링크 타입 {name!r}")]

    errors: list[Violation] = []
    for side, target in (("from", from_id), ("to", to_id)):
        if target not in types_by_id:
            errors.append(Violation("dangling_link", ref, f"{side} 대상 {target!r}가 없다"))
    from_type, to_type = types_by_id.get(from_id), types_by_id.get(to_id)
    if from_type is not None and not link_type.allows_from(from_type):
        errors.append(Violation("link_type_mismatch", ref, f"{name}의 from에 {from_type}는 올 수 없다"))
    if to_type is not None and not link_type.allows_to(to_type):
        errors.append(Violation("link_type_mismatch", ref, f"{name}의 to에 {to_type}는 올 수 없다"))

    props = link.get("props") or {}
    errors.extend(_check_properties({p.name: p for p in link_type.properties}, props, ref, frozenset()))
    errors.extend(_citation_violations(ref, link.get("citations"), citation_ids))
    return errors

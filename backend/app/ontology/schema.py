"""온톨로지 메타데이터(schema.yaml) 읽기.

메타데이터는 무엇이 있는가(객체 타입·속성), 어떻게 연결되는가(링크 타입),
무엇을 실행할 수 있는가(액션 타입)를 선언한다. 서버 코드는 이 정의만 보고
테이블을 만들고 검증·조회한다. 그래서 타입이 늘어도 코드는 바뀌지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DATATYPES = frozenset({"string", "text", "int", "float", "bool", "date", "enum", "list", "json"})
WILDCARD = "*"
# 테이블·속성 이름은 SQL 식별자가 되므로 소문자·숫자·밑줄만 허용한다.
IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")
# 인스턴스 dict의 예약 키. 속성 이름으로 쓰면 PK 충돌이나 검증 누락이 생긴다.
RESERVED_PROPERTY_NAMES = frozenset({"id", "type", "citations"})
# 메타 테이블·링크·감사 테이블과 겹치는 인스턴스 테이블 이름은 막는다.
RESERVED_TABLES = frozenset({"link_instance", "audit_log"})


class SchemaError(ValueError):
    """schema.yaml이 메타데이터 규칙(접두사·테이블 유일, 알려진 datatype)을 어겼다."""


@dataclass(frozen=True)
class PropertyDef:
    name: str
    datatype: str
    required: bool = False
    allowed: tuple[str, ...] | None = None
    min: float | None = None
    max: float | None = None
    # false면 API 응답에 넣지 않는다(예: Citation.quote 원문 인용). 핸들러는 레이어로 읽을 수 있다.
    public: bool = True
    # 조회 답에 보여줄 표시 이름. 없으면 조회 답에 나오지 않는다(무엇을 보여줄지는 메타데이터가 정한다).
    label_ko: str | None = None


@dataclass(frozen=True)
class ObjectTypeDef:
    name: str
    prefix: str
    table: str
    label_ko: str
    properties: tuple[PropertyDef, ...]


@dataclass(frozen=True)
class LinkTypeDef:
    name: str
    from_types: tuple[str, ...]
    to_types: tuple[str, ...]
    properties: tuple[PropertyDef, ...]

    def allows_from(self, type_name: str) -> bool:
        return WILDCARD in self.from_types or type_name in self.from_types

    def allows_to(self, type_name: str) -> bool:
        return WILDCARD in self.to_types or type_name in self.to_types


@dataclass(frozen=True)
class ActionTypeDef:
    name: str
    handler_key: str
    input_schema: dict
    description: str


@dataclass(frozen=True)
class Schema:
    version: str
    booklet_year: int
    id_pattern: str
    common_properties: tuple[PropertyDef, ...]
    object_types: tuple[ObjectTypeDef, ...]
    link_types: tuple[LinkTypeDef, ...]
    action_types: tuple[ActionTypeDef, ...]

    def object_type(self, name: str) -> ObjectTypeDef | None:
        return next((t for t in self.object_types if t.name == name), None)

    def link_type(self, name: str) -> LinkTypeDef | None:
        return next((t for t in self.link_types if t.name == name), None)

    def action_type(self, name: str) -> ActionTypeDef | None:
        return next((t for t in self.action_types if t.name == name), None)


def _property(raw: dict[str, Any], owner: str) -> PropertyDef:
    name = raw.get("name")
    if not isinstance(name, str) or not IDENTIFIER.match(name):
        raise SchemaError(f"{owner}: 속성 이름 {name!r}은 소문자·숫자·밑줄만 쓸 수 있다")
    if name in RESERVED_PROPERTY_NAMES:
        raise SchemaError(f"{owner}: 속성 이름 {name!r}은 예약어다")
    datatype = raw.get("datatype")
    if datatype not in DATATYPES:
        raise SchemaError(f"{owner}.{raw.get('name')}: 알 수 없는 datatype {datatype!r}")
    allowed = raw.get("allowed")
    return PropertyDef(
        name=raw["name"],
        datatype=datatype,
        required=bool(raw.get("required", False)),
        allowed=tuple(allowed) if allowed is not None else None,
        min=raw.get("min"),
        max=raw.get("max"),
        public=bool(raw.get("public", True)),
        label_ko=raw.get("label_ko"),
    )


def _properties(raws: list[dict] | None, owner: str) -> tuple[PropertyDef, ...]:
    return tuple(_property(raw, owner) for raw in raws or [])


def parse_schema(doc: dict[str, Any]) -> Schema:
    """YAML 문서(dict)를 Schema로 바꾼다. 알 수 없는 최상위 키(YAML 앵커용 등)는 무시한다."""
    object_types = tuple(
        ObjectTypeDef(
            name=raw["name"],
            prefix=raw["prefix"],
            table=raw["table"],
            label_ko=raw.get("label_ko", raw["name"]),
            properties=_properties(raw.get("properties"), raw["name"]),
        )
        for raw in doc.get("object_types", [])
    )
    for object_type in object_types:
        table = object_type.table
        if not IDENTIFIER.match(table) or table in RESERVED_TABLES or table.startswith("meta_"):
            raise SchemaError(f"{object_type.name}: 테이블 이름 {table!r}을 쓸 수 없다")
    for attr in ("name", "prefix", "table"):
        values = [getattr(t, attr) for t in object_types]
        duplicates = sorted({v for v in values if values.count(v) > 1})
        if duplicates:
            raise SchemaError(f"객체 타입 {attr}가 겹친다: {duplicates}")

    link_types = tuple(
        LinkTypeDef(
            name=raw["name"],
            from_types=tuple(raw["from"]),
            to_types=tuple(raw["to"]),
            properties=_properties(raw.get("properties"), raw["name"]),
        )
        for raw in doc.get("link_types", [])
    )
    type_names = {t.name for t in object_types} | {WILDCARD}
    for link_type in link_types:
        unknown = sorted(set(link_type.from_types + link_type.to_types) - type_names)
        if unknown:
            raise SchemaError(f"링크 {link_type.name}: 없는 객체 타입 {unknown}")
    link_names = [t.name for t in link_types]
    if len(set(link_names)) != len(link_names):
        raise SchemaError("링크 타입 이름이 겹친다")

    action_types = tuple(
        ActionTypeDef(
            name=raw["name"],
            handler_key=raw["handler_key"],
            input_schema=dict(raw.get("input_schema") or {}),
            description=raw.get("description", ""),
        )
        for raw in doc.get("action_types", [])
    )
    return Schema(
        version=str(doc["version"]),
        booklet_year=int(doc["booklet_year"]),
        id_pattern=doc["id_pattern"],
        common_properties=_properties(doc.get("common_properties"), "common"),
        object_types=object_types,
        link_types=link_types,
        action_types=action_types,
    )


def load_schema(path: Path) -> Schema:
    with Path(path).open(encoding="utf-8") as file:
        return parse_schema(yaml.safe_load(file))

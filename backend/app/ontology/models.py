"""온톨로지 DB 테이블 (SQLAlchemy Core).

- 메타데이터 테이블: 고정 구조. schema.yaml의 정의를 그대로 담는다.
- 인스턴스 테이블: 객체 타입마다 하나. 테이블 이름과 컬럼은 메타데이터(ObjectTypeDef)에서
  만든다. 사용자 입력으로 테이블·컬럼 이름을 만들지 않는다.
- 링크는 공용 link_instance 테이블에 둔다.
"""

from __future__ import annotations

from sqlalchemy import Boolean, Column, Float, Integer, MetaData, String, Table, Text

from app.ontology.schema import ObjectTypeDef, PropertyDef, Schema
from app.ontology.validate import object_property_defs

COLUMN_TYPES = {
    "string": String,
    "text": Text,
    "enum": String,
    "int": Integer,
    "float": Float,
    "bool": Boolean,
    "date": String,  # ISO YYYY-MM-DD 문자열
    "list": Text,    # JSON 텍스트
    "json": Text,    # JSON 텍스트
}


def meta_tables(metadata: MetaData) -> dict[str, Table]:
    return {
        "meta_object_type": Table(
            "meta_object_type", metadata,
            Column("name", String, primary_key=True),
            Column("prefix", String, nullable=False, unique=True),
            Column("table_name", String, nullable=False, unique=True),
            Column("label_ko", String, nullable=False),
        ),
        "meta_property": Table(
            "meta_property", metadata,
            Column("object_type", String, primary_key=True),
            Column("name", String, primary_key=True),
            Column("datatype", String, nullable=False),
            Column("required", Boolean, nullable=False),
            Column("allowed_json", Text),
            Column("min_value", Float),
            Column("max_value", Float),
            Column("public", Boolean, nullable=False, default=True),
            Column("label_ko", String),
        ),
        "meta_link_type": Table(
            "meta_link_type", metadata,
            Column("name", String, primary_key=True),
            Column("from_types_json", Text, nullable=False),
            Column("to_types_json", Text, nullable=False),
            Column("properties_json", Text, nullable=False),
        ),
        "meta_action_type": Table(
            "meta_action_type", metadata,
            Column("name", String, primary_key=True),
            Column("handler_key", String, nullable=False),
            Column("input_schema_json", Text, nullable=False),
            Column("description", Text, nullable=False),
        ),
        "meta_info": Table(
            "meta_info", metadata,
            Column("schema_version", String, nullable=False),
            Column("booklet_year", Integer, nullable=False),
            Column("built_at", String, nullable=False),
            Column("source_hash", String, nullable=False),
        ),
        "link_instance": Table(
            "link_instance", metadata,
            Column("id", String, primary_key=True),
            Column("link_type", String, nullable=False, index=True),
            Column("from_id", String, nullable=False, index=True),
            Column("to_id", String, nullable=False, index=True),
            Column("props_json", Text, nullable=False),
            Column("citation_ids_json", Text, nullable=False),
        ),
    }


def _column(prop: PropertyDef) -> Column:
    return Column(prop.name, COLUMN_TYPES[prop.datatype]())


def object_table(metadata: MetaData, schema: Schema, object_type: ObjectTypeDef) -> Table:
    columns = [_column(p) for p in object_property_defs(schema, object_type).values()]
    return Table(object_type.table, metadata, Column("id", String, primary_key=True), *columns)


def object_tables(metadata: MetaData, schema: Schema) -> dict[str, Table]:
    """객체 타입 이름 → 인스턴스 테이블."""
    return {t.name: object_table(metadata, schema, t) for t in schema.object_types}

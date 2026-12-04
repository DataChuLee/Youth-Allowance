"""YAML(schema.yaml + instances/*.yaml) → SQLite 온톨로지 DB 빌드.

온톨로지 DB는 YAML에서 다시 만드는 파생물이다. 빌드는 같은 폴더의 임시 파일에서 하고,
검증을 모두 통과했을 때만 os.replace로 기존 DB와 원자적으로 바꾼다. 위반이 하나라도 있으면
임시 파일을 지우고 기존 DB는 그대로 둔다. 결과는 성공·실패 모두 감사 DB에 1건 남긴다.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import MetaData, create_engine, insert

from app.ontology.audit import record_audit
from app.ontology.models import meta_tables, object_tables
from app.ontology.schema import PropertyDef, Schema, load_schema
from app.ontology.validate import (
    CITATION_TYPE,
    RESERVED_OBJECT_KEYS,
    Violation,
    link_id,
    object_property_defs,
    validate_instances,
)

CITED_BY = "cited_by"
DEFAULT_REVIEW_STATUS = "draft"


@dataclass
class BuildResult:
    ok: bool
    errors: list[Violation] = field(default_factory=list)
    warnings: list[Violation] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    source_hash: str = ""


def instance_files(instances_dir: Path) -> list[Path]:
    return sorted(Path(instances_dir).glob("*.yaml"))


def read_instances(instances_dir: Path) -> tuple[list[dict], list[dict]]:
    """instances/*.yaml을 파일 이름순으로 읽어 객체와 링크를 모은다."""
    objects: list[dict] = []
    links: list[dict] = []
    for path in instance_files(instances_dir):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        objects.extend(doc.get("objects") or [])
        links.extend(doc.get("links") or [])
    return objects, links


def source_hash(schema_path: Path, instances_dir: Path) -> str:
    digest = hashlib.sha256()
    for path in [Path(schema_path), *instance_files(instances_dir)]:
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _cell(prop: PropertyDef, value: Any) -> Any:
    if value is None:
        return None
    if prop.datatype in ("list", "json"):
        return json.dumps(value, ensure_ascii=False, default=str)
    if prop.datatype == "date":
        return value.isoformat() if isinstance(value, dt.date) else value
    return value


def _all_links(objects: list[dict], links: list[dict]) -> list[dict]:
    """명시 링크 + 객체의 citations로 만든 cited_by 링크. 같은 ID는 한 번만 둔다."""
    rows: dict[str, dict] = {}
    for link in links:
        lid = link_id(link["type"], link["from"], link["to"])
        rows[lid] = {
            "id": lid,
            "link_type": link["type"],
            "from_id": link["from"],
            "to_id": link["to"],
            "props_json": json.dumps(link.get("props") or {}, ensure_ascii=False, default=str),
            "citation_ids_json": json.dumps(link.get("citations") or [], ensure_ascii=False),
        }
    for obj in objects:
        for citation in obj.get("citations") or []:
            lid = link_id(CITED_BY, obj["id"], citation)
            rows.setdefault(lid, {
                "id": lid,
                "link_type": CITED_BY,
                "from_id": obj["id"],
                "to_id": citation,
                "props_json": "{}",
                "citation_ids_json": "[]",
            })
    return list(rows.values())


def _write_db(path: Path, schema: Schema, objects: list[dict], links: list[dict], digest: str) -> dict[str, int]:
    metadata = MetaData()
    meta = meta_tables(metadata)
    tables = object_tables(metadata, schema)
    engine = create_engine(f"sqlite:///{path}")
    counts = {t.name: 0 for t in schema.object_types}
    try:
        metadata.create_all(engine)
        with engine.begin() as conn:
            conn.execute(insert(meta["meta_object_type"]), [
                {"name": t.name, "prefix": t.prefix, "table_name": t.table, "label_ko": t.label_ko} for t in schema.object_types
            ])
            conn.execute(insert(meta["meta_property"]), [
                {
                    "object_type": t.name, "name": p.name, "datatype": p.datatype, "required": p.required,
                    "allowed_json": json.dumps(list(p.allowed), ensure_ascii=False) if p.allowed is not None else None,
                    "min_value": p.min, "max_value": p.max, "public": p.public, "label_ko": p.label_ko,
                }
                for t in schema.object_types for p in object_property_defs(schema, t).values()
            ])
            if schema.link_types:
                conn.execute(insert(meta["meta_link_type"]), [
                    {
                        "name": t.name,
                        "from_types_json": json.dumps(list(t.from_types)),
                        "to_types_json": json.dumps(list(t.to_types)),
                        "properties_json": json.dumps(
                            [{"name": p.name, "datatype": p.datatype, "required": p.required,
                              "allowed": list(p.allowed) if p.allowed is not None else None, "min": p.min, "max": p.max}
                             for p in t.properties], ensure_ascii=False),
                    }
                    for t in schema.link_types
                ])
            if schema.action_types:
                conn.execute(insert(meta["meta_action_type"]), [
                    {"name": a.name, "handler_key": a.handler_key,
                     "input_schema_json": json.dumps(a.input_schema, ensure_ascii=False, default=str),
                     "description": a.description}
                    for a in schema.action_types
                ])
            conn.execute(insert(meta["meta_info"]), [{
                "schema_version": schema.version, "booklet_year": schema.booklet_year,
                "built_at": dt.datetime.now(dt.timezone.utc).isoformat(), "source_hash": digest,
            }])

            for object_type in schema.object_types:
                defs = object_property_defs(schema, object_type)
                rows = []
                for obj in (o for o in objects if o["type"] == object_type.name):
                    # 객체마다 채운 속성이 달라도 일괄 INSERT가 되도록 모든 컬럼을 둔다(없으면 NULL).
                    row = {"id": obj["id"], **{name: _cell(prop, obj.get(name)) for name, prop in defs.items()}}
                    if object_type.name != CITATION_TYPE and row.get("review_status") is None:
                        # 사람이 검토했다고 적지 않은 인스턴스는 draft다(SPEC 질문 2).
                        row["review_status"] = DEFAULT_REVIEW_STATUS
                    rows.append(row)
                if rows:
                    conn.execute(insert(tables[object_type.name]), rows)
                counts[object_type.name] = len(rows)

            link_rows = _all_links(objects, links)
            if link_rows:
                conn.execute(insert(meta["link_instance"]), link_rows)
            counts["links"] = len(link_rows)
    finally:
        engine.dispose()
    return counts


def _remove_quietly(path: Path) -> None:
    for candidate in (path, Path(f"{path}-journal"), Path(f"{path}-wal"), Path(f"{path}-shm")):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


def build_ontology_db(schema_path: Path, instances_dir: Path, db_path: Path, audit_db_path: Path) -> BuildResult:
    """빌드하고 감사 1건을 남긴다. 검증 위반은 rejected, 예상 못 한 예외는 error로 남기고 다시 던진다."""
    schema_version: str | None = None
    try:
        schema = load_schema(schema_path)
        schema_version = schema.version
        result = _build(schema, Path(schema_path), Path(instances_dir), Path(db_path))
    except Exception as exc:
        # 오류 메시지에는 입력값이 섞일 수 있어 예외 종류만 남긴다.
        try:
            record_audit(audit_db_path, actor="loader", action="build", schema_version=schema_version,
                         input={}, result={"ok": False}, citation_ids=[], status="error", error=type(exc).__name__)
        except Exception:
            pass  # 감사 기록 실패가 원래 빌드 오류를 가리지 않게 한다
        raise
    record_audit(
        audit_db_path,
        actor="loader",
        action="build",
        schema_version=schema_version,
        input={},
        result={
            "ok": result.ok,
            "errors": len(result.errors),
            "warnings": len(result.warnings),
            "counts": result.counts,
            "source_hash": result.source_hash,
        },
        citation_ids=[],
        status="ok" if result.ok else "rejected",
    )
    return result


def _build(schema: Schema, schema_path: Path, instances_dir: Path, db_path: Path) -> BuildResult:
    objects, links = read_instances(instances_dir)
    digest = source_hash(schema_path, instances_dir)
    errors, warnings = validate_instances(schema, objects, links)
    result = BuildResult(ok=not errors, errors=errors, warnings=warnings, source_hash=digest)
    if not result.ok:
        return result

    db_path.parent.mkdir(parents=True, exist_ok=True)
    # 같은 폴더에 임시 파일을 만들어야 os.replace가 원자적이다.
    fd, tmp_name = tempfile.mkstemp(prefix=f".{db_path.name}.", suffix=".tmp", dir=db_path.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.unlink()  # SQLite가 새 파일로 만들게 비운다
        result.counts = _write_db(tmp_path, schema, objects, links, digest)
        os.replace(tmp_path, db_path)
    finally:
        _remove_quietly(tmp_path)
    return result

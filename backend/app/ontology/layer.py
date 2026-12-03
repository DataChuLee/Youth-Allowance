"""온톨로지 레이어: 메타데이터를 읽어 조회·액션 실행을 하는 유일한 진입점.

HTTP 라우터(api.py)와 RAG 도구(⑤)가 같은 레이어를 쓴다. 타입별 코드가 없고, 무엇이 있는지는
ontology.db의 meta_* 테이블만 보고 판단한다. 메타데이터에 없는 타입·속성·링크·액션은
조회도 실행도 하지 않는다. SQL 식별자(테이블·컬럼)는 메타데이터에서 온 값만 쓰고,
사용자 값은 모두 바인딩 파라미터로 넘긴다.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.ontology.audit import OBJECT_ID, filter_audit_result, record_audit
from app.ontology.errors import (
    OntologyHandlerError,
    OntologyInvalidError,
    OntologyNotFoundError,
    OntologyNotImplementedError,
    OntologyUnavailableError,
)
from app.ontology.validate import is_iso_date

MAX_DEPTH = 3
REVERSE_PREFIX = "^"
CITED_BY = "cited_by"

Handler = Callable[["OntologyLayer", dict], dict]


@dataclass(frozen=True)
class _Property:
    name: str
    datatype: str
    required: bool
    allowed: list | None
    min: float | None
    max: float | None
    public: bool = True
    label_ko: str | None = None

    def describe(self) -> dict:
        return {"name": self.name, "datatype": self.datatype, "required": self.required,
                "allowed": self.allowed, "min": self.min, "max": self.max, "public": self.public,
                "label_ko": self.label_ko}


@dataclass(frozen=True)
class _ObjectType:
    name: str
    prefix: str
    table: str
    label_ko: str
    properties: dict[str, _Property]


@dataclass(frozen=True)
class _Metadata:
    schema_version: str
    object_types: dict[str, _ObjectType]
    link_types: dict[str, dict]
    action_types: dict[str, dict]

    def citation_table(self) -> str | None:
        citation = self.object_types.get("Citation")
        return citation.table if citation else None

    def common_property_names(self) -> set[str]:
        """모든 객체 타입이 가진 속성(공통 속성: names·aliases·review_status 등)."""
        names = [set(t.properties) for t in self.object_types.values()]
        return set.intersection(*names) if names else set()

    def citation_properties(self) -> list[_Property]:
        """근거 목록에 넣을 Citation 속성: 공개 속성 중 공통 속성을 뺀 근거 고유 속성(page·quote 등).
        비공개로 바꾸면 자동으로 빠진다."""
        citation = self.object_types.get("Citation")
        if citation is None:
            return []
        common = self.common_property_names() if len(self.object_types) > 1 else set()
        return [p for p in citation.properties.values() if p.public and p.name not in common]

    def type_of_id(self, object_id: str) -> _ObjectType | None:
        prefix = object_id.split("-", 1)[0]
        return next((t for t in self.object_types.values() if t.prefix == prefix), None)


class OntologyLayer:
    def __init__(self, db_path: Path, audit_db_path: Path, handlers: dict[str, Handler] | None = None) -> None:
        self.db_path = Path(db_path)
        self.audit_db_path = Path(audit_db_path)
        self.handlers = dict(handlers or {})

    # ---- 연결·메타데이터 ----

    def _connect(self) -> sqlite3.Connection:
        if not self.db_path.is_file():
            raise OntologyUnavailableError("온톨로지 DB가 없습니다. build_db로 먼저 빌드하세요.")
        # 읽기 전용 연결. 요청마다 열고 닫아 재빌드(os.replace)를 막지 않는다.
        connection = sqlite3.connect(f"{self.db_path.resolve().as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def _metadata(self, conn: sqlite3.Connection) -> _Metadata:
        try:
            return self._read_metadata(conn)
        except sqlite3.DatabaseError as exc:
            # 메타 테이블이 없거나 깨진 DB는 아직 빌드되지 않은 것과 같다.
            raise OntologyUnavailableError("온톨로지 DB를 읽을 수 없습니다. build_db로 다시 빌드하세요.") from exc

    def _read_metadata(self, conn: sqlite3.Connection) -> _Metadata:
        properties: dict[str, dict[str, _Property]] = {}
        for row in conn.execute("SELECT * FROM meta_property"):
            properties.setdefault(row["object_type"], {})[row["name"]] = _Property(
                name=row["name"], datatype=row["datatype"], required=bool(row["required"]),
                allowed=json.loads(row["allowed_json"]) if row["allowed_json"] else None,
                min=row["min_value"], max=row["max_value"],
                public=bool(row["public"]) if "public" in row.keys() else True,
                label_ko=row["label_ko"] if "label_ko" in row.keys() else None,
            )
        object_types = {
            row["name"]: _ObjectType(row["name"], row["prefix"], row["table_name"], row["label_ko"], properties.get(row["name"], {}))
            for row in conn.execute("SELECT * FROM meta_object_type")
        }
        link_types = {
            row["name"]: {
                "name": row["name"],
                "from_types": json.loads(row["from_types_json"]),
                "to_types": json.loads(row["to_types_json"]),
                "properties": json.loads(row["properties_json"]),
            }
            for row in conn.execute("SELECT * FROM meta_link_type")
        }
        action_types = {
            row["name"]: {
                "name": row["name"],
                "handler_key": row["handler_key"],
                "description": row["description"],
                "input_schema": json.loads(row["input_schema_json"]),
            }
            for row in conn.execute("SELECT * FROM meta_action_type")
        }
        info = conn.execute("SELECT schema_version FROM meta_info").fetchone()
        return _Metadata(info["schema_version"] if info else "", object_types, link_types, action_types)

    def metadata(self) -> _Metadata:
        conn = self._connect()
        try:
            return self._metadata(conn)
        finally:
            conn.close()

    # ---- 타입 조회 ----

    def list_types(self) -> dict:
        meta = self.metadata()
        return {
            "schema_version": meta.schema_version,
            "object_types": [
                {"name": t.name, "label_ko": t.label_ko, "prefix": t.prefix,
                 "properties": [p.describe() for p in t.properties.values()]}
                for t in meta.object_types.values()
            ],
            "link_types": list(meta.link_types.values()),
            "action_types": [
                {"name": a["name"], "description": a["description"], "input_schema": a["input_schema"]}
                for a in meta.action_types.values()
            ],
        }

    # ---- 인스턴스 조회 ----

    def get_objects(self, type_name: str, *, object_id: str | None = None, filters: dict[str, str] | None = None,
                    follow: str | None = None, depth: int = 1) -> list[dict]:
        conn = self._connect()
        try:
            meta = self._metadata(conn)
            object_type = meta.object_types.get(type_name)
            if object_type is None:
                raise OntologyNotFoundError(f"정의되지 않은 객체 타입입니다: {type_name}")
            if not 1 <= depth <= MAX_DEPTH:
                raise OntologyInvalidError(f"depth는 1~{MAX_DEPTH}이어야 합니다.")
            if follow is not None:
                self._link_def(meta, follow)  # 메타에 없는 링크면 여기서 거부

            rows = self._select(conn, object_type, object_id=object_id, filters=filters or {})
            if object_id is not None and not rows:
                raise OntologyNotFoundError(f"없는 객체입니다: {object_id}")
            objects = [self._to_object(conn, meta, object_type, row) for row in rows]
            if follow is not None:
                for obj in objects:
                    self._attach_links(conn, meta, obj, follow, depth)
            return objects
        finally:
            conn.close()

    def get_object(self, object_id: str, *, include_private: bool = False) -> dict | None:
        """ID로 객체 하나(핸들러용). 없으면 None. include_private면 public: false 속성도 준다."""
        conn = self._connect()
        try:
            meta = self._metadata(conn)
            return self._load_by_id(conn, meta, object_id, include_private=include_private)
        finally:
            conn.close()

    def _link_def(self, meta: _Metadata, follow: str) -> tuple[str, bool]:
        reverse = follow.startswith(REVERSE_PREFIX)
        name = follow[1:] if reverse else follow
        if name not in meta.link_types:
            raise OntologyInvalidError(f"정의되지 않은 링크입니다: {follow}")
        return name, reverse

    def _select(self, conn: sqlite3.Connection, object_type: _ObjectType, *, object_id: str | None,
                filters: dict[str, str]) -> list[sqlite3.Row]:
        clauses: list[str] = []
        params: list[Any] = []
        if object_id is not None:
            clauses.append("id = ?")
            params.append(object_id)
        list_filters: list[tuple[str, str]] = []
        for key, raw in filters.items():
            prop = object_type.properties.get(key)
            if prop is None or not prop.public:
                # 비공개 속성은 필터로도 쓰지 않는다(값을 맞히는 질의가 되지 않게).
                raise OntologyInvalidError(f"정의되지 않은 속성 필터입니다: {key}")
            if prop.datatype in ("list", "json"):
                list_filters.append((key, raw))  # JSON 텍스트라 파이썬에서 비교한다
                continue
            clauses.append(f'"{prop.name}" = ?')  # 컬럼 이름은 메타데이터 값
            params.append(_coerce(prop, raw))
        sql = f'SELECT * FROM "{object_type.table}"'  # 테이블 이름은 메타데이터 값
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id"
        rows = conn.execute(sql, params).fetchall()
        for key, raw in list_filters:
            rows = [r for r in rows if _contains(r[key], raw)]
        return rows

    def _to_object(self, conn: sqlite3.Connection, meta: _Metadata, object_type: _ObjectType, row: sqlite3.Row,
                   *, include_private: bool = False) -> dict:
        obj: dict[str, Any] = {"id": row["id"], "type": object_type.name}
        for name, prop in object_type.properties.items():
            value = row[name]
            if value is None or (not prop.public and not include_private):
                continue
            obj[name] = _decode(prop, value)
        obj["citations"] = self._citations(conn, meta, row["id"])
        return obj

    def _citations(self, conn: sqlite3.Connection, meta: _Metadata, object_id: str) -> list[dict]:
        # 근거는 쪽수와 원문 인용을 함께 준다(SPEC ③, 2026-12-02 결정). public: false 속성은 넣지 않는다.
        table = meta.citation_table()
        if table is None:
            return []
        props = meta.citation_properties()
        selected = ", ".join(f'c."{p.name}"' for p in props)  # 테이블·컬럼 이름은 메타데이터 값
        rows = conn.execute(
            f'SELECT c.id{", " + selected if selected else ""} FROM link_instance l JOIN "{table}" c ON c.id = l.to_id'
            " WHERE l.link_type = ? AND l.from_id = ? ORDER BY c.id",
            (CITED_BY, object_id),
        ).fetchall()
        citations = [{"id": r["id"], **{p.name: _decode(p, r[p.name]) for p in props if r[p.name] is not None}} for r in rows]
        return sorted(citations, key=lambda c: (c.get("page", 0), c["id"]))

    def _load_by_id(self, conn: sqlite3.Connection, meta: _Metadata, object_id: str, *, include_private: bool = False) -> dict | None:
        object_type = meta.type_of_id(object_id)
        if object_type is None:
            return None
        row = conn.execute(f'SELECT * FROM "{object_type.table}" WHERE id = ?', (object_id,)).fetchone()
        return self._to_object(conn, meta, object_type, row, include_private=include_private) if row else None

    def _attach_links(self, conn: sqlite3.Connection, meta: _Metadata, obj: dict, follow: str, depth: int) -> None:
        name, reverse = self._link_def(meta, follow)
        mine, other = ("to_id", "from_id") if reverse else ("from_id", "to_id")
        rows = conn.execute(
            f"SELECT id, {other} AS target, props_json FROM link_instance WHERE link_type = ? AND {mine} = ? ORDER BY id",
            (name, obj["id"]),
        ).fetchall()
        linked = []
        for row in rows:
            target = self._load_by_id(conn, meta, row["target"])
            if target is None:
                continue
            if depth > 1:
                self._attach_links(conn, meta, target, follow, depth - 1)
            linked.append({"link_id": row["id"], "props": json.loads(row["props_json"]), "object": target})
        obj["links"] = {follow: linked}

    def links_of(self, object_id: str, link_type: str, *, reverse: bool = False) -> list[dict]:
        """핸들러용: 객체의 링크(대상 객체·props·citation_ids). 대상 객체에 비공개 속성은 없다.
        비공개 속성이 필요하면 get_object(id, include_private=True)를 쓴다."""
        conn = self._connect()
        try:
            meta = self._metadata(conn)
            if link_type not in meta.link_types:
                raise OntologyInvalidError(f"정의되지 않은 링크입니다: {link_type}")
            mine, other = ("to_id", "from_id") if reverse else ("from_id", "to_id")
            rows = conn.execute(
                f"SELECT id, {other} AS target, props_json, citation_ids_json FROM link_instance"
                f" WHERE link_type = ? AND {mine} = ? ORDER BY id",
                (link_type, object_id),
            ).fetchall()
            out = []
            for row in rows:
                target = self._load_by_id(conn, meta, row["target"])
                if target is not None:
                    out.append({"link_id": row["id"], "props": json.loads(row["props_json"]),
                                "citation_ids": json.loads(row["citation_ids_json"]), "object": target})
            return out
        finally:
            conn.close()

    # ---- 액션 실행 ----

    def run_action(self, name: str, payload: dict, *, actor: str = "api") -> dict:
        meta = self.metadata()
        action = meta.action_types.get(name)
        if action is None:
            raise OntologyNotFoundError(f"정의되지 않은 액션입니다: {name}")
        audit_input = payload if isinstance(payload, dict) else {}
        audit = dict(actor=actor, action=name, schema_version=meta.schema_version, input=audit_input)

        problems = validate_action_input(action["input_schema"], payload)
        if problems:
            # 키 이름도 사용자가 정할 수 있어 감사에는 위반 종류만 남긴다(SPEC 질문 1). 메시지는 응답에만 쓴다.
            codes = sorted({code for code, _ in problems})
            record_audit(self.audit_db_path, **audit, result={"errors": codes}, citation_ids=[], status="rejected")
            raise OntologyInvalidError("액션 입력이 올바르지 않습니다: " + "; ".join(message for _, message in problems))

        handler = self.handlers.get(action["handler_key"])
        if handler is None:
            record_audit(self.audit_db_path, **audit, result={}, citation_ids=[], status="error", error="HandlerNotImplemented")
            raise OntologyNotImplementedError(f"아직 구현되지 않은 액션입니다: {name}")

        try:
            result = handler(self, dict(payload))
            if not isinstance(result, dict):
                raise TypeError("핸들러 결과는 dict여야 한다")
        except (OntologyInvalidError, OntologyNotFoundError) as exc:
            # 핸들러가 판단한 잘못된 대상·없는 ID는 그대로 422·404로 돌려준다.
            record_audit(self.audit_db_path, **audit, result={}, citation_ids=[], status="rejected", error=type(exc).__name__)
            raise
        except Exception as exc:
            # 오류 메시지에 입력이 섞일 수 있어 예외 종류만 남긴다.
            record_audit(self.audit_db_path, **audit, result={}, citation_ids=[], status="error", error=type(exc).__name__)
            raise OntologyHandlerError(f"액션 실행에 실패했습니다: {name}") from exc

        # 응답에는 핸들러 결과를 그대로 주고, 감사에는 판정·객체 ID·근거만 남긴다(SPEC 질문 1).
        kept = filter_audit_result(result)
        record_audit(self.audit_db_path, **audit, result=kept, citation_ids=_id_list(result.get("citation_ids")), status="ok")
        return {"action": name, "result": result}


# ---- 순수 함수 ----

def _decode(prop: _Property, value: Any) -> Any:
    """DB에 저장된 값을 속성 타입으로 되돌린다(list·json은 JSON 텍스트, bool은 정수로 저장)."""
    if prop.datatype in ("list", "json"):
        return json.loads(value)
    if prop.datatype == "bool":
        return bool(value)
    return value


def _id_list(value: Any) -> list[str]:
    """객체 ID 목록만 받는다. 문자열 하나 등 다른 형식은 버린다(글자 단위로 쪼개지 않게)."""
    if isinstance(value, list) and all(isinstance(v, str) and OBJECT_ID.match(v) for v in value):
        return list(value)
    return []


def _coerce(prop: _Property, raw: str) -> Any:
    """쿼리 문자열 값을 속성 타입으로 바꾼다. 바꿀 수 없으면 422."""
    try:
        if prop.datatype == "int":
            return int(raw)
        if prop.datatype == "float":
            return float(raw)
        if prop.datatype == "bool":
            if raw.lower() in ("true", "1"):
                return 1
            if raw.lower() in ("false", "0"):
                return 0
            raise ValueError(raw)
    except ValueError as exc:
        raise OntologyInvalidError(f"{prop.name} 값의 형식이 올바르지 않습니다.") from exc
    return raw


def _contains(stored: str | None, raw: str) -> bool:
    if stored is None:
        return False
    value = json.loads(stored)
    return raw in value if isinstance(value, list) else value == raw


def validate_action_input(input_schema: dict, payload: Any) -> list[tuple[str, str]]:
    """액션 입력을 input_schema로 검사해 (위반 종류, 메시지) 목록을 돌려준다. 메시지에 입력값은 넣지 않는다."""
    if not isinstance(payload, dict):
        return [("not_object", "입력은 JSON 객체여야 한다")]
    problems: list[tuple[str, str]] = []
    for key in payload:
        if key not in input_schema:
            problems.append(("unknown_key", f"정의되지 않은 입력 {key}"))
    for key, spec in input_schema.items():
        if key not in payload or payload[key] is None:
            if spec.get("required"):
                problems.append(("missing_required", f"필수 입력 {key} 누락"))
            continue
        problems.extend(_check_input(key, spec, payload[key]))
    return problems


def _check_input(key: str, spec: dict, value: Any) -> list[tuple[str, str]]:
    datatype = spec.get("datatype")
    allowed = spec.get("allowed")
    if datatype == "int":
        if not isinstance(value, int) or isinstance(value, bool):
            return [("bad_type", f"{key}는 정수여야 한다")]
        if ("min" in spec and value < spec["min"]) or ("max" in spec and value > spec["max"]):
            return [("out_of_range", f"{key}가 허용 범위 밖이다")]
    elif datatype == "float":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return [("bad_type", f"{key}는 숫자여야 한다")]
        if ("min" in spec and value < spec["min"]) or ("max" in spec and value > spec["max"]):
            return [("out_of_range", f"{key}가 허용 범위 밖이다")]
    elif datatype == "bool":
        if not isinstance(value, bool):
            return [("bad_type", f"{key}는 참/거짓이어야 한다")]
    elif datatype in ("string", "enum"):
        if not isinstance(value, str):
            return [("bad_type", f"{key}는 문자열이어야 한다")]
        if allowed is not None and value not in allowed:
            return [("not_allowed", f"{key}가 허용값이 아니다")]
    elif datatype == "list":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return [("bad_type", f"{key}는 문자열 목록이어야 한다")]
        if allowed is not None and any(v not in allowed for v in value):
            return [("not_allowed", f"{key}에 허용값이 아닌 항목이 있다")]
    elif datatype == "date":
        if not isinstance(value, str) or not is_iso_date(value):
            return [("bad_type", f"{key}는 YYYY-MM-DD 날짜여야 한다")]
        day = dt.date.fromisoformat(value)
        if ("min_date" in spec and day < dt.date.fromisoformat(str(spec["min_date"]))) or (
            "max_date" in spec and day > dt.date.fromisoformat(str(spec["max_date"]))
        ):
            return [("out_of_range", f"{key}가 허용 기간 밖이다")]
    else:
        return [("bad_type", f"{key}의 입력 형식을 알 수 없다")]  # 모르는 datatype은 통과시키지 않는다
    return []

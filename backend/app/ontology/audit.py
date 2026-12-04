"""감사기록(audit.db).

온톨로지 DB와 다른 파일이라 재빌드해도 남는다. PRD는 대화 기록을 서버에 저장하지 않으므로
(SPEC 질문 1), 입력값은 객체 ID와 check_loss의 event만 남긴다. 나이·소득·학적·질문 원문·
thread_id·날짜는 actor가 누구든 저장하지 않는다.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

OBJECT_ID = re.compile(r"^[A-Z]{3}-[A-Z0-9]+(-[A-Z0-9]+)*-\d{2}$")
# 액션 입력 중 객체 ID를 담는 키. 값이 객체 ID 형식일 때만 남긴다.
ID_INPUT_KEYS = frozenset({"target_id", "payment_id", "object_id"})
# check_loss의 event 허용값(schema.yaml과 같아야 한다. test_ontology_data가 확인한다).
AUDIT_EVENTS = frozenset({
    "employment", "startup", "further_education", "relocation",
    "enlistment", "similar_program", "unemployment_benefit", "voluntary_quit",
})

CREATE_AUDIT_LOG = """
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    schema_version TEXT,
    input_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    citation_ids_json TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT
)
"""


def filter_audit_input(values: dict[str, Any]) -> dict[str, Any]:
    """감사기록에 남겨도 되는 입력만 고른다: 화이트리스트 키의 객체 ID 값과 허용된 event.

    검증 전 원본 입력(입력 검증 실패 기록)이 들어와도 자유 텍스트가 남지 않게 키와 값을 모두 본다.
    """
    kept: dict[str, Any] = {}
    for key, value in values.items():
        if key in ID_INPUT_KEYS and isinstance(value, str) and OBJECT_ID.match(value):
            kept[key] = value
        elif key == "event" and isinstance(value, str) and value in AUDIT_EVENTS:
            kept[key] = value
    return kept


# ok 감사의 result에 남길 키. 판정·상태와 객체 ID·근거만 남기고 나머지(입력을 되돌려 담은 값 등)는 버린다.
# citation_ids는 `*_ids` 규칙(객체 ID 목록 검사)을 탄다.
RESULT_KEYS = frozenset({"verdict", "status", "errors", "ok", "warnings", "counts", "source_hash"})


def filter_audit_result(values: dict[str, Any]) -> dict[str, Any]:
    """감사 result에 남겨도 되는 값만 고른다: 화이트리스트 키, `*_id`(객체 ID), `*_ids`(객체 ID 목록)."""
    kept: dict[str, Any] = {}
    for key, value in values.items():
        if key in RESULT_KEYS:
            kept[key] = value
        elif key.endswith("_id") and isinstance(value, str) and OBJECT_ID.match(value):
            kept[key] = value
        elif key.endswith("_ids") and isinstance(value, list) and all(isinstance(v, str) and OBJECT_ID.match(v) for v in value):
            kept[key] = value
    return kept


def connect_audit(audit_db_path: Path) -> sqlite3.Connection:
    path = Path(audit_db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(CREATE_AUDIT_LOG)
    return connection


def record_audit(
    audit_db_path: Path,
    *,
    actor: str,
    action: str,
    schema_version: str | None,
    input: dict[str, Any],
    result: dict[str, Any],
    citation_ids: list[str],
    status: str,
    error: str | None = None,
) -> None:
    connection = connect_audit(audit_db_path)
    try:
        with connection:
            connection.execute(
                "INSERT INTO audit_log (ts, actor, action, schema_version, input_json, result_json, citation_ids_json, status, error)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    dt.datetime.now(dt.timezone.utc).isoformat(),
                    actor,
                    action,
                    schema_version,
                    json.dumps(filter_audit_input(input), ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False, default=str),
                    json.dumps(list(citation_ids), ensure_ascii=False),
                    status,
                    error,
                ),
            )
    finally:
        connection.close()

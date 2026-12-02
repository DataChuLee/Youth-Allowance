import json
import sqlite3
from pathlib import Path

import pytest
import yaml

from app.core.config import BACKEND_DIR, Settings
from app.ontology.audit import record_audit
from app.ontology.loader import BuildResult, build_ontology_db, read_instances
from app.ontology.schema import SchemaError, load_schema
from app.ontology.validate import link_id

VERDICTS = ["allowed", "conditional", "prohibited", "unclear"]

# 테스트용 schema.yaml. 형식은 실제 backend/app/ontology/schema.yaml과 같다(링크는 from/to 키).
SCHEMA_DOC = {
    "version": "0.1-test",
    "booklet_year": 2026,
    "id_pattern": r"^(PRG|REQ|EXC|EXP|SPD|PAY|CIT)-[A-Z0-9]+(-[A-Z0-9]+)*-\d{2}$",
    "common_properties": [
        {"name": "names", "datatype": "list", "required": True},
        {"name": "aliases", "datatype": "list"},
        {"name": "unverified_aliases", "datatype": "list"},
        {"name": "review_status", "datatype": "enum", "allowed": ["draft", "reviewed"]},
        {"name": "note", "datatype": "text"},
    ],
    "object_types": [
        {
            "name": "Program",
            "prefix": "PRG",
            "table": "obj_program",
            "label_ko": "사업",
            "properties": [{"name": "monthly_amount", "datatype": "int", "min": 0}],
        },
        {
            "name": "Requirement",
            "prefix": "REQ",
            "table": "obj_requirement",
            "label_ko": "자격 요건",
            "properties": [
                {"name": "kind", "datatype": "enum", "required": True, "allowed": ["age", "residence", "income", "employment", "education"]},
                {"name": "min_value", "datatype": "int"},
                {"name": "max_value", "datatype": "int"},
            ],
        },
        {
            "name": "Exclusion",
            "prefix": "EXC",
            "table": "obj_exclusion",
            "label_ko": "제외 대상",
            "properties": [{"name": "order", "datatype": "int", "min": 1, "max": 9}],
        },
        {
            "name": "Exception",
            "prefix": "EXP",
            "table": "obj_exception",
            "label_ko": "예외",
            "properties": [{"name": "effect", "datatype": "enum", "allowed": ["allow", "allow_if", "maintain", "extend"]}],
        },
        {
            "name": "SpendingCategory",
            "prefix": "SPD",
            "table": "obj_spending_category",
            "label_ko": "지출 항목",
            "properties": [{"name": "card_verdict", "datatype": "enum", "allowed": VERDICTS}],
        },
        {
            "name": "PaymentMethod",
            "prefix": "PAY",
            "table": "obj_payment_method",
            "label_ko": "결제 수단",
            "properties": [{"name": "default_verdict", "datatype": "enum", "allowed": VERDICTS}],
        },
        {
            "name": "Citation",
            "prefix": "CIT",
            "table": "obj_citation",
            "label_ko": "책자 근거",
            "properties": [
                {"name": "page", "datatype": "int", "required": True, "min": 1, "max": 35},
                {"name": "quote", "datatype": "text", "required": True},
            ],
        },
    ],
    "link_types": [
        {"name": "has_requirement", "from": ["Program"], "to": ["Requirement"]},
        {"name": "excludes", "from": ["Program"], "to": ["Exclusion"]},
        {"name": "exception_of", "from": ["Exception"], "to": ["Requirement", "Exclusion"]},
        {
            "name": "payment_rule",
            "from": ["SpendingCategory"],
            "to": ["PaymentMethod"],
            "properties": [
                {"name": "verdict", "datatype": "enum", "required": True, "allowed": VERDICTS},
                {"name": "condition", "datatype": "text"},
            ],
        },
        {"name": "cited_by", "from": ["*"], "to": ["Citation"]},
    ],
    "action_types": [
        {
            "name": "check_eligibility",
            "handler_key": "check_eligibility",
            "description": "신청 자격 판정",
            "input_schema": {"type": "object", "properties": {"age": {"type": "integer"}}},
        }
    ],
}


def citation_doc() -> dict:
    return {
        "objects": [
            {"id": "CIT-P07-01", "type": "Citation", "page": 7, "quote": "만 19~34세"},
            {"id": "CIT-P13-01", "type": "Citation", "page": 13, "quote": "현금 사용(계좌이체)은"},
        ],
        "links": [],
    }


def core_doc() -> dict:
    return {
        "objects": [
            {"id": "PRG-YOUTH-01", "type": "Program", "names": ["청년수당"], "monthly_amount": 500000, "citations": ["CIT-P07-01"]},
            {
                "id": "REQ-AGE-01",
                "type": "Requirement",
                "names": ["나이", "연령"],
                "kind": "age",
                "min_value": 19,
                "max_value": 34,
                "review_status": "reviewed",
                "citations": ["CIT-P07-01"],
            },
            {"id": "EXC-STUDENT-01", "type": "Exclusion", "names": ["재학생"], "order": 4, "citations": ["CIT-P07-01"]},
            {"id": "EXP-OPENUNIV-01", "type": "Exception", "names": ["방송통신대"], "effect": "allow", "citations": ["CIT-P07-01"]},
            {"id": "SPD-RENT-01", "type": "SpendingCategory", "names": ["월세"], "card_verdict": "prohibited", "citations": ["CIT-P13-01"]},
            {"id": "PAY-TRANSFER-01", "type": "PaymentMethod", "names": ["계좌이체"], "default_verdict": "prohibited", "citations": ["CIT-P13-01"]},
        ],
        "links": [
            {"type": "has_requirement", "from": "PRG-YOUTH-01", "to": "REQ-AGE-01", "citations": ["CIT-P07-01"]},
            {"type": "excludes", "from": "PRG-YOUTH-01", "to": "EXC-STUDENT-01", "citations": ["CIT-P07-01"]},
            {"type": "exception_of", "from": "EXP-OPENUNIV-01", "to": "EXC-STUDENT-01", "citations": ["CIT-P07-01"]},
            {
                "type": "payment_rule",
                "from": "SPD-RENT-01",
                "to": "PAY-TRANSFER-01",
                "props": {"verdict": "conditional", "condition": "증빙 3종 제출"},
                "citations": ["CIT-P13-01"],
            },
        ],
    }


# 명시 링크 4개 + 객체 citations에서 나온 cited_by 6개
EXPECTED_COUNTS = {
    "Program": 1,
    "Requirement": 1,
    "Exclusion": 1,
    "Exception": 1,
    "SpendingCategory": 1,
    "PaymentMethod": 1,
    "Citation": 2,
    "links": 10,
}


def write_yaml(path: Path, doc: dict) -> None:
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")


@pytest.fixture
def paths(tmp_path: Path) -> dict[str, Path]:
    instances = tmp_path / "instances"
    instances.mkdir()
    db_dir = tmp_path / "db"
    db_dir.mkdir()
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    schema_path = tmp_path / "schema.yaml"
    write_yaml(schema_path, SCHEMA_DOC)
    write_yaml(instances / "00_citations.yaml", citation_doc())
    write_yaml(instances / "10_core.yaml", core_doc())
    return {
        "schema": schema_path,
        "instances": instances,
        "db": db_dir / "ontology.db",
        "audit": audit_dir / "audit.db",
    }


def build(paths: dict[str, Path]) -> BuildResult:
    return build_ontology_db(paths["schema"], paths["instances"], paths["db"], paths["audit"])


def query(db_path: Path, sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def audit_rows(audit_path: Path) -> list[dict]:
    conn = sqlite3.connect(audit_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM audit_log ORDER BY id")]
    finally:
        conn.close()


def corrupt(paths: dict[str, Path], mutate) -> None:
    doc = core_doc()
    mutate(doc)
    write_yaml(paths["instances"] / "10_core.yaml", doc)


def obj(doc: dict, object_id: str) -> dict:
    return next(o for o in doc["objects"] if o["id"] == object_id)


# --- 설정 ---


def test_settings_without_env_returns_default_ontology_db_paths(monkeypatch) -> None:
    monkeypatch.delenv("ONTOLOGY_DB_PATH", raising=False)
    monkeypatch.delenv("ONTOLOGY_AUDIT_DB_PATH", raising=False)

    settings = Settings(_env_file=None)

    assert settings.ontology_db_path == BACKEND_DIR / "ontology.db"
    assert settings.ontology_audit_db_path == BACKEND_DIR / "audit.db"


def test_settings_with_env_returns_overridden_ontology_db_paths(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("ONTOLOGY_DB_PATH", str(tmp_path / "o.db"))
    monkeypatch.setenv("ONTOLOGY_AUDIT_DB_PATH", str(tmp_path / "a.db"))

    settings = Settings(_env_file=None)

    assert settings.ontology_db_path == tmp_path / "o.db"
    assert settings.ontology_audit_db_path == tmp_path / "a.db"


# --- 스키마 로드 ---


def test_load_schema_with_valid_yaml_returns_schema_definitions(paths) -> None:
    schema = load_schema(paths["schema"])

    assert schema.version == "0.1-test"
    assert schema.booklet_year == 2026
    assert len(schema.object_types) == 7
    assert len(schema.link_types) == 5
    assert len(schema.action_types) == 1
    assert schema.object_type("Requirement").prefix == "REQ"
    assert schema.object_type("Requirement").table == "obj_requirement"
    assert schema.link_type("cited_by").from_types == ("*",)
    assert schema.link_type("payment_rule").properties[0].allowed == tuple(VERDICTS)


def test_load_schema_with_unknown_name_returns_none(paths) -> None:
    schema = load_schema(paths["schema"])

    assert schema.object_type("Ghost") is None
    assert schema.link_type("related_to") is None


def _write_schema_variant(tmp_path: Path, mutate) -> Path:
    doc = json.loads(json.dumps(SCHEMA_DOC))
    mutate(doc)
    path = tmp_path / "variant.yaml"
    write_yaml(path, doc)
    return path


def test_load_schema_with_duplicate_prefix_raises_schema_error(tmp_path) -> None:
    def mutate(doc: dict) -> None:
        doc["object_types"][1]["prefix"] = "PRG"

    with pytest.raises(SchemaError):
        load_schema(_write_schema_variant(tmp_path, mutate))


def test_load_schema_with_duplicate_table_raises_schema_error(tmp_path) -> None:
    def mutate(doc: dict) -> None:
        doc["object_types"][1]["table"] = "obj_program"

    with pytest.raises(SchemaError):
        load_schema(_write_schema_variant(tmp_path, mutate))


def test_load_schema_with_unknown_datatype_raises_schema_error(tmp_path) -> None:
    def mutate(doc: dict) -> None:
        doc["object_types"][0]["properties"][0]["datatype"] = "money"

    with pytest.raises(SchemaError):
        load_schema(_write_schema_variant(tmp_path, mutate))


def test_schema_error_is_value_error() -> None:
    assert issubclass(SchemaError, ValueError)


# --- 인스턴스 읽기 ---


def test_read_instances_with_multiple_files_returns_objects_in_filename_order(paths) -> None:
    (paths["instances"] / "notes.txt").write_text("not yaml", encoding="utf-8")

    objects, links = read_instances(paths["instances"])

    expected_ids = [o["id"] for o in citation_doc()["objects"]] + [o["id"] for o in core_doc()["objects"]]
    assert [o["id"] for o in objects] == expected_ids
    assert len(links) == len(core_doc()["links"])


# --- 빌드 성공 ---


def test_build_ontology_db_with_valid_instances_returns_ok_and_counts(paths) -> None:
    result = build(paths)

    assert result.ok is True
    assert result.errors == []
    assert result.counts == EXPECTED_COUNTS
    assert paths["db"].is_file()


def test_build_ontology_db_with_valid_instances_writes_meta_tables(paths) -> None:
    result = build(paths)

    assert query(paths["db"], "SELECT COUNT(*) FROM meta_object_type")[0][0] == 7
    assert query(paths["db"], "SELECT COUNT(*) FROM meta_link_type")[0][0] == 5
    assert query(paths["db"], "SELECT COUNT(*) FROM meta_action_type")[0][0] == 1
    assert query(paths["db"], "SELECT prefix, table_name FROM meta_object_type WHERE name = 'Requirement'") == [
        ("REQ", "obj_requirement")
    ]
    kind = query(
        paths["db"],
        "SELECT datatype, required, allowed_json FROM meta_property WHERE object_type = 'Requirement' AND name = 'kind'",
    )
    assert kind[0][0] == "enum"
    assert bool(kind[0][1]) is True
    assert json.loads(kind[0][2]) == ["age", "residence", "income", "employment", "education"]
    info = query(paths["db"], "SELECT schema_version, booklet_year, source_hash, built_at FROM meta_info")
    assert len(info) == 1
    assert info[0][:3] == ("0.1-test", 2026, result.source_hash)
    assert info[0][3]


def test_build_ontology_db_with_valid_instances_returns_sha256_source_hash(paths) -> None:
    result = build(paths)

    assert len(result.source_hash) == 64
    int(result.source_hash, 16)


def test_build_ontology_db_with_valid_instances_writes_object_rows(paths) -> None:
    build(paths)

    rows = query(paths["db"], "SELECT min_value, max_value, kind, names FROM obj_requirement WHERE id = 'REQ-AGE-01'")
    assert rows[0][:3] == (19, 34, "age")
    assert json.loads(rows[0][3]) == ["나이", "연령"]
    assert query(paths["db"], "SELECT page FROM obj_citation WHERE id = 'CIT-P13-01'") == [(13,)]


def test_build_ontology_db_with_valid_instances_writes_links_with_deterministic_ids(paths) -> None:
    build(paths)

    rows = query(
        paths["db"],
        "SELECT id, from_id, to_id, props_json, citation_ids_json FROM link_instance WHERE link_type = 'payment_rule'",
    )
    assert len(rows) == 1
    assert rows[0][0] == link_id("payment_rule", "SPD-RENT-01", "PAY-TRANSFER-01")
    assert rows[0][1:3] == ("SPD-RENT-01", "PAY-TRANSFER-01")
    assert json.loads(rows[0][3]) == {"verdict": "conditional", "condition": "증빙 3종 제출"}
    assert json.loads(rows[0][4]) == ["CIT-P13-01"]


def test_build_ontology_db_with_object_citations_writes_cited_by_links(paths) -> None:
    build(paths)

    ids = {row[0] for row in query(paths["db"], "SELECT id FROM link_instance WHERE link_type = 'cited_by'")}
    assert link_id("cited_by", "REQ-AGE-01", "CIT-P07-01") in ids
    assert link_id("cited_by", "SPD-RENT-01", "CIT-P13-01") in ids
    assert len(ids) == 6


def test_build_ontology_db_with_object_without_citations_returns_ok_with_warning(paths) -> None:
    corrupt(paths, lambda doc: obj(doc, "EXC-STUDENT-01").pop("citations"))

    result = build(paths)

    assert result.ok is True
    assert ("missing_citation", "EXC-STUDENT-01") in {(v.code, v.ref) for v in result.warnings}


# --- 멱등 ---


def test_build_ontology_db_twice_with_same_yaml_returns_same_row_counts(paths) -> None:
    first = build(paths)
    first_rows = query(paths["db"], "SELECT COUNT(*) FROM link_instance")[0][0]

    second = build(paths)

    assert second.counts == first.counts
    assert query(paths["db"], "SELECT COUNT(*) FROM link_instance")[0][0] == first_rows
    assert query(paths["db"], "SELECT COUNT(*) FROM obj_requirement")[0][0] == 1


def test_build_ontology_db_twice_with_same_yaml_returns_same_link_ids_and_hash(paths) -> None:
    first = build(paths)
    first_ids = {row[0] for row in query(paths["db"], "SELECT id FROM link_instance")}

    second = build(paths)

    assert {row[0] for row in query(paths["db"], "SELECT id FROM link_instance")} == first_ids
    assert second.source_hash == first.source_hash


def test_build_ontology_db_with_changed_instance_returns_different_source_hash(paths) -> None:
    first = build(paths)
    corrupt(paths, lambda doc: obj(doc, "REQ-AGE-01").update(note="수정"))

    second = build(paths)

    assert second.ok is True
    assert second.source_hash != first.source_hash


# --- 거부와 원자적 교체 ---


def _drop_names(doc: dict) -> None:
    obj(doc, "REQ-AGE-01").pop("names")


def _maybe_verdict(doc: dict) -> None:
    doc["links"][3]["props"]["verdict"] = "maybe"


def _page_zero(doc: dict) -> None:
    doc["objects"].append({"id": "CIT-P00-01", "type": "Citation", "page": 0, "quote": "없음"})


def _lowercase_id(doc: dict) -> None:
    doc["objects"].append({"id": "req-age-1", "type": "Requirement", "names": ["나이"], "kind": "age", "citations": ["CIT-P07-01"]})


def _prefix_mismatch(doc: dict) -> None:
    doc["objects"].append({"id": "SPD-AGE-01", "type": "Requirement", "names": ["나이"], "kind": "age", "citations": ["CIT-P07-01"]})


def _dangling(doc: dict) -> None:
    doc["links"][2]["to"] = "EXC-NOWHERE-01"


def _type_mismatch(doc: dict) -> None:
    doc["links"].append({"type": "payment_rule", "from": "REQ-AGE-01", "to": "CIT-P07-01", "props": {"verdict": "allowed"}})


REJECT_CASES = {
    "missing_names": (_drop_names, "missing_required"),
    "verdict_maybe": (_maybe_verdict, "not_allowed"),
    "citation_page_zero": (_page_zero, "out_of_range"),
    "bad_id": (_lowercase_id, "bad_id"),
    "prefix_mismatch": (_prefix_mismatch, "prefix_mismatch"),
    "dangling_link": (_dangling, "dangling_link"),
    "link_type_mismatch": (_type_mismatch, "link_type_mismatch"),
}


@pytest.mark.parametrize("case", list(REJECT_CASES))
def test_build_ontology_db_with_invalid_instance_returns_rejected_with_violation(paths, case) -> None:
    mutate, code = REJECT_CASES[case]
    corrupt(paths, mutate)

    result = build(paths)

    assert result.ok is False
    assert code in {v.code for v in result.errors}


@pytest.mark.parametrize("case", list(REJECT_CASES))
def test_build_ontology_db_with_invalid_instance_keeps_existing_db(paths, case) -> None:
    good = build(paths)
    before_bytes = paths["db"].read_bytes()
    before_files = sorted(p.name for p in paths["db"].parent.iterdir())
    corrupt(paths, REJECT_CASES[case][0])

    result = build(paths)

    assert result.ok is False
    assert paths["db"].read_bytes() == before_bytes
    assert query(paths["db"], "SELECT source_hash FROM meta_info") == [(good.source_hash,)]
    assert sorted(p.name for p in paths["db"].parent.iterdir()) == before_files


def test_build_ontology_db_with_invalid_instance_and_no_existing_db_leaves_no_file(paths) -> None:
    corrupt(paths, _drop_names)

    result = build(paths)

    assert result.ok is False
    assert not paths["db"].exists()
    assert list(paths["db"].parent.iterdir()) == []


# --- 감사 ---


def test_build_ontology_db_with_valid_instances_records_one_ok_audit(paths) -> None:
    build(paths)

    rows = audit_rows(paths["audit"])
    assert len(rows) == 1
    assert (rows[0]["actor"], rows[0]["action"], rows[0]["status"]) == ("loader", "build", "ok")
    assert rows[0]["schema_version"] == "0.1-test"
    assert rows[0]["ts"]


def test_build_ontology_db_with_invalid_instance_records_one_rejected_audit(paths) -> None:
    corrupt(paths, _drop_names)

    build(paths)

    rows = audit_rows(paths["audit"])
    assert len(rows) == 1
    assert (rows[0]["actor"], rows[0]["action"], rows[0]["status"]) == ("loader", "build", "rejected")


def test_build_ontology_db_rebuild_keeps_previous_audit_records(paths) -> None:
    build(paths)
    corrupt(paths, _drop_names)
    build(paths)
    write_yaml(paths["instances"] / "10_core.yaml", core_doc())

    build(paths)

    assert [row["status"] for row in audit_rows(paths["audit"])] == ["ok", "rejected", "ok"]


def test_build_ontology_db_audit_db_is_separate_file_from_ontology_db(paths) -> None:
    build(paths)

    tables = {row[0] for row in query(paths["db"], "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "audit_log" not in tables
    assert paths["audit"].is_file()


def test_record_audit_with_profile_input_stores_only_object_ids_and_event(tmp_path) -> None:
    audit_path = tmp_path / "audit.db"

    record_audit(
        audit_path,
        actor="api",
        action="check_eligibility",
        schema_version="0.1-test",
        input={
            "age": 25,
            "income_band": "gt_50_le_150",
            "student_status": "on_leave",
            "question": "휴학생인데 신청할 수 있나요?",
            "thread_id": "thread-123",
            "report_date": "2026-06-12",
            "target_id": "SPD-RENT-01",
            "payment_id": "PAY-TRANSFER-01",
            "event": "employment",
        },
        result={"verdict": "prohibited"},
        citation_ids=["CIT-P07-01"],
        status="ok",
    )

    rows = audit_rows(audit_path)
    assert len(rows) == 1
    assert json.loads(rows[0]["input_json"]) == {
        "target_id": "SPD-RENT-01",
        "payment_id": "PAY-TRANSFER-01",
        "event": "employment",
    }
    for raw in ("휴학생", "thread-123", "gt_50_le_150", "on_leave", "2026-06-12"):
        assert raw not in rows[0]["input_json"]


def test_record_audit_with_all_fields_stores_actor_result_and_citations(tmp_path) -> None:
    audit_path = tmp_path / "audit.db"

    record_audit(
        audit_path,
        actor="agent",
        action="evaluate_spending",
        schema_version="0.1-test",
        input={"target_id": "SPD-RENT-01"},
        result={"verdict": "conditional"},
        citation_ids=["CIT-P13-01", "CIT-P14-01"],
        status="error",
        error="KeyError:handler_failed",
    )

    row = audit_rows(audit_path)[0]
    assert (row["actor"], row["action"], row["schema_version"], row["status"]) == (
        "agent",
        "evaluate_spending",
        "0.1-test",
        "error",
    )
    assert json.loads(row["result_json"]) == {"verdict": "conditional"}
    assert json.loads(row["citation_ids_json"]) == ["CIT-P13-01", "CIT-P14-01"]
    assert row["error"] == "KeyError:handler_failed"
    assert row["ts"]


def test_record_audit_without_error_stores_null_error(tmp_path) -> None:
    audit_path = tmp_path / "audit.db"

    record_audit(
        audit_path,
        actor="loader",
        action="build",
        schema_version=None,
        input={},
        result={},
        citation_ids=[],
        status="ok",
    )

    row = audit_rows(audit_path)[0]
    assert row["error"] is None
    assert row["schema_version"] is None


def test_record_audit_uses_wal_journal_mode(tmp_path) -> None:
    audit_path = tmp_path / "audit.db"

    record_audit(
        audit_path,
        actor="loader",
        action="build",
        schema_version="0.1-test",
        input={},
        result={},
        citation_ids=[],
        status="ok",
    )

    assert query(audit_path, "PRAGMA journal_mode")[0][0].lower() == "wal"


def test_record_audit_appends_without_deleting_existing_rows(tmp_path) -> None:
    audit_path = tmp_path / "audit.db"
    for status in ("ok", "rejected"):
        record_audit(
            audit_path,
            actor="loader",
            action="build",
            schema_version="0.1-test",
            input={},
            result={},
            citation_ids=[],
            status=status,
        )

    assert [row["status"] for row in audit_rows(audit_path)] == ["ok", "rejected"]


# --- 리뷰 반영: 실패 감사, 감사 입력 화이트리스트, 스키마 무결성, review_status 기본값, 중복 링크 ---


def test_build_ontology_db_with_write_failure_keeps_db_and_records_error_audit(paths, monkeypatch) -> None:
    import app.ontology.loader as loader

    good = build(paths)
    before = paths["db"].read_bytes()

    def boom(*args, **kwargs):
        raise RuntimeError("disk full: secret-input")

    monkeypatch.setattr(loader, "_write_db", boom)
    with pytest.raises(RuntimeError):
        build(paths)

    assert paths["db"].read_bytes() == before
    assert sorted(p.name for p in paths["db"].parent.iterdir()) == ["ontology.db"]
    rows = audit_rows(paths["audit"])
    assert [r["status"] for r in rows] == ["ok", "error"]
    assert rows[1]["error"] == "RuntimeError"
    assert good.ok is True


def test_build_ontology_db_with_broken_schema_records_error_audit(paths) -> None:
    paths["schema"].write_text("version: [unclosed", encoding="utf-8")

    with pytest.raises(Exception):
        build(paths)

    rows = audit_rows(paths["audit"])
    assert [r["status"] for r in rows] == ["error"]


def test_record_audit_with_free_text_key_or_event_drops_them(tmp_path) -> None:
    audit_path = tmp_path / "audit.db"

    record_audit(
        audit_path,
        actor="api",
        action="check_loss",
        schema_version="0.1-test",
        input={"25세 휴학생 소득 3000": "REQ-AGE-01", "event": "저는 25세 휴학생입니다", "object_id": "not an id"},
        result={},
        citation_ids=[],
        status="rejected",
    )

    assert json.loads(audit_rows(audit_path)[0]["input_json"]) == {}


@pytest.mark.parametrize("event", [["employment"], {"a": 1}, 3])
def test_record_audit_with_non_string_event_drops_it_without_error(tmp_path, event) -> None:
    audit_path = tmp_path / "audit.db"

    record_audit(audit_path, actor="api", action="check_loss", schema_version=None,
                 input={"event": event}, result={}, citation_ids=[], status="rejected")

    assert json.loads(audit_rows(audit_path)[0]["input_json"]) == {}


def test_build_ontology_db_with_audit_failure_still_raises_original_error(paths, monkeypatch) -> None:
    import app.ontology.loader as loader

    def boom(*args, **kwargs):
        raise RuntimeError("write failed")

    def audit_boom(*args, **kwargs):
        raise PermissionError("audit db locked")

    monkeypatch.setattr(loader, "_write_db", boom)
    monkeypatch.setattr(loader, "record_audit", audit_boom)

    with pytest.raises(RuntimeError, match="write failed"):
        build(paths)


def test_build_ontology_db_does_not_set_review_status_on_citations(paths) -> None:
    build(paths)

    assert {row[0] for row in query(paths["db"], "SELECT review_status FROM obj_citation")} == {None}


def test_build_ontology_db_with_missing_review_status_stores_draft(paths) -> None:
    corrupt(paths, lambda doc: obj(doc, "REQ-AGE-01").pop("review_status"))

    build(paths)

    assert query(paths["db"], "SELECT review_status FROM obj_requirement WHERE id = 'REQ-AGE-01'") == [("draft",)]


def test_build_ontology_db_with_duplicate_link_returns_rejected(paths) -> None:
    corrupt(paths, lambda doc: doc["links"].append(dict(doc["links"][0])))

    result = build(paths)

    assert result.ok is False
    assert "duplicate_link" in {v.code for v in result.errors}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda doc: doc["link_types"][0].update({"to": ["NoSuchType"]}),
        lambda doc: doc["object_types"][0]["properties"].append({"name": "id", "datatype": "string"}),
        lambda doc: doc["object_types"][0]["properties"].append({"name": "citations", "datatype": "list"}),
        lambda doc: doc["object_types"][0].update({"table": "meta_info"}),
        lambda doc: doc["object_types"][0].update({"table": "obj program; drop"}),
        lambda doc: doc["object_types"][0]["properties"].append({"name": "Bad-Name", "datatype": "string"}),
    ],
    ids=["unknown_link_target_type", "reserved_id", "reserved_citations", "reserved_table", "bad_table_name", "bad_property_name"],
)
def test_load_schema_with_integrity_violation_raises_schema_error(tmp_path, mutate) -> None:
    with pytest.raises(SchemaError):
        load_schema(_write_schema_variant(tmp_path, mutate))


def test_build_db_cli_paths_follow_env_without_openai_key(monkeypatch, tmp_path) -> None:
    from app.ontology import build_db

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("ONTOLOGY_DB_PATH", str(tmp_path / "x.db"))
    monkeypatch.setenv("ONTOLOGY_AUDIT_DB_PATH", str(tmp_path / "a.db"))

    assert build_db._paths() == (tmp_path / "x.db", tmp_path / "a.db")

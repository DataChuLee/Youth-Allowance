"""③ 범용 API의 FastAPI 라우터 테스트(/api/v1/ontology/...).

tmp_path에 테스트용 스키마·인스턴스를 빌드하고 app.dependency_overrides[get_layer]로 레이어를 주입한다.
SPEC 인수조건 "범용 API"·"개인정보"가 대상이다.
"""

import json
import sqlite3
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from app.core.config import BACKEND_DIR, get_settings
from app.main import app
from app.ontology.api import get_layer
from app.ontology.layer import OntologyLayer
from app.ontology.loader import build_ontology_db
from app.ontology.schema import load_schema
from app.ontology.validate import link_id

BASE = "/api/v1/ontology"
VERDICTS = ["allowed", "conditional", "prohibited", "unclear"]

# 테스트용 schema.yaml. 형식은 실제 backend/app/ontology/schema.yaml과 같다.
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
                {"name": "min_value", "datatype": "float"},
                {"name": "max_value", "datatype": "float"},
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
                {"name": "ocr_note", "datatype": "text", "public": False},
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
            "handler_key": "eligibility",
            "description": "신청 자격 판정",
            "input_schema": {
                "age": {"datatype": "int", "required": True, "min": 0, "max": 120},
                "income_band": {"datatype": "enum", "required": True, "allowed": ["le_50", "gt_50_le_150", "gt_150"]},
                "student_status": {"datatype": "enum", "allowed": ["none", "enrolled", "open_university"]},
            },
        },
        {
            "name": "evaluate_spending",
            "handler_key": "spending",
            "description": "지출 판정",
            "input_schema": {
                "target_id": {"datatype": "string", "required": True},
                "payment_id": {"datatype": "string"},
            },
        },
        {
            "name": "explain_exceptions",
            "handler_key": "exceptions",
            "description": "예외 사슬 설명(핸들러 미등록)",
            "input_schema": {"object_id": {"datatype": "string", "required": True}},
        },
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
            {"id": "REQ-RESIDENCE-01", "type": "Requirement", "names": ["거주지"], "kind": "residence", "citations": ["CIT-P07-01"]},
            {"id": "EXC-STUDENT-01", "type": "Exclusion", "names": ["재학생"], "order": 2, "citations": ["CIT-P07-01"]},
            {"id": "EXC-MILITARY-01", "type": "Exclusion", "names": ["군복무자"], "order": 4, "citations": ["CIT-P07-01"]},
            {"id": "EXP-OPENUNIV-01", "type": "Exception", "names": ["방송통신대"], "effect": "allow", "citations": ["CIT-P07-01"]},
            {"id": "SPD-RENT-01", "type": "SpendingCategory", "names": ["월세", "주거비"], "card_verdict": "prohibited", "citations": ["CIT-P13-01"]},
            {"id": "SPD-BOOK-01", "type": "SpendingCategory", "names": ["도서"], "card_verdict": "allowed", "citations": ["CIT-P13-01"]},
            {"id": "PAY-TRANSFER-01", "type": "PaymentMethod", "names": ["계좌이체"], "default_verdict": "prohibited", "citations": ["CIT-P13-01"]},
        ],
        "links": [
            {"type": "has_requirement", "from": "PRG-YOUTH-01", "to": "REQ-AGE-01"},
            {"type": "excludes", "from": "PRG-YOUTH-01", "to": "EXC-STUDENT-01"},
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


def write_yaml(path: Path, doc: dict) -> None:
    path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")


@pytest.fixture
def paths(tmp_path: Path) -> dict[str, Path]:
    instances = tmp_path / "instances"
    instances.mkdir()
    schema_path = tmp_path / "schema.yaml"
    write_yaml(schema_path, SCHEMA_DOC)
    write_yaml(instances / "00_citations.yaml", citation_doc())
    write_yaml(instances / "10_core.yaml", core_doc())
    db_path = tmp_path / "db" / "ontology.db"
    audit_path = tmp_path / "audit" / "audit.db"
    result = build_ontology_db(schema_path, instances, db_path, audit_path)
    assert result.ok, result.errors
    return {"schema": schema_path, "instances": instances, "db": db_path, "audit": audit_path}


def spending_handler(layer, payload: dict) -> dict:
    return {"verdict": "conditional", "citation_ids": ["CIT-P13-01"]}


def eligibility_handler(layer, payload: dict) -> dict:
    return {"verdict": "conditional", "object_ids": ["REQ-AGE-01"], "citation_ids": ["CIT-P07-01"]}


def failing_handler(layer, payload: dict) -> dict:
    raise RuntimeError(f"나이 {payload.get('age')} 처리 실패")


HANDLERS = {"spending": spending_handler, "eligibility": eligibility_handler}


@pytest.fixture
def override_layer():
    """레이어를 주입하는 함수를 돌려주고, 테스트가 끝나면 override를 지운다."""

    def install(layer_factory) -> TestClient:
        app.dependency_overrides[get_layer] = layer_factory
        return TestClient(app)

    yield install
    app.dependency_overrides.pop(get_layer, None)


@pytest.fixture
def client(paths, override_layer) -> TestClient:
    layer = OntologyLayer(paths["db"], paths["audit"], handlers=HANDLERS)
    return override_layer(lambda: layer)


@pytest.fixture
def settings_env(monkeypatch):
    """ONTOLOGY_DB_PATH 등을 바꾸고 get_settings 캐시를 비운다(끝나면 다시 비운다)."""

    def clear() -> None:
        get_settings.cache_clear()
        cache_clear = getattr(get_layer, "cache_clear", None)
        if cache_clear:
            cache_clear()

    def apply(db_path: Path, audit_path: Path) -> None:
        monkeypatch.setenv("ONTOLOGY_DB_PATH", str(db_path))
        monkeypatch.setenv("ONTOLOGY_AUDIT_DB_PATH", str(audit_path))
        clear()

    yield apply
    clear()


def action_audit_rows(audit_path: Path) -> list[dict]:
    if not audit_path.exists():
        return []
    conn = sqlite3.connect(audit_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM audit_log WHERE actor != 'loader' ORDER BY id")]
    finally:
        conn.close()


def ids(objects: list[dict]) -> set[str]:
    return {o["id"] for o in objects}


# --- GET /types ---


def test_get_types_returns_same_counts_as_fixture_schema(client) -> None:
    response = client.get(f"{BASE}/types")

    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "0.1-test"
    assert len(body["object_types"]) == len(SCHEMA_DOC["object_types"])
    assert len(body["link_types"]) == len(SCHEMA_DOC["link_types"])
    assert len(body["action_types"]) == len(SCHEMA_DOC["action_types"])


def test_get_types_response_omits_table_name(client) -> None:
    response = client.get(f"{BASE}/types")

    assert "table_name" not in response.text
    assert "obj_requirement" not in response.text


# --- GET /objects/{type} ---


def test_get_objects_by_id_returns_properties_and_citation_pages(client) -> None:
    response = client.get(f"{BASE}/objects/Requirement", params={"id": "REQ-AGE-01"})

    assert response.status_code == 200
    assert response.json() == [{
        "id": "REQ-AGE-01",
        "type": "Requirement",
        "names": ["나이", "연령"],
        "kind": "age",
        "min_value": 19,
        "max_value": 34,
        "review_status": "reviewed",
        "citations": [{"id": "CIT-P07-01", "page": 7, "quote": "만 19~34세"}],
    }]


def test_get_objects_by_id_returns_citation_page_and_quote(client) -> None:
    response = client.get(f"{BASE}/objects/Requirement", params={"id": "REQ-AGE-01"})

    assert response.json()[0]["citations"] == [{"id": "CIT-P07-01", "page": 7, "quote": "만 19~34세"}]


def test_get_objects_follow_reverse_exception_of_includes_exception(client) -> None:
    response = client.get(f"{BASE}/objects/Exclusion", params={"id": "EXC-STUDENT-01", "follow": "^exception_of"})

    assert response.status_code == 200
    entries = response.json()[0]["links"]["^exception_of"]
    assert [e["object"]["id"] for e in entries] == ["EXP-OPENUNIV-01"]
    assert entries[0]["link_id"] == link_id("exception_of", "EXP-OPENUNIV-01", "EXC-STUDENT-01")


def test_get_objects_follow_forward_exception_of_includes_exclusion(client) -> None:
    response = client.get(f"{BASE}/objects/Exception", params={"id": "EXP-OPENUNIV-01", "follow": "exception_of"})

    assert response.status_code == 200
    entries = response.json()[0]["links"]["exception_of"]
    assert [e["object"]["id"] for e in entries] == ["EXC-STUDENT-01"]


def test_get_objects_follow_link_with_props_returns_props(client) -> None:
    response = client.get(f"{BASE}/objects/SpendingCategory", params={"id": "SPD-RENT-01", "follow": "payment_rule"})

    entry = response.json()[0]["links"]["payment_rule"][0]
    assert entry["props"] == {"verdict": "conditional", "condition": "증빙 3종 제출"}
    assert entry["object"]["id"] == "PAY-TRANSFER-01"


def test_get_objects_with_depth_three_returns_200(client) -> None:
    response = client.get(f"{BASE}/objects/Exclusion", params={"id": "EXC-STUDENT-01", "follow": "^exception_of", "depth": 3})

    assert response.status_code == 200


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"card_verdict": "allowed"}, {"SPD-BOOK-01"}),
        ({"names": "월세"}, {"SPD-RENT-01"}),
        ({"card_verdict": "unclear"}, set()),
    ],
)
def test_get_objects_with_property_filter_returns_matching_objects(client, params, expected) -> None:
    response = client.get(f"{BASE}/objects/SpendingCategory", params=params)

    assert response.status_code == 200
    assert ids(response.json()) == expected


def test_get_objects_with_int_filter_returns_matching_exclusion(client) -> None:
    response = client.get(f"{BASE}/objects/Exclusion", params={"order": "2"})

    assert response.status_code == 200
    assert ids(response.json()) == {"EXC-STUDENT-01"}


def test_get_objects_without_params_returns_all_instances(client) -> None:
    response = client.get(f"{BASE}/objects/Requirement")

    assert response.status_code == 200
    assert ids(response.json()) == {"REQ-AGE-01", "REQ-RESIDENCE-01"}


def test_get_objects_with_unknown_type_returns_404(client) -> None:
    response = client.get(f"{BASE}/objects/Nope")

    assert response.status_code == 404
    assert response.json()["code"] == "ontology_not_found"


def test_get_objects_with_unknown_id_returns_404(client) -> None:
    response = client.get(f"{BASE}/objects/Requirement", params={"id": "REQ-NONE-01"})

    assert response.status_code == 404
    assert response.json()["code"] == "ontology_not_found"


def test_get_objects_with_unknown_filter_property_returns_422(client) -> None:
    response = client.get(f"{BASE}/objects/Requirement", params={"color": "red"})

    assert response.status_code == 422
    assert response.json()["code"] == "ontology_invalid_request"


@pytest.mark.parametrize("follow", ["nope", "^nope"])
def test_get_objects_with_unknown_link_returns_422(client, follow) -> None:
    response = client.get(f"{BASE}/objects/Exclusion", params={"id": "EXC-STUDENT-01", "follow": follow})

    assert response.status_code == 422
    assert response.json()["code"] == "ontology_invalid_request"


@pytest.mark.parametrize("depth", ["4", "0"])
def test_get_objects_with_depth_out_of_range_returns_422(client, depth) -> None:
    response = client.get(f"{BASE}/objects/Exclusion", params={"id": "EXC-STUDENT-01", "follow": "^exception_of", "depth": depth})

    assert response.status_code == 422
    assert response.json()["code"] == "ontology_invalid_request"


def test_get_objects_with_non_integer_depth_returns_422(client) -> None:
    response = client.get(f"{BASE}/objects/Exclusion", params={"id": "EXC-STUDENT-01", "follow": "^exception_of", "depth": "abc"})

    assert response.status_code == 422


# --- SQL 주입 ---


def test_get_objects_with_sql_in_filter_key_returns_422_and_keeps_tables(paths, client) -> None:
    response = client.get(f"{BASE}/objects/Requirement", params={"kind; DROP TABLE x": "1"})

    assert response.status_code == 422
    conn = sqlite3.connect(paths["db"])
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"obj_requirement", "meta_object_type", "link_instance"} <= tables
        assert conn.execute("SELECT COUNT(*) FROM obj_requirement").fetchone() == (2,)
    finally:
        conn.close()


def test_get_objects_with_sql_in_filter_value_returns_empty_and_keeps_tables(paths, client) -> None:
    response = client.get(f"{BASE}/objects/Requirement", params={"kind": "' OR 1=1 --"})

    assert response.status_code == 200
    assert response.json() == []
    conn = sqlite3.connect(paths["db"])
    try:
        assert conn.execute("SELECT COUNT(*) FROM obj_requirement").fetchone() == (2,)
    finally:
        conn.close()


def test_get_objects_with_sql_in_id_returns_404(client) -> None:
    response = client.get(f"{BASE}/objects/Requirement", params={"id": "' OR 1=1 --"})

    assert response.status_code == 404


def test_get_objects_with_sql_in_type_returns_404(client) -> None:
    response = client.get(f"{BASE}/objects/obj_requirement; DROP TABLE obj_requirement")

    assert response.status_code == 404


# --- 타입 추가 후 재빌드 ---


def test_rebuilt_schema_with_added_type_is_served_without_router_change(paths, override_layer) -> None:
    schema = json.loads(json.dumps(SCHEMA_DOC))
    schema["id_pattern"] = r"^(PRG|REQ|EXC|EXP|SPD|PAY|CIT|ORG)-[A-Z0-9]+(-[A-Z0-9]+)*-\d{2}$"
    schema["object_types"].append({
        "name": "Contact",
        "prefix": "ORG",
        "table": "obj_contact",
        "label_ko": "문의처",
        "properties": [{"name": "phone", "datatype": "string"}],
    })
    write_yaml(paths["schema"], schema)
    write_yaml(paths["instances"] / "20_contact.yaml", {
        "objects": [{"id": "ORG-CALL-01", "type": "Contact", "names": ["콜센터"], "phone": "02-0000-0000", "citations": ["CIT-P07-01"]}],
        "links": [],
    })
    result = build_ontology_db(paths["schema"], paths["instances"], paths["db"], paths["audit"])
    assert result.ok, result.errors
    client = override_layer(lambda: OntologyLayer(paths["db"], paths["audit"]))

    types = client.get(f"{BASE}/types").json()
    objects = client.get(f"{BASE}/objects/Contact", params={"id": "ORG-CALL-01"})

    assert "Contact" in {t["name"] for t in types["object_types"]}
    assert objects.status_code == 200
    assert objects.json()[0]["phone"] == "02-0000-0000"
    filtered = client.get(f"{BASE}/objects/Contact", params={"phone": "02-0000-0000"})
    assert ids(filtered.json()) == {"ORG-CALL-01"}


# --- POST /actions/{action} ---


def test_post_action_with_valid_input_returns_200_and_records_ok(paths, client) -> None:
    response = client.post(f"{BASE}/actions/evaluate_spending", json={"target_id": "SPD-RENT-01", "payment_id": "PAY-TRANSFER-01"})

    assert response.status_code == 200
    assert response.json() == {"action": "evaluate_spending", "result": {"verdict": "conditional", "citation_ids": ["CIT-P13-01"]}}
    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    assert rows[0]["status"] == "ok"
    assert rows[0]["actor"] == "api"
    assert json.loads(rows[0]["citation_ids_json"]) == ["CIT-P13-01"]


def test_post_unknown_action_returns_404_without_audit(paths, client) -> None:
    response = client.post(f"{BASE}/actions/delete_everything", json={"target_id": "SPD-RENT-01"})

    assert response.status_code == 404
    assert response.json()["code"] == "ontology_not_found"
    assert action_audit_rows(paths["audit"]) == []


def test_post_action_with_invalid_input_returns_422_and_records_rejected(paths, client) -> None:
    response = client.post(f"{BASE}/actions/evaluate_spending", json={})

    assert response.status_code == 422
    assert response.json()["code"] == "ontology_invalid_request"
    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    assert rows[0]["status"] == "rejected"


def test_post_action_with_non_object_body_returns_422_without_ok_audit(paths, client) -> None:
    response = client.post(f"{BASE}/actions/evaluate_spending", json=["SPD-RENT-01"])

    assert response.status_code == 422
    assert all(r["status"] != "ok" for r in action_audit_rows(paths["audit"]))


def test_post_action_with_handler_exception_returns_500_and_records_error(paths, override_layer) -> None:
    client = override_layer(lambda: OntologyLayer(paths["db"], paths["audit"], handlers={"eligibility": failing_handler}))

    response = client.post(f"{BASE}/actions/check_eligibility", json={"age": 27, "income_band": "le_50"})

    assert response.status_code == 500
    assert response.json()["code"] == "ontology_handler_error"
    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert rows[0]["error"] == "RuntimeError"
    assert "27" not in rows[0]["error"]
    assert "le_50" not in rows[0]["error"]


def test_post_action_with_unregistered_handler_returns_501_and_records_error(paths, client) -> None:
    response = client.post(f"{BASE}/actions/explain_exceptions", json={"object_id": "EXC-STUDENT-01"})

    assert response.status_code == 501
    assert response.json()["code"] == "ontology_not_implemented"
    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert rows[0]["error"] == "HandlerNotImplemented"


# --- 개인정보 ---


def test_post_check_eligibility_audit_omits_profile_values(paths, client) -> None:
    response = client.post(
        f"{BASE}/actions/check_eligibility",
        json={"age": 27, "income_band": "gt_50_le_150", "student_status": "enrolled"},
    )

    assert response.status_code == 200
    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    row = rows[0]
    assert row["actor"] == "api"
    assert row["action"] == "check_eligibility"
    assert row["schema_version"] == "0.1-test"
    assert json.loads(row["citation_ids_json"]) == ["CIT-P07-01"]
    stored = " ".join(str(row[k] or "") for k in ("input_json", "result_json", "citation_ids_json", "error"))
    for value in ("27", "gt_50_le_150", "enrolled", "income_band", "student_status", "\"age\""):
        assert value not in stored


def test_post_check_eligibility_with_question_and_thread_id_does_not_store_them(paths, client) -> None:
    response = client.post(
        f"{BASE}/actions/check_eligibility",
        json={"age": 27, "income_band": "le_50", "question": "27살 받을 수 있나요?", "thread_id": "thread-secret-123"},
    )

    assert response.status_code == 422
    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    assert rows[0]["status"] == "rejected"
    stored = " ".join(str(v or "") for v in rows[0].values())
    for value in ("27살", "thread-secret-123", "question", "thread_id", "le_50"):
        assert value not in stored


# --- DB 없음·get_layer ---


def test_get_types_with_missing_db_returns_503(tmp_path, override_layer) -> None:
    client = override_layer(lambda: OntologyLayer(tmp_path / "missing.db", tmp_path / "audit.db"))

    response = client.get(f"{BASE}/types")

    assert response.status_code == 503
    assert response.json()["code"] == "ontology_unavailable"


def test_default_get_layer_with_missing_db_path_returns_503(tmp_path, settings_env) -> None:
    settings_env(tmp_path / "missing.db", tmp_path / "audit.db")
    app.dependency_overrides.pop(get_layer, None)

    response = TestClient(app).get(f"{BASE}/types")

    assert response.status_code == 503
    assert response.json()["code"] == "ontology_unavailable"


def test_default_get_layer_uses_settings_db_paths(paths, settings_env) -> None:
    settings_env(paths["db"], paths["audit"])

    layer = get_layer()

    assert isinstance(layer, OntologyLayer)
    assert len(layer.list_types()["object_types"]) == len(SCHEMA_DOC["object_types"])


def test_default_handlers_cover_every_action_handler_key() -> None:
    from app.ontology.api import default_handlers

    keys = {a.handler_key for a in load_schema(BACKEND_DIR / "app" / "ontology" / "schema.yaml").action_types}

    assert keys <= set(default_handlers())


# --- /health ---


def test_health_with_missing_ontology_db_reports_missing(tmp_path, settings_env) -> None:
    settings_env(tmp_path / "missing.db", tmp_path / "audit.db")

    body = TestClient(app).get("/health").json()

    assert body["dependencies"]["ontology_db"] == "missing"
    assert "faiss_index" in body["dependencies"]
    assert "redis_cache" in body["dependencies"]


def test_health_with_built_ontology_db_reports_ok(paths, settings_env) -> None:
    settings_env(paths["db"], paths["audit"])

    body = TestClient(app).get("/health").json()

    assert body["dependencies"]["ontology_db"] == "ok"


# --- 실제 저장소 데이터 스모크 ---


@pytest.fixture
def real_client(tmp_path, override_layer) -> TestClient:
    schema_path = BACKEND_DIR / "app" / "ontology" / "schema.yaml"
    instances_dir = BACKEND_DIR / "app" / "ontology" / "instances"
    result = build_ontology_db(schema_path, instances_dir, tmp_path / "ontology.db", tmp_path / "audit.db")
    assert result.ok, result.errors
    layer = OntologyLayer(tmp_path / "ontology.db", tmp_path / "audit.db")
    return override_layer(lambda: layer)


def test_real_data_get_types_matches_schema_yaml_counts(real_client) -> None:
    schema = load_schema(BACKEND_DIR / "app" / "ontology" / "schema.yaml")

    body = real_client.get(f"{BASE}/types").json()

    assert len(body["object_types"]) == len(schema.object_types)
    assert len(body["link_types"]) == len(schema.link_types)
    assert len(body["action_types"]) == len(schema.action_types)
    assert "table_name" not in json.dumps(body)


def test_real_data_exclusion_student_reverse_follow_includes_open_university(real_client) -> None:
    response = real_client.get(f"{BASE}/objects/Exclusion", params={"id": "EXC-STUDENT-01", "follow": "^exception_of"})

    assert response.status_code == 200
    assert "EXP-OPENUNIV-01" in {e["object"]["id"] for e in response.json()[0]["links"]["^exception_of"]}


# --- ④ 판정 핸들러 엔드투엔드(실제 데이터) ---


@pytest.fixture
def real_handler_client(tmp_path, override_layer) -> TestClient:
    from app.ontology.handlers import HANDLERS as REAL_HANDLERS

    schema_path = BACKEND_DIR / "app" / "ontology" / "schema.yaml"
    instances_dir = BACKEND_DIR / "app" / "ontology" / "instances"
    result = build_ontology_db(schema_path, instances_dir, tmp_path / "ontology.db", tmp_path / "audit.db")
    assert result.ok, result.errors
    layer = OntologyLayer(tmp_path / "ontology.db", tmp_path / "audit.db", handlers=REAL_HANDLERS)
    return override_layer(lambda: layer)


def test_real_data_post_check_loss_employment_returns_200_lost(real_handler_client) -> None:
    response = real_handler_client.post(f"{BASE}/actions/check_loss", json={"event": "employment"})

    assert response.status_code == 200
    body = response.json()["result"]
    assert body["status"] == "lost"
    assert body["bonus_eligible"] is True


def test_real_data_post_evaluate_spending_unknown_target_returns_404(real_handler_client, tmp_path) -> None:
    response = real_handler_client.post(
        f"{BASE}/actions/evaluate_spending", json={"target_id": "SPD-NOTEXIST-01", "payment_id": "PAY-CARD-01"}
    )

    assert response.status_code == 404
    assert response.json()["code"] == "ontology_not_found"
    assert [r["status"] for r in action_audit_rows(tmp_path / "audit.db")] == ["rejected"]


def test_real_data_post_evaluate_spending_program_target_returns_422(real_handler_client, tmp_path) -> None:
    response = real_handler_client.post(f"{BASE}/actions/evaluate_spending", json={"target_id": "PRG-YOUTH-01"})

    assert response.status_code == 422
    assert [r["status"] for r in action_audit_rows(tmp_path / "audit.db")] == ["rejected"]

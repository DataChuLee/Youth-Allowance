"""OntologyLayer(③ 범용 API의 서비스 계층) 테스트.

tmp_path에 작은 테스트용 스키마·인스턴스 YAML을 쓰고 loader로 DB를 빌드한 뒤 레이어를 검증한다.
SPEC 인수조건 "범용 API"·"개인정보"가 대상이다. 판정 핸들러(④)는 가짜 핸들러로 대신한다.
"""

import json
import sqlite3
from pathlib import Path

import pytest
import yaml

from app.core.config import BACKEND_DIR
from app.ontology.errors import (
    OntologyHandlerError,
    OntologyInvalidError,
    OntologyNotFoundError,
    OntologyNotImplementedError,
    OntologyUnavailableError,
)
from app.ontology.layer import OntologyLayer
from app.ontology.loader import build_ontology_db
from app.ontology.schema import load_schema
from app.ontology.validate import link_id

VERDICTS = ["allowed", "conditional", "prohibited", "unclear"]

# 테스트용 schema.yaml. 형식은 실제 backend/app/ontology/schema.yaml과 같다.
# exception_of는 예외의 예외(depth 확인용)를 위해 Exception도 to에 둔다.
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
            "properties": [
                {"name": "monthly_amount", "datatype": "int", "min": 0},
                {"name": "lifetime_once", "datatype": "bool"},
            ],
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
                {"name": "unit", "datatype": "string"},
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
        {"name": "exception_of", "from": ["Exception"], "to": ["Requirement", "Exclusion", "Exception"]},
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
                "residence_seoul": {"datatype": "bool"},
                "income_band": {"datatype": "enum", "required": True, "allowed": ["le_50", "gt_50_le_150", "gt_150"]},
                "student_status": {"datatype": "enum", "allowed": ["none", "enrolled", "open_university"]},
                "flags": {"datatype": "list", "allowed": ["insured_worker", "military"]},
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
            "name": "find_round",
            "handler_key": "round",
            "description": "날짜로 회차 조회",
            "input_schema": {
                "date": {"datatype": "date", "required": True, "min_date": "2026-04-01", "max_date": "2026-10-31"},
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
            {"id": "CIT-P07-01", "type": "Citation", "page": 7, "quote": "만 19~34세", "ocr_note": "표 안 문장"},
            {"id": "CIT-P13-01", "type": "Citation", "page": 13, "quote": "현금 사용(계좌이체)은"},
        ],
        "links": [],
    }


def core_doc() -> dict:
    return {
        "objects": [
            {"id": "PRG-YOUTH-01", "type": "Program", "names": ["청년수당"], "monthly_amount": 500000, "lifetime_once": True, "citations": ["CIT-P07-01"]},
            {
                "id": "REQ-AGE-01",
                "type": "Requirement",
                "names": ["나이", "연령"],
                "kind": "age",
                "min_value": 19,
                "max_value": 34,
                "unit": "만 나이",
                "review_status": "reviewed",
                "citations": ["CIT-P07-01"],
            },
            {"id": "REQ-RESIDENCE-01", "type": "Requirement", "names": ["거주지"], "kind": "residence", "citations": ["CIT-P07-01"]},
            {"id": "EXC-STUDENT-01", "type": "Exclusion", "names": ["재학생"], "order": 2, "citations": ["CIT-P07-01"]},
            {"id": "EXC-MILITARY-01", "type": "Exclusion", "names": ["군복무자"], "order": 4, "citations": ["CIT-P07-01"]},
            {"id": "EXP-OPENUNIV-01", "type": "Exception", "names": ["방송통신대"], "effect": "allow", "citations": ["CIT-P07-01"]},
            {"id": "EXP-CREDITBANK-01", "type": "Exception", "names": ["학점은행제 단서"], "effect": "allow_if", "citations": ["CIT-P07-01"]},
            {"id": "SPD-RENT-01", "type": "SpendingCategory", "names": ["월세", "주거비"], "card_verdict": "prohibited", "citations": ["CIT-P13-01"]},
            {"id": "SPD-BOOK-01", "type": "SpendingCategory", "names": ["도서"], "card_verdict": "allowed", "citations": ["CIT-P13-01"]},
            {"id": "PAY-TRANSFER-01", "type": "PaymentMethod", "names": ["계좌이체"], "default_verdict": "prohibited", "citations": ["CIT-P13-01"]},
        ],
        "links": [
            {"type": "has_requirement", "from": "PRG-YOUTH-01", "to": "REQ-AGE-01"},
            {"type": "has_requirement", "from": "PRG-YOUTH-01", "to": "REQ-RESIDENCE-01"},
            {"type": "excludes", "from": "PRG-YOUTH-01", "to": "EXC-STUDENT-01"},
            {"type": "excludes", "from": "PRG-YOUTH-01", "to": "EXC-MILITARY-01"},
            {"type": "exception_of", "from": "EXP-OPENUNIV-01", "to": "EXC-STUDENT-01", "citations": ["CIT-P07-01"]},
            {"type": "exception_of", "from": "EXP-CREDITBANK-01", "to": "EXP-OPENUNIV-01"},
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
    return {"verdict": "conditional", "target_id": payload["target_id"], "citation_ids": ["CIT-P13-01"]}


def eligibility_handler(layer, payload: dict) -> dict:
    # 입력값(나이·소득·학적)을 결과에 되돌려 주지 않는다. 판정과 객체 ID·근거만 낸다.
    return {"verdict": "conditional", "object_ids": ["REQ-AGE-01", "EXP-OPENUNIV-01"], "citation_ids": ["CIT-P07-01"]}


def round_handler(layer, payload: dict) -> dict:
    return {"round_no": 1}


def failing_handler(layer, payload: dict) -> dict:
    raise ValueError(f"나이 {payload.get('age')} 소득 {payload.get('income_band')} 처리 실패")


@pytest.fixture
def layer(paths) -> OntologyLayer:
    return OntologyLayer(
        paths["db"],
        paths["audit"],
        handlers={"spending": spending_handler, "eligibility": eligibility_handler, "round": round_handler},
    )


def action_audit_rows(audit_path: Path) -> list[dict]:
    """loader 빌드 기록을 뺀 감사기록(액션 실행 기록)."""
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


VALID_ELIGIBILITY = {
    "age": 27,
    "residence_seoul": True,
    "income_band": "gt_50_le_150",
    "student_status": "enrolled",
    "flags": ["military"],
}


# --- 생성 ---


# DB 파일이 없을 때 생성 시점에 막든 첫 조회에서 막든 OntologyUnavailableError여야 한다.


def test_layer_with_missing_db_raises_unavailable(tmp_path) -> None:
    missing = tmp_path / "nope" / "ontology.db"

    with pytest.raises(OntologyUnavailableError):
        OntologyLayer(missing, tmp_path / "audit.db").list_types()


def test_layer_with_missing_db_get_objects_raises_unavailable(tmp_path) -> None:
    with pytest.raises(OntologyUnavailableError):
        OntologyLayer(tmp_path / "ontology.db", tmp_path / "audit.db").get_objects("Requirement")


def test_layer_with_missing_db_does_not_create_db_file(tmp_path) -> None:
    missing = tmp_path / "ontology.db"

    with pytest.raises(OntologyUnavailableError):
        OntologyLayer(missing, tmp_path / "audit.db").list_types()

    assert not missing.exists()


def test_ontology_errors_have_codes_and_status_codes() -> None:
    from app.core.errors import AppError

    expected = [
        (OntologyNotFoundError, "ontology_not_found", 404),
        (OntologyInvalidError, "ontology_invalid_request", 422),
        (OntologyUnavailableError, "ontology_unavailable", 503),
        (OntologyHandlerError, "ontology_handler_error", 500),
        (OntologyNotImplementedError, "ontology_not_implemented", 501),
    ]
    for cls, code, status in expected:
        assert issubclass(cls, AppError)
        assert cls.error_code == code
        assert cls.status_code == status


# --- list_types ---


def test_list_types_with_fixture_schema_returns_same_counts_as_schema(layer) -> None:
    types = layer.list_types()

    assert types["schema_version"] == "0.1-test"
    assert len(types["object_types"]) == len(SCHEMA_DOC["object_types"])
    assert len(types["link_types"]) == len(SCHEMA_DOC["link_types"])
    assert len(types["action_types"]) == len(SCHEMA_DOC["action_types"])


def test_list_types_with_fixture_schema_omits_table_name(layer) -> None:
    types = layer.list_types()

    dumped = json.dumps(types, ensure_ascii=False)
    assert "table_name" not in dumped
    assert "obj_requirement" not in dumped


def test_list_types_with_fixture_schema_returns_object_type_properties(layer) -> None:
    types = layer.list_types()

    requirement = next(t for t in types["object_types"] if t["name"] == "Requirement")
    assert requirement["label_ko"] == "자격 요건"
    assert requirement["prefix"] == "REQ"
    props = {p["name"]: p for p in requirement["properties"]}
    assert {"names", "review_status", "kind", "min_value"} <= set(props)
    assert props["kind"]["datatype"] == "enum"
    assert props["kind"]["required"] is True
    assert props["kind"]["allowed"] == ["age", "residence", "income", "employment", "education"]
    exclusion = next(t for t in types["object_types"] if t["name"] == "Exclusion")
    order = next(p for p in exclusion["properties"] if p["name"] == "order")
    assert order["min"] == 1
    assert order["max"] == 9


def test_list_types_with_fixture_schema_returns_link_and_action_definitions(layer) -> None:
    types = layer.list_types()

    exception_of = next(t for t in types["link_types"] if t["name"] == "exception_of")
    assert exception_of["from_types"] == ["Exception"]
    assert exception_of["to_types"] == ["Requirement", "Exclusion", "Exception"]
    payment_rule = next(t for t in types["link_types"] if t["name"] == "payment_rule")
    assert {p["name"] for p in payment_rule["properties"]} == {"verdict", "condition"}
    find_round = next(a for a in types["action_types"] if a["name"] == "find_round")
    assert find_round["description"] == "날짜로 회차 조회"
    assert find_round["input_schema"]["date"]["min_date"] == "2026-04-01"


def test_list_types_after_schema_yaml_removed_still_reads_metadata_from_db(paths, layer) -> None:
    paths["schema"].unlink()

    types = OntologyLayer(paths["db"], paths["audit"]).list_types()

    assert len(types["object_types"]) == 7


# --- get_objects: 기본 조회 ---


def test_get_objects_with_id_returns_properties_and_citation_pages(layer) -> None:
    objects = layer.get_objects("Requirement", object_id="REQ-AGE-01")

    assert objects == [{
        "id": "REQ-AGE-01",
        "type": "Requirement",
        "names": ["나이", "연령"],
        "kind": "age",
        "min_value": 19,
        "max_value": 34,
        "unit": "만 나이",
        "review_status": "reviewed",
        "citations": [{"id": "CIT-P07-01", "page": 7, "quote": "만 19~34세"}],
    }]


def test_get_objects_with_id_returns_citation_quote(layer) -> None:
    objects = layer.get_objects("Requirement", object_id="REQ-AGE-01")

    assert objects[0]["citations"][0] == {"id": "CIT-P07-01", "page": 7, "quote": "만 19~34세"}
    assert "표 안 문장" not in json.dumps(objects, ensure_ascii=False)  # 비공개 속성은 근거 목록에도 없다


def test_get_objects_with_unset_property_omits_none_values(layer) -> None:
    obj = layer.get_objects("Requirement", object_id="REQ-RESIDENCE-01")[0]

    assert "min_value" not in obj
    assert "aliases" not in obj
    assert "note" not in obj
    assert obj["review_status"] == "draft"  # 적지 않으면 loader가 draft로 채운다


def test_get_objects_with_bool_and_int_properties_returns_typed_values(layer) -> None:
    program = layer.get_objects("Program", object_id="PRG-YOUTH-01")[0]

    assert program["monthly_amount"] == 500000
    assert program["lifetime_once"] is True


def test_get_objects_without_id_returns_all_instances_of_type(layer) -> None:
    objects = layer.get_objects("Requirement")

    assert ids(objects) == {"REQ-AGE-01", "REQ-RESIDENCE-01"}
    assert all(o["type"] == "Requirement" for o in objects)


def test_get_objects_with_unknown_type_raises_not_found(layer) -> None:
    with pytest.raises(OntologyNotFoundError):
        layer.get_objects("Nope")


def test_get_objects_with_wrong_case_type_raises_not_found(layer) -> None:
    with pytest.raises(OntologyNotFoundError):
        layer.get_objects("requirement")


def test_get_objects_with_unknown_id_raises_not_found(layer) -> None:
    with pytest.raises(OntologyNotFoundError):
        layer.get_objects("Requirement", object_id="REQ-NONE-01")


def test_get_objects_with_id_of_other_type_raises_not_found(layer) -> None:
    with pytest.raises(OntologyNotFoundError):
        layer.get_objects("Requirement", object_id="EXC-STUDENT-01")


# --- get_objects: 속성 필터 ---


def test_get_objects_with_enum_filter_returns_matching_objects(layer) -> None:
    objects = layer.get_objects("SpendingCategory", filters={"card_verdict": "allowed"})

    assert ids(objects) == {"SPD-BOOK-01"}


def test_get_objects_with_int_filter_converts_string_and_matches(layer) -> None:
    objects = layer.get_objects("Exclusion", filters={"order": "2"})

    assert ids(objects) == {"EXC-STUDENT-01"}


def test_get_objects_with_float_filter_converts_string_and_matches(layer) -> None:
    objects = layer.get_objects("Requirement", filters={"min_value": "19"})

    assert ids(objects) == {"REQ-AGE-01"}


def test_get_objects_with_bool_filter_converts_string_and_matches(layer) -> None:
    assert ids(layer.get_objects("Program", filters={"lifetime_once": "true"})) == {"PRG-YOUTH-01"}
    assert layer.get_objects("Program", filters={"lifetime_once": "false"}) == []


def test_get_objects_with_list_filter_matches_member_of_list(layer) -> None:
    assert ids(layer.get_objects("SpendingCategory", filters={"names": "월세"})) == {"SPD-RENT-01"}
    assert ids(layer.get_objects("SpendingCategory", filters={"names": "주거비"})) == {"SPD-RENT-01"}


def test_get_objects_with_list_filter_partial_value_returns_empty(layer) -> None:
    assert layer.get_objects("SpendingCategory", filters={"names": "월"}) == []


def test_get_objects_with_multiple_filters_returns_objects_matching_all(layer) -> None:
    assert ids(layer.get_objects("Requirement", filters={"kind": "age", "min_value": "19"})) == {"REQ-AGE-01"}
    assert layer.get_objects("Requirement", filters={"kind": "residence", "min_value": "19"}) == []


def test_get_objects_with_filter_matching_nothing_returns_empty_list(layer) -> None:
    assert layer.get_objects("SpendingCategory", filters={"card_verdict": "unclear"}) == []


def test_get_objects_with_unknown_filter_property_raises_invalid(layer) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.get_objects("Requirement", filters={"color": "red"})


def test_get_objects_with_property_of_other_type_raises_invalid(layer) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.get_objects("Requirement", filters={"card_verdict": "allowed"})


def test_get_objects_with_unconvertible_int_filter_raises_invalid(layer) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.get_objects("Exclusion", filters={"order": "abc"})


def test_get_objects_with_sql_in_filter_key_raises_invalid_and_keeps_tables(paths, layer) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.get_objects("Requirement", filters={"kind; DROP TABLE obj_requirement": "1"})

    conn = sqlite3.connect(paths["db"])
    try:
        assert conn.execute("SELECT COUNT(*) FROM obj_requirement").fetchone() == (2,)
    finally:
        conn.close()


def test_get_objects_with_sql_in_filter_value_returns_empty(paths, layer) -> None:
    assert layer.get_objects("Requirement", filters={"kind": "' OR 1=1 --"}) == []
    assert layer.get_objects("Requirement", filters={"unit": "x' OR '1'='1"}) == []

    conn = sqlite3.connect(paths["db"])
    try:
        assert conn.execute("SELECT COUNT(*) FROM obj_requirement").fetchone() == (2,)
    finally:
        conn.close()


def test_get_objects_with_sql_in_object_id_raises_not_found(layer) -> None:
    with pytest.raises(OntologyNotFoundError):
        layer.get_objects("Requirement", object_id="' OR 1=1 --")


# --- get_objects: follow·depth ---


def test_get_objects_follow_reverse_link_returns_source_objects(layer) -> None:
    obj = layer.get_objects("Exclusion", object_id="EXC-STUDENT-01", follow="^exception_of")[0]

    entries = obj["links"]["^exception_of"]
    assert [e["object"]["id"] for e in entries] == ["EXP-OPENUNIV-01"]
    assert entries[0]["link_id"] == link_id("exception_of", "EXP-OPENUNIV-01", "EXC-STUDENT-01")
    assert entries[0]["props"] == {}
    assert entries[0]["object"]["type"] == "Exception"
    assert entries[0]["object"]["effect"] == "allow"
    assert entries[0]["object"]["citations"] == [{"id": "CIT-P07-01", "page": 7, "quote": "만 19~34세"}]


def test_get_objects_follow_forward_link_returns_target_objects(layer) -> None:
    obj = layer.get_objects("Exception", object_id="EXP-OPENUNIV-01", follow="exception_of")[0]

    entries = obj["links"]["exception_of"]
    assert [e["object"]["id"] for e in entries] == ["EXC-STUDENT-01"]
    assert entries[0]["link_id"] == link_id("exception_of", "EXP-OPENUNIV-01", "EXC-STUDENT-01")


def test_get_objects_follow_link_with_props_returns_link_props(layer) -> None:
    obj = layer.get_objects("SpendingCategory", object_id="SPD-RENT-01", follow="payment_rule")[0]

    entry = obj["links"]["payment_rule"][0]
    assert entry["props"] == {"verdict": "conditional", "condition": "증빙 3종 제출"}
    assert entry["object"]["id"] == "PAY-TRANSFER-01"
    assert entry["object"]["default_verdict"] == "prohibited"


def test_get_objects_follow_without_links_returns_empty_list(layer) -> None:
    obj = layer.get_objects("Exclusion", object_id="EXC-MILITARY-01", follow="^exception_of")[0]

    assert obj["links"]["^exception_of"] == []


def test_get_objects_follow_from_program_returns_all_requirements(layer) -> None:
    obj = layer.get_objects("Program", object_id="PRG-YOUTH-01", follow="has_requirement")[0]

    assert {e["object"]["id"] for e in obj["links"]["has_requirement"]} == {"REQ-AGE-01", "REQ-RESIDENCE-01"}


def test_get_objects_follow_with_depth_one_does_not_nest_links(layer) -> None:
    obj = layer.get_objects("Exclusion", object_id="EXC-STUDENT-01", follow="^exception_of", depth=1)[0]

    nested = obj["links"]["^exception_of"][0]["object"]
    assert nested.get("links", {}).get("^exception_of", []) == []


def test_get_objects_follow_with_depth_two_nests_same_link(layer) -> None:
    obj = layer.get_objects("Exclusion", object_id="EXC-STUDENT-01", follow="^exception_of", depth=2)[0]

    first = obj["links"]["^exception_of"][0]["object"]
    assert first["id"] == "EXP-OPENUNIV-01"
    second = first["links"]["^exception_of"]
    assert [e["object"]["id"] for e in second] == ["EXP-CREDITBANK-01"]


def test_get_objects_follow_with_depth_three_is_accepted(layer) -> None:
    objects = layer.get_objects("Exclusion", object_id="EXC-STUDENT-01", follow="^exception_of", depth=3)

    assert ids(objects) == {"EXC-STUDENT-01"}


def test_get_objects_with_unknown_link_raises_invalid(layer) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.get_objects("Exclusion", object_id="EXC-STUDENT-01", follow="nope")


def test_get_objects_with_unknown_reverse_link_raises_invalid(layer) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.get_objects("Exclusion", object_id="EXC-STUDENT-01", follow="^nope")


@pytest.mark.parametrize("depth", [4, 0, -1])
def test_get_objects_with_depth_out_of_range_raises_invalid(layer, depth) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.get_objects("Exclusion", object_id="EXC-STUDENT-01", follow="^exception_of", depth=depth)


# --- run_action ---


def test_run_action_with_valid_input_returns_action_and_handler_result(layer) -> None:
    result = layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01", "payment_id": "PAY-TRANSFER-01"})

    assert result == {
        "action": "evaluate_spending",
        "result": {"verdict": "conditional", "target_id": "SPD-RENT-01", "citation_ids": ["CIT-P13-01"]},
    }


def test_run_action_with_valid_input_records_ok_audit_with_citation_ids(paths, layer) -> None:
    layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01", "payment_id": "PAY-TRANSFER-01"})

    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    row = rows[0]
    assert row["actor"] == "api"
    assert row["action"] == "evaluate_spending"
    assert row["status"] == "ok"
    assert row["schema_version"] == "0.1-test"
    assert json.loads(row["citation_ids_json"]) == ["CIT-P13-01"]
    assert json.loads(row["input_json"]) == {"target_id": "SPD-RENT-01", "payment_id": "PAY-TRANSFER-01"}
    assert row["error"] is None


def test_run_action_with_actor_agent_records_agent_actor(paths, layer) -> None:
    layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01"}, actor="agent")

    assert [r["actor"] for r in action_audit_rows(paths["audit"])] == ["agent"]


def test_run_action_without_citation_ids_records_empty_citation_list(paths, layer) -> None:
    layer.run_action("find_round", {"date": "2026-05-01"})

    row = action_audit_rows(paths["audit"])[0]
    assert row["status"] == "ok"
    assert json.loads(row["citation_ids_json"]) == []


def test_run_action_passes_layer_and_payload_to_handler(paths) -> None:
    calls: list[tuple] = []

    def recording_handler(layer, payload):
        calls.append((layer, payload))
        return {}

    layer = OntologyLayer(paths["db"], paths["audit"], handlers={"spending": recording_handler})
    layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01"})

    assert len(calls) == 1
    assert calls[0][0] is layer
    assert calls[0][1] == {"target_id": "SPD-RENT-01"}


def test_run_action_looks_up_handler_by_handler_key_not_action_name(paths) -> None:
    layer = OntologyLayer(paths["db"], paths["audit"], handlers={"evaluate_spending": spending_handler})

    with pytest.raises(OntologyNotImplementedError):
        layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01"})


def test_run_action_with_unknown_action_raises_not_found_without_audit(paths, layer) -> None:
    with pytest.raises(OntologyNotFoundError):
        layer.run_action("delete_everything", {"target_id": "SPD-RENT-01"})

    assert action_audit_rows(paths["audit"]) == []


@pytest.mark.parametrize(
    ("action", "payload"),
    [
        ("evaluate_spending", {}),  # required 누락
        ("evaluate_spending", {"target_id": "SPD-RENT-01", "extra": "x"}),  # 정의 안 된 키
        ("evaluate_spending", {"target_id": 123}),  # string 아님
        ("check_eligibility", {**VALID_ELIGIBILITY, "age": "27"}),  # int 아님
        ("check_eligibility", {**VALID_ELIGIBILITY, "age": 27.5}),  # int 아님
        ("check_eligibility", {**VALID_ELIGIBILITY, "age": -1}),  # min 미만
        ("check_eligibility", {**VALID_ELIGIBILITY, "age": 121}),  # max 초과
        ("check_eligibility", {**VALID_ELIGIBILITY, "residence_seoul": "yes"}),  # bool 아님
        ("check_eligibility", {**VALID_ELIGIBILITY, "income_band": "le_10"}),  # enum 허용값 밖
        ("check_eligibility", {**VALID_ELIGIBILITY, "flags": "military"}),  # list 아님
        ("check_eligibility", {**VALID_ELIGIBILITY, "flags": ["military", "astronaut"]}),  # list 항목 허용값 밖
        ("find_round", {"date": "2026/05/01"}),  # date 형식 아님
        ("find_round", {"date": "2026-02-30"}),  # 없는 날짜
        ("find_round", {"date": "2026-03-31"}),  # min_date 이전
        ("find_round", {"date": "2026-11-01"}),  # max_date 이후
    ],
)
def test_run_action_with_invalid_input_raises_invalid_and_records_rejected(paths, layer, action, payload) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.run_action(action, payload)

    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    assert rows[0]["status"] == "rejected"
    assert rows[0]["action"] == action


@pytest.mark.parametrize(
    ("action", "payload"),
    [
        ("check_eligibility", {**VALID_ELIGIBILITY, "age": 0}),
        ("check_eligibility", {**VALID_ELIGIBILITY, "age": 120}),
        ("check_eligibility", {"age": 30, "income_band": "le_50"}),  # 선택 키 생략
        ("check_eligibility", {**VALID_ELIGIBILITY, "flags": []}),
        ("find_round", {"date": "2026-04-01"}),
        ("find_round", {"date": "2026-10-31"}),
    ],
)
def test_run_action_with_boundary_input_records_ok(paths, layer, action, payload) -> None:
    layer.run_action(action, payload)

    assert [r["status"] for r in action_audit_rows(paths["audit"])] == ["ok"]


def test_run_action_with_unregistered_handler_raises_not_implemented_and_records_error(paths, layer) -> None:
    with pytest.raises(OntologyNotImplementedError):
        layer.run_action("explain_exceptions", {"object_id": "EXC-STUDENT-01"})

    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert rows[0]["error"] == "HandlerNotImplemented"


def test_run_action_with_default_empty_handlers_raises_not_implemented(paths) -> None:
    layer = OntologyLayer(paths["db"], paths["audit"])

    with pytest.raises(OntologyNotImplementedError):
        layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01"})


def test_run_action_with_handler_exception_raises_handler_error_and_records_error(paths) -> None:
    layer = OntologyLayer(paths["db"], paths["audit"], handlers={"eligibility": failing_handler})

    with pytest.raises(OntologyHandlerError):
        layer.run_action("check_eligibility", VALID_ELIGIBILITY)

    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert rows[0]["error"] == "ValueError"


def test_run_action_with_handler_exception_keeps_input_out_of_error_column(paths) -> None:
    layer = OntologyLayer(paths["db"], paths["audit"], handlers={"eligibility": failing_handler})

    with pytest.raises(OntologyHandlerError):
        layer.run_action("check_eligibility", VALID_ELIGIBILITY)

    row = action_audit_rows(paths["audit"])[0]
    for value in ("27", "gt_50_le_150", "나이", "처리 실패"):
        assert value not in (row["error"] or "")


# --- 개인정보 (질문 1) ---

SENSITIVE_VALUES = ("27", "gt_50_le_150", "enrolled", "income_band", "student_status", "\"age\"")


@pytest.mark.parametrize("actor", ["api", "agent"])
def test_run_action_check_eligibility_audit_omits_profile_values(paths, layer, actor) -> None:
    layer.run_action("check_eligibility", VALID_ELIGIBILITY, actor=actor)

    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    row = rows[0]
    assert row["actor"] == actor
    assert row["status"] == "ok"
    assert json.loads(row["input_json"]) == {}
    stored = " ".join(str(row[k] or "") for k in ("input_json", "result_json", "citation_ids_json", "error"))
    for value in SENSITIVE_VALUES:
        assert value not in stored
    assert json.loads(row["citation_ids_json"]) == ["CIT-P07-01"]
    assert row["schema_version"] == "0.1-test"


def test_run_action_with_question_and_thread_id_rejects_without_storing_them(paths, layer) -> None:
    payload = {**VALID_ELIGIBILITY, "question": "저 27살인데 받을 수 있나요?", "thread_id": "thread-secret-123"}

    with pytest.raises(OntologyInvalidError):
        layer.run_action("check_eligibility", payload)

    rows = action_audit_rows(paths["audit"])
    assert len(rows) == 1
    assert rows[0]["status"] == "rejected"
    stored = " ".join(str(v or "") for v in rows[0].values())
    for value in ("27살", "thread-secret-123", "question", "thread_id", "gt_50_le_150", "enrolled"):
        assert value not in stored


def test_run_action_with_free_text_key_rejects_without_storing_key(paths, layer) -> None:
    # 정의 안 된 키 이름도 사용자가 정한 자유 텍스트다. 검증 실패 사유에 그대로 남기지 않는다.
    payload = {**VALID_ELIGIBILITY, "저는 27살 월소득 180만원입니다": True}

    with pytest.raises(OntologyInvalidError):
        layer.run_action("check_eligibility", payload)

    row = action_audit_rows(paths["audit"])[0]
    stored = " ".join(str(row[k] or "") for k in ("input_json", "result_json", "error"))
    assert "27살" not in stored
    assert "180만원" not in stored


def test_run_action_rejected_profile_input_audit_omits_profile_values(paths, layer) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.run_action("check_eligibility", {**VALID_ELIGIBILITY, "age": 999})

    row = action_audit_rows(paths["audit"])[0]
    stored = " ".join(str(row[k] or "") for k in ("input_json", "result_json", "error"))
    for value in ("999", "gt_50_le_150", "enrolled"):
        assert value not in stored


def test_run_action_find_round_audit_omits_date_input(paths, layer) -> None:
    layer.run_action("find_round", {"date": "2026-05-01"})

    row = action_audit_rows(paths["audit"])[0]
    assert "2026-05-01" not in row["input_json"]


# --- 실제 저장소 데이터 스모크 ---


@pytest.fixture(scope="module")
def real_layer(tmp_path_factory) -> OntologyLayer:
    base = tmp_path_factory.mktemp("real_ontology")
    schema_path = BACKEND_DIR / "app" / "ontology" / "schema.yaml"
    instances_dir = BACKEND_DIR / "app" / "ontology" / "instances"
    result = build_ontology_db(schema_path, instances_dir, base / "ontology.db", base / "audit.db")
    assert result.ok, result.errors
    return OntologyLayer(base / "ontology.db", base / "audit.db")


def test_real_data_list_types_matches_schema_yaml_counts(real_layer) -> None:
    schema = load_schema(BACKEND_DIR / "app" / "ontology" / "schema.yaml")

    types = real_layer.list_types()

    assert types["schema_version"] == schema.version
    assert len(types["object_types"]) == len(schema.object_types)
    assert len(types["link_types"]) == len(schema.link_types)
    assert len(types["action_types"]) == len(schema.action_types)


def test_real_data_requirement_age_returns_values_and_page_seven(real_layer) -> None:
    obj = real_layer.get_objects("Requirement", object_id="REQ-AGE-01")[0]

    assert obj["kind"] == "age"
    assert obj["min_value"] == 19
    assert obj["max_value"] == 34
    assert 7 in {c["page"] for c in obj["citations"]}
    assert any(c["page"] == 7 and "만 19~34세" in c["quote"] for c in obj["citations"])


def test_real_data_student_exclusion_follows_exception_both_directions(real_layer) -> None:
    exclusion = real_layer.get_objects("Exclusion", object_id="EXC-STUDENT-01", follow="^exception_of")[0]
    exception = real_layer.get_objects("Exception", object_id="EXP-OPENUNIV-01", follow="exception_of")[0]

    assert "EXP-OPENUNIV-01" in {e["object"]["id"] for e in exclusion["links"]["^exception_of"]}
    assert "EXC-STUDENT-01" in {e["object"]["id"] for e in exception["links"]["exception_of"]}


# --- 리뷰 반영: 비공개 속성(원문 인용), 감사 result 거르기, 비정상 입력·반환, SQL 미실행 ---


def test_get_objects_citation_type_returns_quote_and_omits_private_property(layer) -> None:
    objects = layer.get_objects("Citation")

    assert objects and all("quote" in o and "ocr_note" not in o for o in objects)
    assert {o["page"] for o in objects} == {7, 13}


def test_get_objects_follow_cited_by_returns_quote_and_omits_private_property(layer) -> None:
    obj = layer.get_objects("Requirement", object_id="REQ-AGE-01", follow="cited_by")[0]

    targets = [link["object"] for link in obj["links"]["cited_by"]]
    assert targets and all("quote" in t and "ocr_note" not in t for t in targets)


def test_get_object_with_include_private_returns_private_property_for_handlers(layer) -> None:
    assert layer.get_object("CIT-P07-01", include_private=True)["ocr_note"] == "표 안 문장"
    assert "ocr_note" not in layer.get_object("CIT-P07-01")


def test_list_types_marks_private_property(layer) -> None:
    citation = next(t for t in layer.list_types()["object_types"] if t["name"] == "Citation")
    flags = {p["name"]: p["public"] for p in citation["properties"]}

    assert (flags["quote"], flags["ocr_note"]) == (True, False)


def test_run_action_ok_audit_keeps_only_whitelisted_result_keys(paths) -> None:
    def echo_handler(layer, payload):
        return {"verdict": "allowed", "status": "ok", "target_id": "SPD-RENT-01", "object_ids": ["REQ-AGE-01"],
                "age": 27, "report_date": "2026-06-12", "message": "27살 월소득 180만원", "citation_ids": ["CIT-P07-01"]}

    layer = OntologyLayer(paths["db"], paths["audit"], handlers={"spending": echo_handler})
    response = layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01"})

    assert response["result"]["age"] == 27  # 응답에는 그대로 준다
    stored = json.loads(action_audit_rows(paths["audit"])[-1]["result_json"])
    assert stored == {"verdict": "allowed", "status": "ok", "target_id": "SPD-RENT-01", "object_ids": ["REQ-AGE-01"],
                      "citation_ids": ["CIT-P07-01"]}


def test_run_action_with_non_dict_handler_result_raises_handler_error_and_records_error(paths) -> None:
    layer = OntologyLayer(paths["db"], paths["audit"], handlers={"spending": lambda layer, payload: ["not", "dict"]})

    with pytest.raises(OntologyHandlerError):
        layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01"})

    assert action_audit_rows(paths["audit"])[-1]["status"] == "error"


def test_run_action_with_non_dict_payload_raises_invalid_and_records_rejected(layer, paths) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.run_action("evaluate_spending", ["SPD-RENT-01"])

    row = action_audit_rows(paths["audit"])[-1]
    assert (row["status"], json.loads(row["input_json"])) == ("rejected", {})


@pytest.mark.parametrize(
    "call",
    [
        lambda layer: layer.get_objects("Nope"),
        lambda layer: layer.get_objects("Requirement", filters={"nope": "1"}),
        lambda layer: layer.get_objects("Requirement", follow="nope"),
    ],
    ids=["unknown_type", "unknown_filter", "unknown_link"],
)
def test_get_objects_with_unknown_metadata_runs_no_instance_query(layer, monkeypatch, call) -> None:
    import app.ontology.layer as layer_module

    executed: list[str] = []
    real_connect = layer_module.OntologyLayer._connect

    def traced(self):
        conn = real_connect(self)
        conn.set_trace_callback(executed.append)
        return conn

    monkeypatch.setattr(layer_module.OntologyLayer, "_connect", traced)
    with pytest.raises((OntologyNotFoundError, OntologyInvalidError)):
        call(layer)

    assert not [sql for sql in executed if '"obj_' in sql or "link_instance" in sql]


def test_layer_with_broken_db_raises_unavailable(tmp_path) -> None:
    db = tmp_path / "ontology.db"
    sqlite3.connect(db).close()  # 메타 테이블이 없는 빈 DB

    with pytest.raises(OntologyUnavailableError):
        OntologyLayer(db, tmp_path / "audit.db").list_types()


def test_get_objects_with_private_property_filter_raises_invalid(layer) -> None:
    # 비공개 값(원문 인용)을 맞히는 질의가 되지 않도록 필터로도 쓸 수 없다.
    with pytest.raises(OntologyInvalidError):
        layer.get_objects("Citation", filters={"ocr_note": "표 안 문장"})


def test_run_action_with_string_citation_ids_does_not_split_characters(paths) -> None:
    layer = OntologyLayer(paths["db"], paths["audit"],
                          handlers={"spending": lambda layer, payload: {"verdict": "allowed", "citation_ids": "CIT-P07-01"}})

    layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01"})

    assert json.loads(action_audit_rows(paths["audit"])[-1]["citation_ids_json"]) == []


def test_citation_list_excludes_common_properties_and_decodes_values(paths) -> None:
    # 근거 목록에는 근거 고유 속성만 넣고, 값은 직접 조회와 같은 타입으로 준다.
    doc = yaml.safe_load((paths["instances"] / "00_citations.yaml").read_text(encoding="utf-8"))
    doc["objects"][0]["names"] = ["7쪽 자격 요건"]
    doc["objects"][0]["note"] = "검토 메모"
    (paths["instances"] / "00_citations.yaml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    build_ontology_db(paths["schema"], paths["instances"], paths["db"], paths["audit"])
    layer = OntologyLayer(paths["db"], paths["audit"])

    citation = layer.get_objects("Requirement", object_id="REQ-AGE-01")[0]["citations"][0]
    direct = layer.get_objects("Citation", object_id="CIT-P07-01")[0]

    assert citation == {"id": "CIT-P07-01", "page": 7, "quote": "만 19~34세"}
    assert direct["names"] == ["7쪽 자격 요건"]

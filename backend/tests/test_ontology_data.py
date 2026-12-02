import re
import sqlite3
from pathlib import Path

import pytest

from app.core.config import BACKEND_DIR, DEFAULT_OCR_JSONL_PATH
from app.ontology.loader import BuildResult, build_ontology_db, read_instances
from app.ontology.schema import load_schema

ONTOLOGY_DIR = BACKEND_DIR / "app" / "ontology"
SCHEMA_PATH = ONTOLOGY_DIR / "schema.yaml"
INSTANCES_DIR = ONTOLOGY_DIR / "instances"

# SPEC 인수조건·판정 핸들러가 참조하는 ID. 데이터에 반드시 있어야 한다.
REQUIRED_IDS = [
    "REQ-AGE-01",
    "EXC-STUDENT-01",
    "EXP-OPENUNIV-01",
    "SPD-RENT-01",
    "SPD-HEALTH-01",
    "PAY-CARD-01",
    "PAY-TRANSFER-01",
    "PAY-EASYPAY-01",
    "LOS-EMPLOYMENT-01",
    "LOS-UNEMPLOYMENT-01",
    *[f"RND-R{n}-01" for n in range(1, 7)],
    "OBL-RECORD-01",
    "CSQ-RECORD-STOP-01",
    "EXP-EXTENSION-01",
    "BEN-BONUS-01",
]


def compact(text: str) -> str:
    # OCR 줄바꿈과 표 구분자 위치가 원문 인용과 달라도 같은 문장으로 본다.
    return re.sub(r"[\s|]", "", text)


def build_into(directory: Path) -> tuple[BuildResult, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    db_path = directory / "ontology.db"
    result = build_ontology_db(SCHEMA_PATH, INSTANCES_DIR, db_path, directory / "audit.db")
    return result, db_path


def link_ids(db_path: Path) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        return {row[0] for row in conn.execute("SELECT id FROM link_instance")}
    finally:
        conn.close()


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> tuple[BuildResult, Path]:
    return build_into(tmp_path_factory.mktemp("ontology_build"))


@pytest.fixture(scope="module")
def objects() -> list[dict]:
    return read_instances(INSTANCES_DIR)[0]


def test_build_real_data_returns_no_errors(built) -> None:
    result, _ = built

    assert result.errors == []
    assert result.ok is True


def test_real_schema_defines_23_object_types_and_22_link_types() -> None:
    schema = load_schema(SCHEMA_PATH)

    assert len(schema.object_types) == 23
    assert len(schema.link_types) == 22


def test_real_schema_object_type_prefixes_are_unique() -> None:
    prefixes = [t.prefix for t in load_schema(SCHEMA_PATH).object_types]

    assert len(prefixes) == len(set(prefixes))


@pytest.mark.parametrize(
    ("type_name", "expected"),
    [("RestrictedIndustry", 48), ("PaymentRound", 6), ("Exclusion", 9)],
)
def test_build_real_data_returns_booklet_counts(built, type_name, expected) -> None:
    result, _ = built

    assert result.counts[type_name] == expected


def test_real_data_contains_at_least_17_seoul_youth_centers(objects) -> None:
    centers = [
        o for o in objects if o["type"] == "Contact" and any("서울청년센터" in name for name in o.get("names", []))
    ]

    assert len(centers) >= 17


def test_real_data_reviewed_instances_have_citations(objects) -> None:
    missing = [o["id"] for o in objects if o.get("review_status") == "reviewed" and not o.get("citations")]

    assert missing == []


def test_real_data_contains_ids_referenced_by_spec(objects) -> None:
    ids = {o["id"] for o in objects}

    assert [object_id for object_id in REQUIRED_IDS if object_id not in ids] == []


def test_build_real_data_twice_returns_same_link_ids(built, tmp_path) -> None:
    _, first_db = built

    second, second_db = build_into(tmp_path / "second")

    assert second.ok is True
    assert link_ids(second_db) == link_ids(first_db)


@pytest.mark.skipif(not DEFAULT_OCR_JSONL_PATH.is_file(), reason="OCR 원문(Data/)이 없는 환경")
def test_real_data_citation_quotes_appear_on_cited_booklet_page(objects) -> None:
    from app.indexing.index_pdf import load_ocr_pages

    pages = {page.metadata["page"]: compact(page.page_content) for page in load_ocr_pages(DEFAULT_OCR_JSONL_PATH)}
    missing = [
        (o["id"], o["page"], o["quote"])
        for o in objects
        if o["type"] == "Citation" and compact(o["quote"]) not in pages.get(o["page"], "")
    ]

    assert missing == []


# --- 리뷰 반영: 이번 데이터 결정을 고정하는 회귀 테스트 ---

REVIEWED_DECISIONS = ["EXP-EXTENSION-01", "CSQ-RECORD-STOP-01", "LOS-UNEMPLOYMENT-01", "SPD-HEALTH-01", "BEN-BONUS-01", "RND-R5-01"]


def _objects_and_links():
    return read_instances(INSTANCES_DIR)


def test_real_data_spec_question7_decisions_are_reviewed() -> None:
    objects, _ = _objects_and_links()
    status = {o["id"]: o.get("review_status") for o in objects}

    assert {i: status.get(i) for i in REVIEWED_DECISIONS} == {i: "reviewed" for i in REVIEWED_DECISIONS}


def test_real_data_health_insurance_transfer_is_conditional_with_nhis_evidence() -> None:
    _, links = _objects_and_links()
    rule = [l for l in links if l["type"] == "payment_rule" and l["from"] == "SPD-HEALTH-01" and l["to"] == "PAY-TRANSFER-01"]
    evidence = {l["to"] for l in links if l["type"] == "requires_evidence" and l["from"] == "SPD-HEALTH-01"}

    assert [l["props"]["verdict"] for l in rule] == ["conditional"]
    assert evidence == {"DOC-NHIS-01", "DOC-TRANSFER-01"}


def test_real_data_round5_pay_date_follows_round_table() -> None:
    objects, _ = _objects_and_links()
    round5 = next(o for o in objects if o["id"] == "RND-R5-01")

    assert str(round5["pay_date"]) == "2026-08-28"


def test_real_data_spending_verdicts_match_rules_except_health_transfer() -> None:
    import yaml

    rules = yaml.safe_load((BACKEND_DIR / "app" / "rules" / "spending.yaml").read_text(encoding="utf-8"))
    objects, links = _objects_and_links()
    by_name = {o["names"][0]: o for o in objects if o["type"] == "SpendingCategory"}
    transfer = {l["from"]: l["props"]["verdict"] for l in links if l["type"] == "payment_rule" and l["to"] == "PAY-TRANSFER-01"}
    reimburse = {l["from"]: l["props"]["verdict"] for l in links if l["type"] == "payment_rule" and l["to"] == "PAY-REIMBURSE-01"}

    diffs = []
    for item in rules["items"]:
        category = by_name[item["names"][0]]
        if category["card_verdict"] != item["verdict"]:
            diffs.append((item["id"], "card"))
        if transfer.get(category["id"]) != item.get("transfer"):
            diffs.append((item["id"], "transfer"))
        if reimburse.get(category["id"]) != item.get("reimbursement"):
            diffs.append((item["id"], "reimbursement"))

    assert diffs == [("health_insurance", "transfer")]


def test_audit_event_whitelist_matches_check_loss_schema() -> None:
    from app.ontology.audit import AUDIT_EVENTS

    action = load_schema(SCHEMA_PATH).action_type("check_loss")

    assert set(AUDIT_EVENTS) == set(action.input_schema["event"]["allowed"])


# ---- ④ 판정 핸들러가 쓰는 입력 연결(triggers) ----

TRIGGER_FORMAT = re.compile(r"^[a-z_]+=[A-Za-z0-9_]+$")


def test_real_data_all_nine_exclusions_have_triggers() -> None:
    objects, _ = _objects_and_links()
    exclusions = [o for o in objects if o["type"] == "Exclusion"]

    assert len(exclusions) == 9
    assert [o["id"] for o in exclusions if not o.get("triggers")] == []
    assert [t for o in exclusions for t in o["triggers"] if not TRIGGER_FORMAT.match(t)] == []


def test_real_data_input_exceptions_have_triggers() -> None:
    objects, _ = _objects_and_links()
    by_id = {o["id"]: o for o in objects}
    expected = ["EXP-VETERAN-01", "EXP-SHORTTERM-01", "EXP-OPENUNIV-01", "EXP-OPENUNIV-LOSS-01"]

    assert [i for i in expected if not by_id[i].get("triggers")] == []

"""④ 판정 핸들러 테스트 (SPEC 인수조건 "판정"·"개인정보", 질문 7 재검토 결정).

실제 저장소 데이터(schema.yaml + instances/)를 module scope로 tmp에 빌드해 쓴다.
핸들러는 OntologyLayer(db, audit, handlers=HANDLERS).run_action(name, payload)로 호출하고,
판정은 반환값의 ["result"]를 본다. 실제 데이터에 없는 조합(규칙도 기본값도 없는 경로 등)만
tmp에 작은 fixture를 만든다.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest
import yaml

from app.core.config import BACKEND_DIR
from app.ontology.errors import OntologyInvalidError, OntologyNotFoundError
from app.ontology.handlers import HANDLERS
from app.ontology.layer import OntologyLayer
from app.ontology.loader import build_ontology_db

ONTOLOGY_DIR = BACKEND_DIR / "app" / "ontology"
SCHEMA_PATH = ONTOLOGY_DIR / "schema.yaml"
INSTANCES_DIR = ONTOLOGY_DIR / "instances"
HANDLERS_DIR = ONTOLOGY_DIR / "handlers"

OBJECT_ID_IN_SOURCE = re.compile(r"\b[A-Z]{3}-[A-Z0-9]+(-[A-Z0-9]+)*-\d{2}\b")

VERDICTS = {"allowed", "conditional", "prohibited", "unclear"}
LOSS_STATUSES = {"lost", "maintained", "unclear"}
BONUS_STATUSES = {"ok", "unclear", "none"}

# check_eligibility 기본 입력: 나이 외 모든 요건을 통과하는 프로필.
BASE_PROFILE = {
    "residence_seoul": True,
    "income_band": "gt_50_le_150",
    "employment_status": "unemployed",
    "student_status": "none",
}


# ---- fixture ----


@pytest.fixture(scope="module")
def real_db(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("ontology_handlers")
    db_path = directory / "ontology.db"
    result = build_ontology_db(SCHEMA_PATH, INSTANCES_DIR, db_path, directory / "build_audit.db")
    assert result.ok, result.errors
    return db_path


@pytest.fixture
def audit_path(tmp_path: Path) -> Path:
    return tmp_path / "audit.db"


@pytest.fixture
def layer(real_db: Path, audit_path: Path) -> OntologyLayer:
    return OntologyLayer(real_db, audit_path, handlers=HANDLERS)


def run(layer: OntologyLayer, action: str, payload: dict) -> dict:
    return layer.run_action(action, payload)["result"]


def eligibility(layer: OntologyLayer, **overrides) -> dict:
    payload = {"age": 25, **BASE_PROFILE, **overrides}
    return run(layer, "check_eligibility", payload)


def spending(layer: OntologyLayer, target_id: str, payment_id: str | None = None) -> dict:
    payload = {"target_id": target_id}
    if payment_id is not None:
        payload["payment_id"] = payment_id
    return run(layer, "evaluate_spending", payload)


def matched(result: dict) -> dict[str, str]:
    return {m["id"]: m["effect"] for m in result["matched"]}


def audit_rows(audit_path: Path) -> list[dict]:
    if not audit_path.exists():
        return []
    conn = sqlite3.connect(audit_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM audit_log ORDER BY id")]
    finally:
        conn.close()


# ---- 레지스트리 ----


def test_handlers_registry_with_schema_handler_keys_covers_all_actions() -> None:
    keys = {a["handler_key"] for a in yaml.safe_load(SCHEMA_PATH.read_text(encoding="utf-8"))["action_types"]}

    assert set(HANDLERS) == keys == {"eligibility", "spending", "loss", "bonus", "round", "exceptions", "lookup"}
    assert all(callable(h) for h in HANDLERS.values())


# ---- check_eligibility: 나이 ----


def test_check_eligibility_with_age_18_returns_prohibited(layer) -> None:
    result = eligibility(layer, age=18)

    assert result["verdict"] == "prohibited"
    assert matched(result).get("REQ-AGE-01") == "fail"


@pytest.mark.parametrize("age", [19, 34])
def test_check_eligibility_with_age_in_range_passes_age_requirement(layer, age) -> None:
    result = eligibility(layer, age=age)

    assert result["verdict"] == "allowed"
    assert matched(result).get("REQ-AGE-01") != "fail"


def test_check_eligibility_with_age_35_non_veteran_returns_prohibited(layer) -> None:
    result = eligibility(layer, age=35, is_veteran=False)

    assert result["verdict"] == "prohibited"
    assert matched(result).get("REQ-AGE-01") == "fail"


def test_check_eligibility_with_age_35_without_veteran_flag_returns_prohibited(layer) -> None:
    assert eligibility(layer, age=35)["verdict"] == "prohibited"


@pytest.mark.parametrize("age", [35, 37])
def test_check_eligibility_with_veteran_age_35_to_37_returns_conditional(layer, age) -> None:
    result = eligibility(layer, age=age, is_veteran=True)

    assert result["verdict"] == "conditional"
    assert matched(result).get("EXP-VETERAN-01") == "exception"
    assert any("군 복무" in c for c in result["conditions"])
    assert "CIT-P07-02" in result["citation_ids"]


def test_check_eligibility_with_veteran_age_38_returns_prohibited(layer) -> None:
    result = eligibility(layer, age=38, is_veteran=True)

    assert result["verdict"] == "prohibited"
    assert matched(result).get("REQ-AGE-01") == "fail"


def test_check_eligibility_with_veteran_age_25_returns_allowed(layer) -> None:
    # 나이 범위 안이면 제대군인 예외를 탈 필요가 없다.
    assert eligibility(layer, age=25, is_veteran=True)["verdict"] == "allowed"


# ---- check_eligibility: 소득 ----


@pytest.mark.parametrize("band", ["le_50", "gt_150"])
def test_check_eligibility_with_income_out_of_range_returns_prohibited(layer, band) -> None:
    result = eligibility(layer, income_band=band)

    assert result["verdict"] == "prohibited"


def test_check_eligibility_with_income_le_50_fails_income_requirement(layer) -> None:
    assert matched(eligibility(layer, income_band="le_50")).get("REQ-INCOME-01") == "fail"


def test_check_eligibility_with_income_gt_50_le_150_passes_income_requirement(layer) -> None:
    result = eligibility(layer, income_band="gt_50_le_150")

    assert result["verdict"] == "allowed"
    assert matched(result).get("REQ-INCOME-01") != "fail"


# ---- check_eligibility: 거주지 ----


def test_check_eligibility_with_non_resident_returns_prohibited(layer) -> None:
    result = eligibility(layer, residence_seoul=False)

    assert result["verdict"] == "prohibited"
    assert "EXC-NONRESIDENT-01" in matched(result) or "REQ-RESIDENCE-01" in matched(result)


# ---- check_eligibility: 학적 ----


def test_check_eligibility_with_student_on_leave_returns_prohibited(layer) -> None:
    result = eligibility(layer, student_status="on_leave")

    assert result["verdict"] == "prohibited"
    assert matched(result).get("EXC-STUDENT-01") == "fail"
    assert "CIT-P07-08" in result["citation_ids"]


@pytest.mark.parametrize("status", ["enrolled", "grad_school"])
def test_check_eligibility_with_enrolled_or_grad_student_returns_prohibited(layer, status) -> None:
    assert eligibility(layer, student_status=status)["verdict"] == "prohibited"


def test_check_eligibility_with_open_university_returns_conditional(layer) -> None:
    result = eligibility(layer, student_status="open_university")

    assert result["verdict"] == "conditional"
    assert matched(result).get("EXP-OPENUNIV-01") == "exception"
    assert matched(result).get("EXC-STUDENT-01") != "fail"


# ---- check_eligibility: 고용 ----


def test_check_eligibility_with_short_term_worker_returns_conditional_with_contract_condition(layer) -> None:
    result = eligibility(layer, employment_status="short_term")

    assert result["verdict"] == "conditional"
    assert matched(result).get("EXP-SHORTTERM-01") == "exception"
    assert any("근로계약서" in c for c in result["conditions"])


def test_check_eligibility_with_employed_returns_prohibited(layer) -> None:
    result = eligibility(layer, employment_status="employed")

    assert result["verdict"] == "prohibited"
    assert matched(result).get("REQ-EMPLOYMENT-01") == "fail"


# ---- check_eligibility: 플래그(제외 대상) ----


def test_check_eligibility_with_similar_program_flag_returns_prohibited_with_exclusion(layer) -> None:
    result = eligibility(layer, flags=["similar_program"])

    assert result["verdict"] == "prohibited"
    assert matched(result).get("EXC-SIMILAR-01") == "fail"
    assert "CIT-P07-10" in result["citation_ids"]


def test_check_eligibility_with_unemployment_benefit_flag_returns_prohibited_with_exclusion_8(layer) -> None:
    result = eligibility(layer, flags=["unemployment_benefit"])

    assert result["verdict"] == "prohibited"
    assert matched(result).get("EXC-UNEMPLOYMENT-01") == "fail"
    assert "CIT-P07-15" in result["citation_ids"]


def test_check_eligibility_with_empty_flags_returns_allowed(layer) -> None:
    assert eligibility(layer, flags=[])["verdict"] == "allowed"


def test_check_eligibility_with_exception_and_failure_returns_prohibited(layer) -> None:
    # 예외를 탔어도 다른 요건이 불통과면 prohibited다.
    result = eligibility(layer, student_status="open_university", income_band="gt_150")

    assert result["verdict"] == "prohibited"


# ---- check_eligibility: 모두 통과 ----


def test_check_eligibility_with_all_requirements_met_returns_allowed(layer) -> None:
    result = run(layer, "check_eligibility", {"age": 25, **BASE_PROFILE})

    assert result["verdict"] == "allowed"
    assert all(effect != "fail" for effect in matched(result).values())
    assert result["conditions"] == []
    assert isinstance(result["object_ids"], list)
    assert isinstance(result["citation_ids"], list)


# ---- evaluate_spending ----


def test_evaluate_spending_rent_by_transfer_returns_conditional_with_three_evidences(layer) -> None:
    result = spending(layer, "SPD-RENT-01", "PAY-TRANSFER-01")

    assert result["verdict"] == "conditional"
    assert result["target_id"] == "SPD-RENT-01"
    assert result["payment_id"] == "PAY-TRANSFER-01"
    evidence = {e["id"]: e for e in result["evidence"]}
    assert set(evidence) == {"DOC-LEASE-01", "DOC-TRANSFER-01", "DOC-RESIDENT-01"}
    assert evidence["DOC-RESIDENT-01"]["required"] == "if_applicable"
    assert evidence["DOC-LEASE-01"]["required"] == "always"
    assert all("review_status" in e for e in result["evidence"])
    assert result["citation_ids"]


def test_evaluate_spending_health_insurance_by_transfer_returns_conditional_with_nhis_evidence(layer) -> None:
    result = spending(layer, "SPD-HEALTH-01", "PAY-TRANSFER-01")

    assert result["verdict"] == "conditional"
    assert {e["id"] for e in result["evidence"]} == {"DOC-NHIS-01", "DOC-TRANSFER-01"}


@pytest.mark.parametrize("target", ["SPD-FOOD-01", "SPD-RENT-01", "SPD-HEALTH-01", "SPD-OVERSEASAISUBSCRIPTION-01"])
def test_evaluate_spending_with_easy_pay_returns_prohibited_regardless_of_target(layer, target) -> None:
    assert spending(layer, target, "PAY-EASYPAY-01")["verdict"] == "prohibited"


# 데이터상 노래방은 IND-B24-01이다(IND-B23-01은 실외골프장). 둘 다 사용 불가 업종이다.
@pytest.mark.parametrize("industry", ["IND-B24-01", "IND-B23-01"])
def test_evaluate_spending_restricted_industry_by_card_returns_prohibited(layer, industry) -> None:
    result = spending(layer, industry, "PAY-CARD-01")

    assert result["verdict"] == "prohibited"
    assert result["target_id"] == industry


def test_evaluate_spending_food_by_card_returns_allowed(layer) -> None:
    result = spending(layer, "SPD-FOOD-01", "PAY-CARD-01")

    assert result["verdict"] == "allowed"
    assert result["evidence"] == []


def test_evaluate_spending_food_by_transfer_returns_default_prohibited(layer) -> None:
    assert spending(layer, "SPD-FOOD-01", "PAY-TRANSFER-01")["verdict"] == "prohibited"


def test_evaluate_spending_carryover_action_returns_conditional_with_reason_condition(layer) -> None:
    result = spending(layer, "ACT-CARRYOVER-01")

    assert result["verdict"] == "conditional"
    assert result["target_id"] == "ACT-CARRYOVER-01"
    assert "이월사유" in (result["condition"] or "")


def test_evaluate_spending_overseas_ai_by_card_returns_prohibited(layer) -> None:
    assert spending(layer, "SPD-OVERSEASAISUBSCRIPTION-01", "PAY-CARD-01")["verdict"] == "prohibited"


def test_evaluate_spending_overseas_ai_by_reimbursement_returns_conditional(layer) -> None:
    result = spending(layer, "SPD-OVERSEASAISUBSCRIPTION-01", "PAY-REIMBURSE-01")

    assert result["verdict"] == "conditional"
    assert {e["id"] for e in result["evidence"]} == {"DOC-RECEIPT-01", "DOC-TRANSFER-01"}


def test_evaluate_spending_overseas_ai_without_payment_picks_reimbursement_conditional(layer) -> None:
    result = spending(layer, "SPD-OVERSEASAISUBSCRIPTION-01")

    assert result["verdict"] == "conditional"
    assert result["payment_id"] == "PAY-REIMBURSE-01"


def test_evaluate_spending_food_without_payment_picks_card_allowed(layer) -> None:
    result = spending(layer, "SPD-FOOD-01")

    assert result["verdict"] == "allowed"
    assert result["payment_id"] == "PAY-CARD-01"


def test_evaluate_spending_draft_category_returns_unclear(tmp_path) -> None:
    # draft 지출 항목은 card_verdict가 allowed여도 판정에 쓰지 않는다(의료비를 draft로 되돌린 DB).
    layer = build_variant(tmp_path, draft_ids={"SPD-MEDICAL-01"})
    assert spending(layer, "SPD-MEDICAL-01", "PAY-CARD-01")["verdict"] == "unclear"


def test_evaluate_spending_reviewed_medical_by_card_is_allowed_with_page_8(layer) -> None:
    # 사람 검토(2026-12-03): 8쪽 "주거비, 생활비, 교육비, 의료비 등으로 … 자율적으로 사용 가능"
    result = spending(layer, "SPD-MEDICAL-01", "PAY-CARD-01")
    assert result["verdict"] == "allowed"
    assert {layer.get_object(c)["page"] for c in result["citation_ids"]} >= {8}


def test_evaluate_spending_reviewed_medical_by_transfer_is_prohibited(layer) -> None:
    # 13쪽 현금 사용(계좌이체) 가능 항목 3개에 의료비는 없다
    assert spending(layer, "SPD-MEDICAL-01", "PAY-TRANSFER-01")["verdict"] == "prohibited"


def test_evaluate_spending_reviewed_overbalance_transfer_is_conditional_with_page_18(layer) -> None:
    result = spending(layer, "ACT-OVERBALANCE-01", "PAY-TRANSFER-01")
    assert result["verdict"] == "conditional"
    assert {layer.get_object(c)["page"] for c in result["citation_ids"]} >= {18}


def test_evaluate_spending_with_unknown_target_raises_not_found_and_audits_rejected(layer, audit_path) -> None:
    with pytest.raises(OntologyNotFoundError):
        spending(layer, "SPD-NOTEXIST-01", "PAY-CARD-01")

    rows = audit_rows(audit_path)
    assert [r["status"] for r in rows] == ["rejected"]
    assert rows[0]["action"] == "evaluate_spending"


def test_evaluate_spending_with_program_target_raises_invalid_and_audits_rejected(layer, audit_path) -> None:
    with pytest.raises(OntologyInvalidError):
        spending(layer, "PRG-YOUTH-01", "PAY-CARD-01")

    assert [r["status"] for r in audit_rows(audit_path)] == ["rejected"]


def test_evaluate_spending_with_unknown_target_returns_404_status_code(layer) -> None:
    with pytest.raises(OntologyNotFoundError) as info:
        spending(layer, "SPD-NOTEXIST-01")

    assert info.value.status_code == 404


def test_evaluate_spending_with_program_target_returns_422_status_code(layer) -> None:
    with pytest.raises(OntologyInvalidError) as info:
        spending(layer, "PRG-YOUTH-01")

    assert info.value.status_code == 422


# ---- evaluate_spending: 실제 데이터에 없는 조합(테스트용 인스턴스) ----

FIXTURE_INSTANCES = {
    "objects": [
        {"id": "SPD-NORULE-01", "type": "SpendingCategory", "names": ["규칙 없는 항목"], "group": "테스트",
         "card_verdict": "allowed", "review_status": "reviewed"},
        {"id": "SPD-EXPLICIT-01", "type": "SpendingCategory", "names": ["명시 unclear 항목"], "group": "테스트",
         "card_verdict": "allowed", "review_status": "reviewed"},
        {"id": "PAY-NODEFAULT-01", "type": "PaymentMethod", "names": ["기본값 없는 이체"], "kind": "transfer",
         "review_status": "reviewed"},
        {"id": "PAY-DEFAULT-01", "type": "PaymentMethod", "names": ["기본값 있는 보전"], "kind": "reimbursement",
         "default_verdict": "allowed", "review_status": "reviewed"},
    ],
    "links": [
        {"type": "payment_rule", "from": "SPD-EXPLICIT-01", "to": "PAY-DEFAULT-01", "props": {"verdict": "unclear"}},
    ],
}


@pytest.fixture
def fixture_layer(tmp_path: Path) -> OntologyLayer:
    instances = tmp_path / "instances"
    instances.mkdir()
    (instances / "01_spending.yaml").write_text(
        yaml.safe_dump(FIXTURE_INSTANCES, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    db_path = tmp_path / "ontology.db"
    result = build_ontology_db(SCHEMA_PATH, instances, db_path, tmp_path / "build_audit.db")
    assert result.ok, result.errors
    return OntologyLayer(db_path, tmp_path / "audit.db", handlers=HANDLERS)


def test_evaluate_spending_without_rule_and_without_default_returns_unclear(fixture_layer) -> None:
    assert spending(fixture_layer, "SPD-NORULE-01", "PAY-NODEFAULT-01")["verdict"] == "unclear"


def test_evaluate_spending_without_rule_uses_default_verdict(fixture_layer) -> None:
    assert spending(fixture_layer, "SPD-NORULE-01", "PAY-DEFAULT-01")["verdict"] == "allowed"


def test_evaluate_spending_explicit_unclear_rule_overrides_default_verdict(fixture_layer) -> None:
    assert spending(fixture_layer, "SPD-EXPLICIT-01", "PAY-DEFAULT-01")["verdict"] == "unclear"


# ---- check_loss ----


def test_check_loss_employment_returns_lost_with_bonus_and_report_procedure(layer) -> None:
    result = run(layer, "check_loss", {"event": "employment"})

    assert result["status"] == "lost"
    assert result["loss_reason_id"] == "LOS-EMPLOYMENT-01"
    assert result["report_type"] == "employment_startup"
    assert result["bonus_eligible"] is True
    assert "PRC-LOSSREPORT-01" in result["procedure_ids"]
    assert result["citation_ids"]


def test_check_loss_relocation_returns_lost_without_bonus(layer) -> None:
    result = run(layer, "check_loss", {"event": "relocation"})

    assert result["status"] == "lost"
    assert result["bonus_eligible"] is False
    assert "PRC-LOSSREPORT-01" in result["procedure_ids"]


def test_check_loss_unemployment_benefit_returns_lost_with_other_report_type(layer) -> None:
    result = run(layer, "check_loss", {"event": "unemployment_benefit"})

    assert result["status"] == "lost"
    assert result["loss_reason_id"] == "LOS-UNEMPLOYMENT-01"
    assert result["report_type"] == "other"
    assert result["bonus_eligible"] is False


def test_check_loss_further_education_to_open_university_returns_maintained(layer) -> None:
    result = run(layer, "check_loss", {"event": "further_education", "education_kind": "open_university"})

    assert result["status"] == "maintained"


def test_check_loss_further_education_to_university_returns_lost(layer) -> None:
    result = run(layer, "check_loss", {"event": "further_education", "education_kind": "enrolled"})

    assert result["status"] == "lost"
    assert result["report_type"] == "further_education"


# ---- calc_employment_bonus ----


@pytest.mark.parametrize(
    ("report_date", "amount", "pay_date", "remaining"),
    [
        ("2026-06-12", 750_000, "2026-07-29", 3),   # 9쪽 예시 ①
        ("2026-06-10", 1_000_000, "2026-06-29", 4),  # 10일 경계(이하 → 당월)
        ("2026-06-11", 750_000, "2026-07-29", 3),    # 10일 경계(11일 → 다음 달)
        ("2026-08-05", 500_000, "2026-08-28", 2),    # 2 × 50만 × 50%
        ("2026-09-05", 500_000, "2026-09-29", 1),    # 마지막 회차 전액
        ("2026-04-22", 1_250_000, "2026-05-29", 5),  # 4/21 특례 다음 날
        ("2026-07-15", 500_000, "2026-08-28", 2),    # 회차표 지급일(8/28)
    ],
)
def test_calc_employment_bonus_with_report_date_returns_amount_and_pay_date(
    layer, report_date, amount, pay_date, remaining
) -> None:
    result = run(layer, "calc_employment_bonus", {"report_date": report_date})

    assert result["status"] == "ok"
    assert result["amount"] == amount
    assert result["pay_date"] == pay_date
    assert result["remaining_rounds"] == remaining
    assert result["benefit_id"] == "BEN-BONUS-01"


def test_calc_employment_bonus_july_15_cites_page_9_and_33_august_29_examples(layer) -> None:
    result = run(layer, "calc_employment_bonus", {"report_date": "2026-07-15"})

    assert result["pay_date"] == "2026-08-28"
    assert {"CIT-P09-17", "CIT-P33-05"} <= set(result["citation_ids"])


def test_calc_employment_bonus_after_last_round_returns_none_with_zero(layer) -> None:
    result = run(layer, "calc_employment_bonus", {"report_date": "2026-09-11"})

    assert result["status"] == "none"
    assert result["amount"] == 0


def test_calc_employment_bonus_on_first_round_cutoff_returns_unclear(layer) -> None:
    result = run(layer, "calc_employment_bonus", {"report_date": "2026-04-21"})

    assert result["status"] == "unclear"
    assert result["amount"] is None
    assert result["benefit_id"] == "BEN-BONUS-01"


@pytest.mark.parametrize("report_date", ["2026-03-01", "2026-11-01"])
def test_calc_employment_bonus_outside_april_to_october_raises_invalid(layer, report_date) -> None:
    with pytest.raises(OntologyInvalidError):
        run(layer, "calc_employment_bonus", {"report_date": report_date})


# ---- find_round ----


def test_find_round_in_report_period_returns_round_3(layer) -> None:
    result = run(layer, "find_round", {"date": "2026-07-11"})

    assert result["round_id"] == "RND-R3-01"
    assert result["round_no"] == 3
    assert result["report_start"] == "2026-07-11"
    assert result["report_end"] == "2026-08-10"
    assert result["next_pay_date"] == "2026-07-29"
    assert result["citation_ids"]


def test_find_round_outside_report_period_returns_no_round_and_next_pay_date(layer) -> None:
    result = run(layer, "find_round", {"date": "2026-05-01"})

    assert result["round_id"] is None
    assert result["round_no"] is None
    assert result["next_pay_date"] == "2026-05-29"


def test_find_round_before_april_raises_invalid(layer) -> None:
    with pytest.raises(OntologyInvalidError):
        run(layer, "find_round", {"date": "2026-03-01"})


# ---- explain_exceptions ----


def test_explain_exceptions_record_obligation_includes_extension(layer) -> None:
    result = run(layer, "explain_exceptions", {"object_id": "OBL-RECORD-01"})

    chain = {c["id"]: c for c in result["chain"]}
    assert result["object_id"] == "OBL-RECORD-01"
    assert "EXP-EXTENSION-01" in chain
    assert chain["EXP-EXTENSION-01"]["effect"] == "extend"
    assert "OBL-RECORD-01" in chain["EXP-EXTENSION-01"]["targets"]
    assert "CIT-P24-01" in result["citation_ids"]


def test_explain_exceptions_student_exclusion_includes_open_university(layer) -> None:
    result = run(layer, "explain_exceptions", {"object_id": "EXC-STUDENT-01"})

    chain = {c["id"]: c for c in result["chain"]}
    assert "EXP-OPENUNIV-01" in chain
    assert chain["EXP-OPENUNIV-01"]["effect"] == "allow"


def test_explain_exceptions_object_without_exceptions_returns_empty_chain(layer) -> None:
    assert run(layer, "explain_exceptions", {"object_id": "SPD-FOOD-01"})["chain"] == []


def test_explain_exceptions_with_unknown_id_raises_not_found_and_audits_rejected(layer, audit_path) -> None:
    with pytest.raises(OntologyNotFoundError):
        run(layer, "explain_exceptions", {"object_id": "OBL-NOTEXIST-01"})

    assert [r["status"] for r in audit_rows(audit_path)] == ["rejected"]


# ---- 감사(개인정보) ----


def test_check_eligibility_audit_omits_profile_values(layer, audit_path) -> None:
    run(layer, "check_eligibility", {**BASE_PROFILE, "age": 27, "student_status": "on_leave", "income_band": "gt_50_le_150"})

    rows = audit_rows(audit_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "ok"
    for column in ("input_json", "result_json"):
        text = row[column]
        stored = json.loads(text)
        assert not {"age", "income_band", "student_status", "employment_status"} & set(stored)
        assert "on_leave" not in text
        assert "gt_50_le_150" not in text
        assert "27" not in text
    assert json.loads(row["result_json"])["verdict"] == "prohibited"


@pytest.mark.parametrize(
    ("action", "payload", "key", "allowed"),
    [
        ("check_eligibility", {"age": 25, **BASE_PROFILE}, "verdict", VERDICTS),
        ("check_eligibility", {"age": 18, **BASE_PROFILE}, "verdict", VERDICTS),
        ("evaluate_spending", {"target_id": "SPD-RENT-01", "payment_id": "PAY-TRANSFER-01"}, "verdict", VERDICTS),
        ("evaluate_spending", {"target_id": "SPD-MEDICAL-01"}, "verdict", VERDICTS),
        ("check_loss", {"event": "employment"}, "status", LOSS_STATUSES),
        ("check_loss", {"event": "further_education", "education_kind": "open_university"}, "status", LOSS_STATUSES),
        ("calc_employment_bonus", {"report_date": "2026-06-12"}, "status", BONUS_STATUSES),
        ("calc_employment_bonus", {"report_date": "2026-04-21"}, "status", BONUS_STATUSES),
        ("calc_employment_bonus", {"report_date": "2026-09-11"}, "status", BONUS_STATUSES),
    ],
)
def test_handler_result_status_is_enum_value_in_response_and_audit(layer, audit_path, action, payload, key, allowed) -> None:
    result = run(layer, action, payload)

    assert result[key] in allowed
    assert isinstance(result["citation_ids"], list)
    assert json.loads(audit_rows(audit_path)[-1]["result_json"])[key] in allowed


@pytest.mark.parametrize(
    ("action", "payload"),
    [
        ("check_eligibility", {"age": 25, **BASE_PROFILE}),
        ("evaluate_spending", {"target_id": "SPD-FOOD-01", "payment_id": "PAY-CARD-01"}),
        ("check_loss", {"event": "relocation"}),
        ("calc_employment_bonus", {"report_date": "2026-06-12"}),
        ("find_round", {"date": "2026-07-11"}),
        ("explain_exceptions", {"object_id": "EXC-STUDENT-01"}),
    ],
)
def test_every_handler_result_includes_citation_id_list(layer, action, payload) -> None:
    citation_ids = run(layer, action, payload)["citation_ids"]

    assert isinstance(citation_ids, list)
    assert all(isinstance(c, str) and c.startswith("CIT-") for c in citation_ids)


# ---- 하드코딩 금지 ----


def test_handler_sources_contain_no_object_id_literals() -> None:
    sources = sorted(HANDLERS_DIR.glob("*.py"))
    assert sources, "handlers 패키지가 없다"

    found = {
        path.name: sorted({m.group(0) for m in OBJECT_ID_IN_SOURCE.finditer(path.read_text(encoding="utf-8"))})
        for path in sources
    }

    assert {name: hits for name, hits in found.items() if hits} == {}


# ---- 리뷰 반영: draft 경로, AccountAction × 일괄 금지 결제수단, planned 혜택 ----


def build_variant(tmp_path: Path, *, draft_ids: set[str] = frozenset(), mutate=None) -> OntologyLayer:
    """실제 데이터를 복사해 일부 객체를 draft로 바꾸거나 고친 DB."""
    instances = tmp_path / "variant"
    instances.mkdir()
    for path in sorted(INSTANCES_DIR.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for obj in doc.get("objects") or []:
            if obj["id"] in draft_ids:
                obj["review_status"] = "draft"
        if mutate:
            mutate(path.name, doc)
        (instances / path.name).write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    db_path = tmp_path / "variant.db"
    result = build_ontology_db(SCHEMA_PATH, instances, db_path, tmp_path / "variant_build_audit.db")
    assert result.ok, result.errors
    return OntologyLayer(db_path, tmp_path / "variant_audit.db", handlers=HANDLERS)


def test_check_eligibility_with_draft_veteran_exception_returns_unclear(tmp_path) -> None:
    layer = build_variant(tmp_path, draft_ids={"EXP-VETERAN-01"})

    assert eligibility(layer, age=36, is_veteran=True)["verdict"] == "unclear"


def test_check_eligibility_with_draft_short_term_exception_returns_unclear(tmp_path) -> None:
    layer = build_variant(tmp_path, draft_ids={"EXP-SHORTTERM-01"})

    assert eligibility(layer, employment_status="short_term")["verdict"] == "unclear"


def test_check_eligibility_with_draft_requirement_passed_returns_unclear_not_allowed(tmp_path) -> None:
    layer = build_variant(tmp_path, draft_ids={"REQ-RESIDENCE-01"})

    assert eligibility(layer)["verdict"] == "unclear"


def test_check_eligibility_draft_requirement_failed_still_prohibited_by_reviewed_failure(tmp_path) -> None:
    layer = build_variant(tmp_path, draft_ids={"REQ-RESIDENCE-01"})

    assert eligibility(layer, age=18)["verdict"] == "prohibited"


def test_check_loss_with_draft_reason_returns_unclear(tmp_path) -> None:
    layer = build_variant(tmp_path, draft_ids={"LOS-EMPLOYMENT-01"})

    result = run(layer, "check_loss", {"event": "employment"})
    assert (result["status"], result["bonus_eligible"]) == ("unclear", False)


def test_calc_employment_bonus_with_draft_benefit_returns_unclear(tmp_path) -> None:
    layer = build_variant(tmp_path, draft_ids={"BEN-BONUS-01"})

    result = run(layer, "calc_employment_bonus", {"report_date": "2026-06-12"})
    assert (result["status"], result["amount"]) == ("unclear", None)


def test_find_round_with_draft_round_returns_unclear_status(tmp_path) -> None:
    layer = build_variant(tmp_path, draft_ids={"RND-R3-01"})

    assert run(layer, "find_round", {"date": "2026-07-11"})["status"] == "unclear"
    assert run(layer, "find_round", {"date": "2026-07-11"}) is not None


def test_find_round_with_reviewed_rounds_returns_ok_status(layer) -> None:
    assert run(layer, "find_round", {"date": "2026-07-11"})["status"] == "ok"


def test_evaluate_spending_account_action_with_blanket_prohibited_payment_returns_prohibited(layer) -> None:
    result = spending(layer, "ACT-CARRYOVER-01", "PAY-EASYPAY-01")

    assert (result["verdict"], result["payment_id"]) == ("prohibited", "PAY-EASYPAY-01")


def test_evaluate_spending_account_action_without_payment_keeps_action_verdict(layer) -> None:
    assert spending(layer, "ACT-CARRYOVER-01")["verdict"] == "conditional"


def test_calc_employment_bonus_ignores_planned_benefit_links(tmp_path) -> None:
    def link_planned(name, doc):
        if name.startswith("05_"):
            doc["links"].append({"type": "triggers_benefit", "from": "LOS-EMPLOYMENT-01", "to": "BEN-REWARD-01"})

    layer = build_variant(tmp_path, mutate=link_planned)

    result = run(layer, "calc_employment_bonus", {"report_date": "2026-06-12"})
    assert (result["benefit_id"], result["amount"]) == ("BEN-BONUS-01", 750000)


def test_calc_employment_bonus_without_full_if_remaining_returns_unclear(tmp_path) -> None:
    def drop(name, doc):
        for obj in doc.get("objects") or []:
            if obj["id"] == "BEN-BONUS-01":
                obj.pop("full_if_remaining")

    layer = build_variant(tmp_path, mutate=drop)

    assert run(layer, "calc_employment_bonus", {"report_date": "2026-06-12"})["status"] == "unclear"


def test_check_eligibility_with_draft_exception_omits_condition_and_marks_unknown(tmp_path) -> None:
    # 판정이 unclear인데 "근로계약서 제출 시 가능" 같은 조건 문장이 함께 나가지 않게 한다.
    layer = build_variant(tmp_path, draft_ids={"EXP-SHORTTERM-01"})

    result = eligibility(layer, employment_status="short_term")

    assert result["conditions"] == []
    assert matched(result)["EXP-SHORTTERM-01"] == "unknown"


# ---- 계좌 행위 × 결제수단 규칙(payment_rule, 사용자 결정 2026-12-03) ----


def test_evaluate_spending_overbalance_by_reimbursement_is_prohibited_with_page_18(layer) -> None:
    # 18쪽: 해외 생성형 AI 구독료 외에는 어떤 경우에도 보전 불가
    result = spending(layer, "ACT-OVERBALANCE-01", "PAY-REIMBURSE-01")
    assert result["verdict"] == "prohibited"
    assert result["payment_id"] == "PAY-REIMBURSE-01"
    assert "CIT-P18-01" in result["citation_ids"]


@pytest.mark.parametrize("payment_id", [None, "PAY-CARD-01", "PAY-TRANSFER-01"])
def test_evaluate_spending_overbalance_without_rule_keeps_action_verdict(layer, payment_id) -> None:
    assert spending(layer, "ACT-OVERBALANCE-01", payment_id)["verdict"] == "conditional"


def test_evaluate_spending_account_action_rule_uses_data_not_code(tmp_path) -> None:
    # 규칙 링크를 지우면 계좌 행위의 verdict로 돌아간다(코드에 결제수단 ID·kind를 두지 않았는지 확인)
    def drop_rule(name, doc):
        doc["links"] = [l for l in doc.get("links") or []
                        if not (l["type"] == "payment_rule" and l["from"] == "ACT-OVERBALANCE-01")]

    layer = build_variant(tmp_path, mutate=drop_rule)
    assert spending(layer, "ACT-OVERBALANCE-01", "PAY-REIMBURSE-01")["verdict"] == "conditional"


def test_evaluate_spending_draft_account_action_with_rule_is_unclear(tmp_path) -> None:
    layer = build_variant(tmp_path, draft_ids={"ACT-OVERBALANCE-01"})
    assert spending(layer, "ACT-OVERBALANCE-01", "PAY-REIMBURSE-01")["verdict"] == "unclear"


def test_evaluate_spending_overseas_ai_reimbursement_exception_unchanged(layer) -> None:
    # 해외 생성형 AI 구독료 보전 예외는 지출 항목 쪽 payment_rule이라 영향이 없다
    targets = [o["id"] for o in layer.get_objects("SpendingCategory")
               if any(link["object"]["id"] == "PAY-REIMBURSE-01" for link in layer.links_of(o["id"], "payment_rule"))]
    assert targets
    for target_id in targets:
        assert spending(layer, target_id, "PAY-REIMBURSE-01")["verdict"] in {"allowed", "conditional"}


def test_evaluate_spending_draft_evidence_keeps_verdict_and_marks_draft(tmp_path) -> None:
    # 증빙서류는 판정 근거가 아니라 안내 정보: draft여도 판정은 그대로, evidence[].review_status로만 표시한다.
    variant = build_variant(tmp_path, draft_ids={"DOC-LEASE-01"})
    result = spending(variant, "SPD-RENT-01", "PAY-TRANSFER-01")
    assert result["verdict"] == "conditional"
    evidence = {e["id"]: e for e in result["evidence"]}
    assert evidence["DOC-LEASE-01"]["review_status"] == "draft"
    assert evidence["DOC-TRANSFER-01"]["review_status"] == "reviewed"

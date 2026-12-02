"""⑤ RAG 연결 1~3단계 테스트: 질문 연결(linker) → 판정(layer.run_action) → 답변 작성(answer).

SPEC ⑤: 결론 문장은 verdict 템플릿이고 LLM은 보조 설명만 쓴다. 보조 설명이 결론과 반대면 템플릿만 쓴다.
`unverified_aliases`에 걸리거나, 연결된 객체가 없거나, 판정이 unclear면 None(기존 RAG로 넘김).
근거는 Citation 쪽수와 원문 인용이다.

실제 저장소 데이터(schema.yaml + instances/)를 module scope로 tmp에 빌드해 쓴다.
LLM 자리(link·explain)에는 모두 가짜 callable을 넣는다. 실제 OpenAI는 호출하지 않는다.
범위 밖: /chat 그래프 연결, ONTOLOGY_ENABLED 스위치, eval.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import yaml

from app.api.schemas import Source
from app.core.config import BACKEND_DIR
from app.ontology.handlers import HANDLERS
from app.ontology.layer import OntologyLayer
from app.ontology.loader import build_ontology_db
from app.ontology.rag.answer import OntologyAnswer, compose_answer, guard_explanation
from app.ontology.rag.linker import AliasHit, OntologyLink, alias_hits, build_catalog, to_action_payload
from app.ontology.rag.service import OntologyAnswerer

ONTOLOGY_DIR = BACKEND_DIR / "app" / "ontology"
SCHEMA_PATH = ONTOLOGY_DIR / "schema.yaml"
INSTANCES_DIR = ONTOLOGY_DIR / "instances"

TEMPLATE_ALLOWED = "안내책자 기준으로 가능합니다."
TEMPLATE_CONDITIONAL = "안내책자 기준으로 조건부로 가능합니다."
TEMPLATE_PROHIBITED = "안내책자 기준으로 불가합니다."
UNSAID = "말씀하지 않은 요건"

KEYBOARD_QUESTION = "쿠팡에서 키보드를 구매하려고 하는데 청년수당으로 구매 가능해?"


# ---- fixture ----


@pytest.fixture(scope="module")
def real_db(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("ontology_rag")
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


class FakeLink:
    """link LLM 자리: 호출 기록을 남기고 고정된 OntologyLink를 돌려준다."""

    def __init__(self, link: OntologyLink) -> None:
        self.link = link
        self.calls: list[tuple[str, str]] = []

    def __call__(self, system_prompt: str, question: str) -> OntologyLink:
        self.calls.append((system_prompt, question))
        return self.link


class FakeExplain:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[tuple[str, str]] = []

    def __call__(self, system_prompt: str, user_text: str) -> str:
        self.calls.append((system_prompt, user_text))
        return self.text


def run(layer: OntologyLayer, question: str, link: OntologyLink, explain: FakeExplain | None = None) -> tuple[OntologyAnswer | None, FakeLink]:
    fake = FakeLink(link)
    answerer = OntologyAnswerer(layer, link=fake, explain=explain)
    return answerer.answer(question), fake


def lines(answer: OntologyAnswer) -> list[str]:
    return answer.answer.splitlines()


def audit_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM audit_log ORDER BY id")]
    finally:
        conn.close()


def build_variant(tmp_path: Path, mutate) -> OntologyLayer:
    """실제 데이터를 복사해 일부 값을 고친 DB(코드에 기준값을 박지 않았는지 확인용)."""
    instances = tmp_path / "variant"
    instances.mkdir()
    for path in sorted(INSTANCES_DIR.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        mutate(doc)
        (instances / path.name).write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    db_path = tmp_path / "variant.db"
    result = build_ontology_db(SCHEMA_PATH, instances, db_path, tmp_path / "variant_build_audit.db")
    assert result.ok, result.errors
    return OntologyLayer(db_path, tmp_path / "variant_audit.db", handlers=HANDLERS)


# ---- 1단계: 별칭 정확 일치 (alias_hits) ----


def test_alias_hits_with_verified_name_returns_verified_hit(layer) -> None:
    hits = alias_hits(layer, "카카오페이로 결제해도 돼?")
    assert AliasHit(object_id="PAY-EASYPAY-01", term="카카오페이", verified=True) in hits


def test_alias_hits_with_unverified_alias_returns_unverified_hit(layer) -> None:
    hits = alias_hits(layer, "토스페이로 결제해도 돼?")
    easypay = [h for h in hits if h.object_id == "PAY-EASYPAY-01"]
    assert easypay
    assert all(h.verified is False for h in easypay)
    assert any(h.term == "토스페이" for h in easypay)


def test_alias_hits_without_known_term_returns_empty(layer) -> None:
    assert alias_hits(layer, "쿠팡에서 키보드") == []


def test_alias_hits_with_rent_and_transfer_returns_both_objects(layer) -> None:
    ids = {h.object_id for h in alias_hits(layer, "월세 계좌이체 돼?") if h.verified}
    assert {"SPD-RENT-01", "PAY-TRANSFER-01"} <= ids


# ---- 1단계: LLM 카탈로그 (build_catalog) ----


def test_build_catalog_lists_object_ids_and_names(layer) -> None:
    catalog = build_catalog(layer)
    for object_id in ("SPD-RENT-01", "PAY-TRANSFER-01", "IND-B24-01"):
        assert object_id in catalog
    assert "월세" in catalog


@pytest.mark.parametrize("word", ["prohibited", "allowed", "conditional", "unclear", "card_verdict", "blanket_verdict", "default_verdict"])
def test_build_catalog_excludes_verdict_values(layer, word) -> None:
    assert word not in build_catalog(layer)


# ---- 1단계: LLM 출력 → 액션 입력 (to_action_payload) ----


def test_to_action_payload_with_partial_eligibility_fills_pass_values_and_reports_assumed(layer) -> None:
    out = to_action_payload(layer, OntologyLink(action="check_eligibility", student_status="on_leave"))
    assert out is not None
    action, payload, assumed = out
    assert action == "check_eligibility"
    assert payload["student_status"] == "on_leave"
    assert payload["residence_seoul"] is True
    assert payload["income_band"] == "gt_50_le_150"
    assert payload["employment_status"] == "unemployed"
    assert payload["age"] == 19  # 데이터의 REQ-AGE-01.min_value
    assert {"residence_seoul", "income_band", "employment_status", "age"} <= set(assumed)
    assert "student_status" not in assumed


def test_to_action_payload_with_full_eligibility_assumes_only_exclusion_flags(layer) -> None:
    # 다섯 요건이 다 있어도 제외 대상(flags)을 묻지 않았으면 해당하지 않는다고 확정할 수 없다.
    link = OntologyLink(action="check_eligibility", age=27, residence_seoul=True, income_band="gt_50_le_150",
                        employment_status="unemployed", student_status="none")
    out = to_action_payload(layer, link)
    assert out is not None
    _, payload, assumed = out
    assert payload["age"] == 27
    assert assumed == ["flags"]


def test_to_action_payload_with_flags_given_has_no_assumed(layer) -> None:
    link = OntologyLink(action="check_eligibility", age=27, residence_seoul=True, income_band="gt_50_le_150",
                        employment_status="unemployed", student_status="none", flags=["military"])
    assert to_action_payload(layer, link)[2] == []


def test_to_action_payload_eligibility_omits_none_optional_fields(layer) -> None:
    out = to_action_payload(layer, OntologyLink(action="check_eligibility", age=27))
    assert out is not None
    _, payload, _ = out
    assert "is_veteran" not in payload


def test_to_action_payload_default_age_comes_from_data_not_code(tmp_path) -> None:
    def mutate(doc: dict) -> None:
        for obj in doc.get("objects") or []:
            if obj["id"] == "REQ-AGE-01":
                obj["min_value"] = 20

    variant = build_variant(tmp_path, mutate)
    out = to_action_payload(variant, OntologyLink(action="check_eligibility", student_status="none"))
    assert out is not None
    _, payload, assumed = out
    assert payload["age"] == 20
    assert "age" in assumed


def test_to_action_payload_with_action_none_returns_none(layer) -> None:
    assert to_action_payload(layer, OntologyLink(action="none")) is None


def test_to_action_payload_spending_without_payment_omits_payment_id(layer) -> None:
    out = to_action_payload(layer, OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01"))
    assert out is not None
    action, payload, assumed = out
    assert action == "evaluate_spending"
    assert payload == {"target_id": "SPD-STUDYDEVICES-01"}
    assert assumed == []


def test_to_action_payload_spending_with_payment_keeps_payment_id(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-TRANSFER-01")
    out = to_action_payload(layer, link)
    assert out is not None
    assert out[1] == {"target_id": "SPD-RENT-01", "payment_id": "PAY-TRANSFER-01"}


@pytest.mark.parametrize(
    ("link", "action", "payload"),
    [
        (OntologyLink(action="check_loss", event="employment"), "check_loss", {"event": "employment"}),
        (OntologyLink(action="calc_employment_bonus", report_date="2026-06-12"), "calc_employment_bonus", {"report_date": "2026-06-12"}),
        (OntologyLink(action="find_round", date="2026-07-11"), "find_round", {"date": "2026-07-11"}),
        (OntologyLink(action="explain_exceptions", object_id="OBL-RECORD-01"), "explain_exceptions", {"object_id": "OBL-RECORD-01"}),
    ],
)
def test_to_action_payload_other_actions_map_only_given_fields(layer, link, action, payload) -> None:
    out = to_action_payload(layer, link)
    assert out is not None
    assert out[0] == action
    assert out[1] == payload
    assert out[2] == []


# ---- 3단계: 답변 작성 단위 (compose_answer) ----


def test_compose_answer_with_unclear_returns_none(layer) -> None:
    result = layer.run_action("evaluate_spending", {"target_id": "SPD-MEDICAL-01"})["result"]
    assert compose_answer(layer, "evaluate_spending", result, []) is None


def test_compose_answer_builds_sources_from_citations(layer) -> None:
    result = layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01", "payment_id": "PAY-TRANSFER-01"})["result"]
    answer = compose_answer(layer, "evaluate_spending", result, [])
    assert answer is not None
    assert answer.action == "evaluate_spending"
    assert answer.verdict == "conditional"
    assert answer.sources
    for source in answer.sources:
        assert isinstance(source, Source)
        assert source.type == "pdf"
        assert source.title == "청년수당 참여자 안내책자"
        assert source.chunk_id == "ontology:evaluate_spending"
        assert source.score == 1.0
        assert len(source.excerpt) <= 280
    assert {12, 13} <= {s.page for s in answer.sources}


def test_compose_answer_cites_in_citation_id_order(layer) -> None:
    result = layer.run_action("evaluate_spending", {"target_id": "SPD-RENT-01", "payment_id": "PAY-TRANSFER-01"})["result"]
    answer = compose_answer(layer, "evaluate_spending", result, [])
    assert answer is not None
    cite_lines = [line for line in lines(answer) if line.startswith("- 근거(")]
    expected = []
    for cid in result["citation_ids"]:
        cit = layer.get_object(cid)
        expected.append(f'- 근거({cit["page"]}쪽): "{cit["quote"]}"')
    assert cite_lines == expected
    assert lines(answer)[-1] == expected[-1]


def test_compose_answer_allowed_with_no_assumed_keeps_allowed(layer) -> None:
    payload = {"age": 27, "residence_seoul": True, "income_band": "gt_50_le_150",
               "employment_status": "unemployed", "student_status": "none"}
    result = layer.run_action("check_eligibility", payload)["result"]
    answer = compose_answer(layer, "check_eligibility", result, [])
    assert answer is not None
    assert answer.verdict == "allowed"
    assert answer.answer.startswith(TEMPLATE_ALLOWED)
    assert UNSAID not in answer.answer


# ---- 서비스 엔드투엔드 (가짜 link) ----


def test_answer_keyboard_as_study_device_is_conditional_with_page_31(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01")
    answer, fake = run(layer, KEYBOARD_QUESTION, link)
    assert answer is not None
    assert answer.action == "evaluate_spending"
    assert answer.verdict == "conditional"
    assert answer.answer.startswith(TEMPLATE_CONDITIONAL)
    assert any(line.startswith("- 조건: ") and "사업 취지" in line for line in lines(answer))
    assert any(line.startswith('- 근거(31쪽): "') for line in lines(answer))
    assert 31 in {s.page for s in answer.sources}
    assert len(fake.calls) == 1


def test_answer_link_system_prompt_contains_catalog(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01")
    _, fake = run(layer, KEYBOARD_QUESTION, link)
    system_prompt, question = fake.calls[0]
    assert question == KEYBOARD_QUESTION
    for object_id in ("SPD-STUDYDEVICES-01", "SPD-RENT-01", "PAY-TRANSFER-01"):
        assert object_id in system_prompt


def test_answer_keyboard_with_easy_pay_is_prohibited_with_page_12(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01", payment_id="PAY-EASYPAY-01")
    answer, _ = run(layer, KEYBOARD_QUESTION, link)
    assert answer is not None
    assert answer.verdict == "prohibited"
    assert answer.answer.startswith(TEMPLATE_PROHIBITED)
    assert any(line.startswith("- 근거(12쪽): ") and "간편 결제 불가" in line for line in lines(answer))
    assert 12 in {s.page for s in answer.sources}


def test_answer_rent_by_transfer_lists_required_documents(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-TRANSFER-01")
    answer, _ = run(layer, "월세 계좌이체 돼?", link)
    assert answer is not None
    assert answer.verdict == "conditional"
    assert answer.answer.startswith(TEMPLATE_CONDITIONAL)
    doc_lines = [line for line in lines(answer) if line.startswith("- 필요 서류: ")]
    assert len(doc_lines) == 1
    doc_line = doc_lines[0]
    assert "임대차계약서" in doc_line
    assert "이체확인증" in doc_line
    assert "주민등록등본(해당자만)" in doc_line
    assert "임대차계약서(해당자만)" not in doc_line
    assert "이체확인증(해당자만)" not in doc_line


def test_answer_leave_of_absence_is_prohibited_with_page_7(layer) -> None:
    link = OntologyLink(action="check_eligibility", student_status="on_leave")
    answer, _ = run(layer, "휴학생인데 신청 가능?", link)
    assert answer is not None
    assert answer.action == "check_eligibility"
    assert answer.verdict == "prohibited"
    assert answer.answer.startswith(TEMPLATE_PROHIBITED)
    assert any(line.startswith("- 근거(7쪽): ") for line in lines(answer))
    assert 7 in {s.page for s in answer.sources}
    assert {"residence_seoul", "income_band", "employment_status", "age"} <= set(answer.assumed)


def test_answer_open_university_is_conditional(layer) -> None:
    link = OntologyLink(action="check_eligibility", student_status="open_university")
    answer, _ = run(layer, "방통대 다니는데 신청 가능?", link)
    assert answer is not None
    assert answer.verdict == "conditional"
    assert answer.answer.startswith(TEMPLATE_CONDITIONAL)
    assert any(line.startswith("- 조건: ") for line in lines(answer))


def test_answer_age_only_is_downgraded_to_conditional_with_unsaid_requirements(layer) -> None:
    link = OntologyLink(action="check_eligibility", age=27)
    answer, _ = run(layer, "27살인데 신청 가능?", link)
    assert answer is not None
    assert answer.verdict == "conditional"
    assert answer.answer.startswith(TEMPLATE_CONDITIONAL)
    assert not answer.answer.startswith(TEMPLATE_ALLOWED)
    unsaid = [line for line in lines(answer) if UNSAID in line]
    assert len(unsaid) == 1
    assert unsaid[0].startswith("- ")
    assert unsaid[0].endswith("따로 확인해야 합니다.")
    assert "age" not in answer.assumed


def test_answer_with_only_unverified_alias_returns_none_without_calling_llm(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-EASYPAY-01")
    answer, fake = run(layer, "토스페이로 월세 내도 돼?", link)
    assert answer is None
    assert fake.calls == []


def test_answer_with_unverified_alias_only_question_returns_none_without_calling_llm(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01", payment_id="PAY-EASYPAY-01")
    answer, fake = run(layer, "토스페이로 결제해도 돼?", link)
    assert answer is None
    assert fake.calls == []


def test_answer_when_link_flags_unverified_alias_returns_none(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01", unverified_alias=True)
    answer, fake = run(layer, KEYBOARD_QUESTION, link)
    assert answer is None
    assert len(fake.calls) == 1


def test_answer_with_unknown_object_id_returns_none(layer) -> None:
    answer, _ = run(layer, "이거 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-NOPE-01"))
    assert answer is None


def test_answer_with_invalid_target_type_returns_none(layer) -> None:
    answer, _ = run(layer, "이거 돼?", OntologyLink(action="evaluate_spending", target_id="PRG-YOUTH-01"))
    assert answer is None


def test_answer_with_action_none_returns_none(layer) -> None:
    answer, fake = run(layer, "청년수당 담당자 연락처 알려줘", OntologyLink(action="none"))
    assert answer is None
    assert len(fake.calls) == 1


def test_answer_with_draft_only_category_is_unclear_and_returns_none(layer) -> None:
    answer, _ = run(layer, "병원비도 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-MEDICAL-01"))
    assert answer is None


def test_answer_check_loss_employment_is_lost_and_mentions_report(layer) -> None:
    answer, _ = run(layer, "취업했는데 어떻게 해?", OntologyLink(action="check_loss", event="employment"))
    assert answer is not None
    assert answer.action == "check_loss"
    assert answer.verdict == "lost"
    assert "자격상실신고" in answer.answer
    assert answer.sources


def test_answer_employment_bonus_reports_amount_and_pay_date(layer) -> None:
    link = OntologyLink(action="calc_employment_bonus", report_date="2026-06-12")
    answer, _ = run(layer, "6월 12일에 취업 신고하면 취업성공금 얼마야?", link)
    assert answer is not None
    assert answer.verdict == "ok"
    assert "750,000원" in answer.answer
    assert "2026-07-29" in answer.answer


def test_answer_find_round_reports_round_number(layer) -> None:
    answer, _ = run(layer, "7월 11일이면 몇 회차 기록서야?", OntologyLink(action="find_round", date="2026-07-11"))
    assert answer is not None
    assert answer.verdict == "ok"
    assert "3회차" in answer.answer


def test_answer_find_round_out_of_range_date_returns_none(layer) -> None:
    answer, _ = run(layer, "3월 1일이면 몇 회차야?", OntologyLink(action="find_round", date="2026-03-01"))
    assert answer is None


def test_answer_explain_exceptions_status_ok(layer) -> None:
    link = OntologyLink(action="explain_exceptions", object_id="OBL-RECORD-01")
    answer, _ = run(layer, "기록서 마감 연장 예외 있어?", link)
    assert answer is not None
    assert answer.verdict == "ok"
    assert 24 in {s.page for s in answer.sources}


# ---- 보조 설명 (explain + guard_explanation) ----


def test_answer_appends_consistent_explanation(layer) -> None:
    text = "쿠팡에서는 청년수당 체크카드를 직접 등록해 결제하세요."
    explain = FakeExplain(text)
    link = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01")
    answer, _ = run(layer, KEYBOARD_QUESTION, link, explain=explain)
    assert answer is not None
    assert answer.answer.startswith(TEMPLATE_CONDITIONAL)
    assert answer.answer.endswith("\n\n" + text)
    assert len(explain.calls) == 1


def test_answer_drops_contradicting_explanation_and_keeps_template(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01")
    plain, _ = run(layer, KEYBOARD_QUESTION, link)
    explained, _ = run(layer, KEYBOARD_QUESTION, link, explain=FakeExplain("키보드는 구매할 수 없습니다."))
    assert plain is not None and explained is not None
    assert explained.answer == plain.answer
    assert "구매할 수 없습니다" not in explained.answer
    assert explained.verdict == "conditional"


def test_answer_explain_receives_conclusion_not_question_decision(layer) -> None:
    explain = FakeExplain("체크카드로 결제하세요.")
    link = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01")
    run(layer, KEYBOARD_QUESTION, link, explain=explain)
    _, user_text = explain.calls[0]
    assert TEMPLATE_CONDITIONAL in user_text


@pytest.mark.parametrize(
    ("verdict", "text", "kept"),
    [
        ("allowed", "카드로 결제하면 됩니다.", True),
        ("allowed", "이 항목은 불가합니다.", False),
        ("allowed", "이 항목은 불가능합니다.", False),
        ("conditional", "증빙을 내면 사용할 수 있습니다.", True),
        ("conditional", "키보드는 구매할 수 없습니다.", False),
        ("conditional", "계좌이체는 안 됩니다.", False),
        ("prohibited", "다른 결제수단을 확인해 보세요.", True),
        ("prohibited", "간편결제는 사용이 불가능합니다.", True),
        ("prohibited", "카드로는 결제가 가능합니다.", False),
        ("prohibited", "현금으로는 할 수 있습니다.", False),
    ],
)
def test_guard_explanation_drops_only_opposite_conclusions(verdict, text, kept) -> None:
    assert guard_explanation(verdict, text) == (text if kept else None)


def test_guard_explanation_with_none_text_returns_none() -> None:
    assert guard_explanation("allowed", None) is None


# ---- 감사·결정성 ----


def test_answer_audits_as_agent_without_question_text(layer, audit_path) -> None:
    question = "27살인데 신청 가능?"
    answer, _ = run(layer, question, OntologyLink(action="check_eligibility", age=27))
    assert answer is not None
    rows = audit_rows(audit_path)
    assert rows
    assert {row["actor"] for row in rows} == {"agent"}
    for row in rows:
        for value in row.values():
            if isinstance(value, str):
                assert question not in value
        assert "age" not in row["input_json"]
        assert "income_band" not in row["input_json"]


def test_answer_spending_audit_keeps_only_object_ids(layer, audit_path) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-TRANSFER-01")
    run(layer, "월세 계좌이체 돼?", link)
    rows = audit_rows(audit_path)
    assert [row["actor"] for row in rows] == ["agent"]
    assert "월세 계좌이체" not in rows[0]["input_json"]
    assert "SPD-RENT-01" in rows[0]["input_json"]


def test_answer_is_deterministic_for_same_question(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-TRANSFER-01")
    answers = [run(layer, "월세 계좌이체 돼?", link)[0] for _ in range(3)]
    assert all(a is not None for a in answers)
    assert len({a.answer for a in answers}) == 1
    assert len({tuple((s.page, s.excerpt) for s in a.sources) for a in answers}) == 1


# ---- 리뷰 반영: 결제수단 누락·보조 설명 가드·자격 가정·예외 처리 ----

RENT_NO_PAYMENT = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01")


@pytest.mark.parametrize("question", ["토스 페이로 월세 내도 돼?", "토스페이로월세 내도 돼?"])
def test_answer_with_spaced_unverified_alias_returns_none(layer, question) -> None:
    answer, link = run(layer, question, RENT_NO_PAYMENT)

    assert answer is None
    assert link.calls == []


def test_answer_with_verified_payment_in_question_forces_that_payment(layer) -> None:
    # LLM이 결제수단 칸을 비워도 질문에 확정 결제수단(계좌이체)이 있으면 그 결제수단으로 판정한다.
    answer, _ = run(layer, "계좌이체로 월세 내도 돼?", RENT_NO_PAYMENT)

    assert answer.answer.startswith("안내책자 기준으로 조건부로 가능합니다.")
    assert "필요 서류" in answer.answer


def test_answer_with_llm_payment_different_from_question_payment_returns_none(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-CARD-01")

    assert run(layer, "계좌이체로 월세 내도 돼?", link)[0] is None


def test_answer_with_payment_mentioned_but_not_linked_returns_none(layer) -> None:
    # 데이터에 없는 결제수단(제로페이)을 말했는데 결제수단을 고르지 못하면 판정하지 않는다.
    link = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_mentioned=True)

    assert run(layer, "제로페이로 월세 내도 돼?", link)[0] is None


def test_answer_without_payment_states_assumed_payment_basis(layer) -> None:
    answer, _ = run(layer, KEYBOARD_QUESTION, OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01"))

    assert "- 결제수단: 청년수당 전용 체크카드로 결제할 때 기준입니다." in answer.answer


def test_answer_with_prohibited_verdict_does_not_call_explain(layer) -> None:
    explain = FakeExplain("청년수당 카드로 결제하시면 됩니다.")
    link = OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01", payment_id="PAY-EASYPAY-01")

    answer, _ = run(layer, KEYBOARD_QUESTION, link, explain)

    assert explain.calls == []
    assert "결제하시면 됩니다" not in answer.answer


@pytest.mark.parametrize(
    "text",
    ["결제가 되지 않습니다.", "안 돼요.", "안돼요.", "사용이 제한됩니다.", "인정되지 않습니다.", "허용되지 않습니다.", "구매할 수 없어요.", "쓸 수 없습니다.", "금지되어 있습니다.", "못 써요."],
)
def test_guard_explanation_drops_negative_text_for_positive_verdict(text) -> None:
    assert guard_explanation("allowed", text) is None
    assert guard_explanation("conditional", text) is None


def test_answer_eligibility_without_flags_is_not_allowed_and_cites_requirements(layer) -> None:
    link = OntologyLink(action="check_eligibility", age=26, residence_seoul=True, income_band="gt_50_le_150",
                        employment_status="unemployed", student_status="none")

    answer, _ = run(layer, "26살 서울 미취업 졸업 중위소득 100%인데 신청돼?", link)

    assert answer.verdict == "conditional"
    assert "제외 대상" in answer.answer
    assert {s.page for s in answer.sources} == {7}


def test_answer_with_handler_failure_returns_none(layer, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("handler broke")

    monkeypatch.setitem(layer.handlers, "spending", boom)

    assert run(layer, "월세 계좌이체 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01"))[0] is None


def test_answer_with_missing_db_returns_none(tmp_path) -> None:
    layer = OntologyLayer(tmp_path / "missing.db", tmp_path / "audit.db", HANDLERS)

    assert OntologyAnswerer(layer, FakeLink(RENT_NO_PAYMENT)).answer("월세 내도 돼?") is None


def test_answer_explain_exceptions_shows_names_not_ids_or_enums(layer) -> None:
    answer, _ = run(layer, "나이 요건에 예외 있어?", OntologyLink(action="explain_exceptions", object_id="REQ-AGE-01"))

    assert "EXP-" not in answer.answer and "extend" not in answer.answer
    assert "제대군인" in answer.answer


def test_link_prompt_has_no_example_tuned_to_keyboard_and_year_from_data(layer) -> None:
    prompt = OntologyAnswerer(layer, FakeLink(RENT_NO_PAYMENT)).system_prompt([])

    assert "키보드" not in prompt and "주변기기" not in prompt
    assert "2026년" in prompt  # Program.booklet_year에서 읽는다


def test_answer_check_loss_states_bonus_condition_from_data_with_page_9(layer) -> None:
    answer, _ = run(layer, "취업하면 자격 잃어?", OntologyLink(action="check_loss", event="employment"))

    assert "- 취업성공금 대상입니다." not in answer.answer  # 조건 없이 단정하지 않는다
    assert "- 취업성공금: 조건부 대상(취·창업 유형으로 신고 + 사업 참여 후기 작성)" in answer.answer
    assert 9 in {s.page for s in answer.sources}
    assert any("취,창업" in s.excerpt or "사업 참여 후기" in s.excerpt for s in answer.sources)


def test_answer_check_loss_without_bonus_says_not_eligible(layer) -> None:
    answer, _ = run(layer, "이사하면 자격 잃어?", OntologyLink(action="check_loss", event="relocation"))

    assert "- 취업성공금 대상이 아닙니다." in answer.answer


def test_link_prompt_without_single_program_year_omits_year_line(layer, monkeypatch) -> None:
    import app.ontology.rag.service as service

    monkeypatch.setattr(service, "booklet_year", lambda layer: None)
    prompt = OntologyAnswerer(layer, FakeLink(RENT_NO_PAYMENT)).system_prompt([])

    assert "년 기준 날짜다" not in prompt


@pytest.mark.parametrize("text", ["못해요.", "구매 못합니다."])
def test_guard_explanation_drops_attached_mot_for_positive_verdict(text) -> None:
    assert guard_explanation("allowed", text) is None

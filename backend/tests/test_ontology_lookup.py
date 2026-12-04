"""질문 종류별 담당 — 온톨로지 조회 액션(lookup_objects)·조회 답·안내 답 테스트.

계획: 판정 질문은 온톨로지만 답하고 실패하면 안내 답(확인 불가 + 데이터의 문의처)이다. RAG로 넘기지 않는다.
정보 질문은 온톨로지 조회를 먼저 하고, 실패하면 defer_to_rag로 표시한다.

- 조회 답에 보여줄 속성은 메타데이터(schema.yaml 속성의 label_ko)가 정한다. label_ko가 없으면 보여주지 않는다.
- 조회 대상 타입은 액션 input_schema의 target_types 메타데이터가 정한다(없는 ID 404, 대상 타입 아님 422).
- 문의처는 데이터 링크(Contact contact_for Program)로 찾는다. 코드에 객체 ID·전화번호를 두지 않는다.

실제 저장소 데이터(schema.yaml + instances/)를 module scope로 tmp에 빌드해 쓴다.
LLM 자리(link)에는 가짜 callable을 넣는다. 실제 OpenAI는 호출하지 않는다.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.api.schemas import Source
from app.core.config import BACKEND_DIR
from app.ontology.errors import OntologyInvalidError, OntologyNotFoundError
from app.ontology.handlers import HANDLERS
from app.ontology.layer import OntologyLayer
from app.ontology.loader import build_ontology_db
from app.ontology.rag.answer import OntologyAnswer, compose_guidance_answer, compose_lookup_answer
from app.ontology.rag.linker import AliasHit, OntologyLink, build_catalog
from app.ontology.rag.service import OntologyAnswerer

ONTOLOGY_DIR = BACKEND_DIR / "app" / "ontology"
SCHEMA_PATH = ONTOLOGY_DIR / "schema.yaml"
INSTANCES_DIR = ONTOLOGY_DIR / "instances"

LOOKUP_FIRST_LINE = "안내책자 기준 안내입니다."
GUIDANCE_FIRST_LINE = "안내책자 기준으로 확인할 수 없는 질문입니다."
RECORD_QUESTION = "자기성장기록서 언제 써요?"
LOOKUP_TARGET_TYPES = {
    "Obligation", "Procedure", "Faq", "ScheduleEvent", "PaymentRound", "Contact", "SupportService", "EvidenceDocument", "Benefit",
}
OBJECT_ID_PATTERN = re.compile(r"\b[A-Z]{3}-[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{2}\b")
PHONE_PATTERN = re.compile(r"\d{2,4}-\d{3,4}-\d{4}")


# ---- fixture ----


@pytest.fixture(scope="module")
def real_db(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("ontology_lookup")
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
    """link LLM 자리: 호출 기록을 남기고 고정된 OntologyLink를 돌려준다(또는 예외를 낸다)."""

    def __init__(self, link: OntologyLink | None = None, error: Exception | None = None) -> None:
        self.link = link
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def __call__(self, system_prompt: str, question: str) -> OntologyLink:
        self.calls.append((system_prompt, question))
        if self.error is not None:
            raise self.error
        assert self.link is not None
        return self.link


def run(layer: OntologyLayer, question: str, link: OntologyLink | None = None, error: Exception | None = None) -> tuple[OntologyAnswer, FakeLink]:
    fake = FakeLink(link, error)
    return OntologyAnswerer(layer, link=fake).answer(question), fake


def lines(answer: OntologyAnswer) -> list[str]:
    return answer.answer.splitlines()


def cite_line(layer: OntologyLayer, citation_id: str) -> str:
    citation = layer.get_object(citation_id, include_private=True)
    return f'- 근거({citation["page"]}쪽): "{citation["quote"]}"'


def lookup(layer: OntologyLayer, *object_ids: str) -> dict:
    return layer.run_action("lookup_objects", {"object_ids": list(object_ids)}, actor="agent")["result"]


def build_variant(tmp_path: Path, *, mutate_schema=None, mutate_instances=None) -> OntologyLayer:
    """실제 schema·데이터를 복사해 일부를 고친 DB(코드에 기준을 박지 않았는지 확인용)."""
    schema_doc = yaml.safe_load(SCHEMA_PATH.read_text(encoding="utf-8"))
    if mutate_schema:
        mutate_schema(schema_doc)
    schema_path = tmp_path / "schema.yaml"
    schema_path.write_text(yaml.safe_dump(schema_doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    instances = tmp_path / "variant"
    instances.mkdir()
    for path in sorted(INSTANCES_DIR.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        if mutate_instances:
            mutate_instances(doc)
        (instances / path.name).write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    db_path = tmp_path / "variant.db"
    result = build_ontology_db(schema_path, instances, db_path, tmp_path / "variant_build_audit.db")
    assert result.ok, result.errors
    return OntologyLayer(db_path, tmp_path / "variant_audit.db", handlers=HANDLERS)


def objects_of(doc: dict) -> list[dict]:
    return doc.get("objects") or []


# ---- 메타데이터: label_ko · lookup_objects 액션 ----


def _prop(layer: OntologyLayer, type_name: str, prop_name: str) -> dict:
    types = {t["name"]: t for t in layer.list_types()["object_types"]}
    return next(p for p in types[type_name]["properties"] if p["name"] == prop_name)


@pytest.mark.parametrize(
    ("type_name", "prop_name", "label"),
    [
        ("Obligation", "deadline_text", "기한"),
        ("Procedure", "summary", "요약"),
        ("Faq", "answer", "답변"),
        ("Contact", "phone", "전화"),
        ("Contact", "remark", "안내"),
    ],
)
def test_list_types_with_label_ko_property_exposes_label(layer, type_name, prop_name, label) -> None:
    assert _prop(layer, type_name, prop_name)["label_ko"] == label


def test_list_types_payment_round_report_start_has_label(layer) -> None:
    # 표시 문구는 데이터가 정한다. "작성 시작"이 들어 있으면 된다.
    assert "작성 시작" in (_prop(layer, "PaymentRound", "report_start")["label_ko"] or "")


def test_list_types_without_label_ko_property_has_none_label(layer) -> None:
    assert _prop(layer, "Obligation", "stage")["label_ko"] is None


def test_meta_property_table_stores_label_ko_column(real_db) -> None:
    conn = sqlite3.connect(real_db)
    try:
        row = conn.execute(
            "SELECT label_ko FROM meta_property WHERE object_type = ? AND name = ?", ("Obligation", "deadline_text")
        ).fetchone()
    finally:
        conn.close()
    assert row == ("기한",)


def test_lookup_action_input_schema_lists_target_types(layer) -> None:
    action = next(a for a in layer.list_types()["action_types"] if a["name"] == "lookup_objects")
    spec = action["input_schema"]["object_ids"]
    assert spec["datatype"] == "list"
    assert spec["required"] is True
    assert LOOKUP_TARGET_TYPES <= set(spec["target_types"])


def test_lookup_action_uses_lookup_handler_key() -> None:
    actions = {a["name"]: a for a in yaml.safe_load(SCHEMA_PATH.read_text(encoding="utf-8"))["action_types"]}
    assert actions["lookup_objects"]["handler_key"] == "lookup"
    assert callable(HANDLERS["lookup"])


def test_callcenter_is_linked_as_contact_for_program_in_data(layer) -> None:
    links = layer.links_of("ORG-CALLCENTER-01", "contact_for")
    program = [link for link in links if link["object"]["id"] == "PRG-YOUTH-01"]
    assert len(program) == 1
    assert program[0]["props"].get("topic") == "기타 문의"


# ---- 조회 핸들러 (HANDLERS["lookup"]) ----


def test_lookup_handler_with_record_obligation_returns_labeled_fields(layer) -> None:
    result = lookup(layer, "OBL-RECORD-01")
    assert result["status"] == "ok"
    assert len(result["objects"]) == 1
    obj = result["objects"][0]
    assert obj["id"] == "OBL-RECORD-01"
    assert obj["type"] == "Obligation"
    assert obj["name"] == layer.get_object("OBL-RECORD-01")["names"][0]
    deadline = layer.get_object("OBL-RECORD-01")["deadline_text"]
    assert {"label": "기한", "value": deadline} in obj["fields"]


def test_lookup_handler_omits_properties_without_label_ko(layer) -> None:
    obj = lookup(layer, "OBL-RECORD-01")["objects"][0]
    assert all(field["label"] for field in obj["fields"])
    assert "participation" not in [field["value"] for field in obj["fields"]]
    assert "stage" not in [field["label"] for field in obj["fields"]]


def test_lookup_handler_returns_citation_ids_of_objects(layer) -> None:
    result = lookup(layer, "OBL-RECORD-01")
    expected = [c["id"] for c in layer.get_object("OBL-RECORD-01")["citations"]]
    assert set(expected) <= set(result["citation_ids"])
    assert "CIT-P20-03" in result["citation_ids"]


def test_lookup_handler_keeps_requested_object_order(layer) -> None:
    result = lookup(layer, "PRC-RECORD-01", "OBL-RECORD-01")
    assert [o["id"] for o in result["objects"]] == ["PRC-RECORD-01", "OBL-RECORD-01"]


def test_lookup_handler_with_contact_returns_phone_field(layer) -> None:
    obj = lookup(layer, "ORG-CALLCENTER-01")["objects"][0]
    assert {"label": "전화", "value": layer.get_object("ORG-CALLCENTER-01")["phone"]} in obj["fields"]


def test_lookup_handler_with_unknown_id_raises_not_found(layer) -> None:
    with pytest.raises(OntologyNotFoundError):
        lookup(layer, "OBL-NOPE-01")


def test_lookup_handler_with_non_target_type_raises_invalid(layer) -> None:
    with pytest.raises(OntologyInvalidError):
        lookup(layer, "SPD-RENT-01")


def test_lookup_handler_with_one_bad_id_among_good_raises_not_found(layer) -> None:
    with pytest.raises(OntologyNotFoundError):
        lookup(layer, "OBL-RECORD-01", "OBL-NOPE-01")


def test_lookup_handler_without_object_ids_is_rejected(layer) -> None:
    with pytest.raises(OntologyInvalidError):
        layer.run_action("lookup_objects", {}, actor="agent")


def test_lookup_handler_shows_property_only_when_schema_gives_label(tmp_path) -> None:
    def drop_label(doc: dict) -> None:
        obligation = next(t for t in doc["object_types"] if t["name"] == "Obligation")
        for prop in obligation["properties"]:
            if prop["name"] == "deadline_text":
                prop.pop("label_ko", None)

    variant = build_variant(tmp_path, mutate_schema=drop_label)
    obj = lookup(variant, "OBL-RECORD-01")["objects"][0]
    assert "기한" not in [field["label"] for field in obj["fields"]]


def test_lookup_handler_target_types_come_from_metadata(tmp_path) -> None:
    def drop_contact(doc: dict) -> None:
        action = next(a for a in doc["action_types"] if a["name"] == "lookup_objects")
        targets = action["input_schema"]["object_ids"]["target_types"]
        action["input_schema"]["object_ids"]["target_types"] = [t for t in targets if t != "Contact"]

    variant = build_variant(tmp_path, mutate_schema=drop_contact)
    with pytest.raises(OntologyInvalidError):
        lookup(variant, "ORG-CALLCENTER-01")


# ---- 조회 답 (compose_lookup_answer) ----


def test_compose_lookup_answer_record_obligation_lists_name_label_and_citations(layer) -> None:
    result = lookup(layer, "OBL-RECORD-01")
    answer = compose_lookup_answer(layer, result)
    assert answer is not None
    obj = layer.get_object("OBL-RECORD-01")
    assert answer.kind == "lookup"
    assert answer.verdict == "ok"
    assert answer.action == "lookup_objects"
    assert lines(answer)[0] == LOOKUP_FIRST_LINE
    assert f"- {obj['names'][0]}" in lines(answer)
    assert f"  · 기한: {obj['deadline_text']}" in lines(answer)
    cite_lines = [line for line in lines(answer) if line.startswith("- 근거(")]
    assert cite_lines == [cite_line(layer, cid) for cid in result["citation_ids"]]


def test_compose_lookup_answer_builds_pdf_sources_from_citations(layer) -> None:
    answer = compose_lookup_answer(layer, lookup(layer, "OBL-RECORD-01"))
    assert answer is not None
    assert answer.sources
    for source in answer.sources:
        assert isinstance(source, Source)
        assert source.type == "pdf"
        assert source.title == "청년수당 참여자 안내책자"
        assert source.chunk_id.startswith("ontology:")
        assert len(source.excerpt) <= 280
    assert 20 in {s.page for s in answer.sources}


def test_compose_lookup_answer_hides_ids_and_unlabeled_values(layer) -> None:
    answer = compose_lookup_answer(layer, lookup(layer, "OBL-RECORD-01"))
    assert answer is not None
    assert "participation" not in answer.answer
    assert "OBL-RECORD-01" not in answer.answer
    assert "CIT-" not in answer.answer


def test_compose_lookup_answer_joins_list_values_with_comma(layer) -> None:
    result = {
        "status": "ok",
        "objects": [{"id": "DOC-X-01", "type": "EvidenceDocument", "name": "임대차계약서",
                     "fields": [{"label": "필수 기재 항목", "value": ["임대인", "임차인", "월세 금액"]}]}],
        "citation_ids": [],
    }
    answer = compose_lookup_answer(layer, result)
    assert answer is not None
    assert lines(answer) == [LOOKUP_FIRST_LINE, "- 임대차계약서", "  · 필수 기재 항목: 임대인, 임차인, 월세 금액"]


def test_compose_lookup_answer_with_real_list_property_joins_values(layer) -> None:
    doc = next(d for d in layer.get_objects("EvidenceDocument") if d.get("required_fields"))
    answer = compose_lookup_answer(layer, lookup(layer, doc["id"]))
    assert answer is not None
    assert f"  · 필수 기재 항목: {', '.join(doc['required_fields'])}" in lines(answer)


def test_compose_lookup_answer_with_two_objects_lists_both(layer) -> None:
    answer = compose_lookup_answer(layer, lookup(layer, "OBL-RECORD-01", "PRC-RECORD-01"))
    assert answer is not None
    procedure = layer.get_object("PRC-RECORD-01")
    assert f"- {layer.get_object('OBL-RECORD-01')['names'][0]}" in lines(answer)
    assert f"- {procedure['names'][0]}" in lines(answer)
    assert f"  · 요약: {procedure['summary']}" in lines(answer)


def test_compose_lookup_answer_with_no_objects_returns_none(layer) -> None:
    assert compose_lookup_answer(layer, {"status": "ok", "objects": [], "citation_ids": []}) is None


# ---- 안내 답 (compose_guidance_answer) ----


def test_compose_guidance_answer_without_hits_states_unknown_and_contact(layer) -> None:
    answer = compose_guidance_answer(layer)
    callcenter = layer.get_object("ORG-CALLCENTER-01")
    assert answer.kind == "guidance"
    assert answer.verdict == "unclear"
    assert lines(answer)[0] == GUIDANCE_FIRST_LINE
    contact = f"- 문의: {callcenter['names'][0]} {callcenter['phone']}"
    assert contact in lines(answer)
    assert "1566-3344" in contact


def test_compose_guidance_answer_with_unverified_hit_names_item_and_cites_it(layer) -> None:
    hits = [AliasHit(object_id="PAY-EASYPAY-01", term="토스페이", verified=False)]
    answer = compose_guidance_answer(layer, hits=hits)
    easypay = layer.get_object("PAY-EASYPAY-01")
    assert lines(answer)[0] == GUIDANCE_FIRST_LINE
    assert f"- '토스페이'이(가) {easypay['names'][0]}에 해당하는지는 안내책자만으로 확인할 수 없습니다." in lines(answer)
    assert any(line.startswith("- 근거(12쪽): ") for line in lines(answer))
    assert 12 in {s.page for s in answer.sources}
    term_index = next(i for i, line in enumerate(lines(answer)) if line.startswith("- '토스페이'"))
    contact_index = next(i for i, line in enumerate(lines(answer)) if line.startswith("- 문의: "))
    assert term_index < contact_index  # 문의처는 미확인 표현 안내 뒤에 둔다


def test_compose_guidance_answer_ignores_verified_hits(layer) -> None:
    hits = [AliasHit(object_id="SPD-RENT-01", term="월세", verified=True)]
    answer = compose_guidance_answer(layer, hits=hits)
    assert "'월세'" not in answer.answer


def test_compose_guidance_answer_contact_comes_from_data(tmp_path) -> None:
    def change_phone(doc: dict) -> None:
        for obj in objects_of(doc):
            if obj["id"] == "ORG-CALLCENTER-01":
                obj["phone"] = "1599-0000"

    variant = build_variant(tmp_path, mutate_instances=change_phone)
    answer = compose_guidance_answer(variant)
    name = variant.get_object("ORG-CALLCENTER-01")["names"][0]
    assert f"- 문의: {name} 1599-0000" in lines(answer)
    assert f"- 문의: {name} 1566-3344" not in lines(answer)  # 원문 인용(근거 줄)에는 남을 수 있다


# ---- 연결 (linker) ----


def test_ontology_link_accepts_lookup_objects_with_object_ids() -> None:
    link = OntologyLink(action="lookup_objects", object_ids=["OBL-RECORD-01"], question_type="info")
    assert link.object_ids == ["OBL-RECORD-01"]
    assert link.question_type == "info"


def test_ontology_link_defaults_to_judgment_with_no_object_ids() -> None:
    link = OntologyLink(action="none")
    assert link.question_type == "judgment"
    assert link.object_ids == []


def test_ontology_link_with_unknown_question_type_raises() -> None:
    with pytest.raises(ValidationError):
        OntologyLink(action="none", question_type="chitchat")


@pytest.mark.parametrize("object_id", ["OBL-RECORD-01", "PRC-RECORD-01", "FAQ-P32Q4-01", "ORG-CALLCENTER-01"])
def test_build_catalog_lists_lookup_targets(layer, object_id) -> None:
    catalog = build_catalog(layer)
    assert object_id in catalog
    assert layer.get_object(object_id)["names"][0] in catalog


def test_build_catalog_does_not_include_lookup_values(layer) -> None:
    # ID와 이름만 준다. 조회 값(기한·전화 등)은 목록에 넣지 않는다.
    catalog = build_catalog(layer)
    assert layer.get_object("ORG-CALLCENTER-01")["phone"] not in catalog
    assert layer.get_object("OBL-RECORD-01")["deadline_text"] not in catalog


# ---- 서비스: 정보 질문 (조회 → 실패하면 defer_to_rag) ----

RECORD_LOOKUP = OntologyLink(action="lookup_objects", object_ids=["OBL-RECORD-01"], question_type="info")


def test_answer_record_when_question_returns_lookup_with_deadline_and_page_20(layer) -> None:
    answer, fake = run(layer, RECORD_QUESTION, RECORD_LOOKUP)
    assert answer.kind == "lookup"
    assert answer.verdict == "ok"
    assert lines(answer)[0] == LOOKUP_FIRST_LINE
    assert "매월 11일 ~ 다음달 10일" in answer.answer
    assert any(line.startswith("- 근거(20쪽): ") for line in lines(answer))
    assert 20 in {s.page for s in answer.sources}
    assert "participation" not in answer.answer
    assert len(fake.calls) == 1


def test_answer_lookup_audits_as_agent_without_question_text(layer, audit_path) -> None:
    run(layer, RECORD_QUESTION, RECORD_LOOKUP)
    conn = sqlite3.connect(audit_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(row) for row in conn.execute("SELECT * FROM audit_log ORDER BY id")]
    finally:
        conn.close()
    assert [(row["action"], row["actor"]) for row in rows] == [("lookup_objects", "agent")]
    assert RECORD_QUESTION not in rows[0]["input_json"]


@pytest.mark.parametrize(
    "link",
    [
        OntologyLink(action="lookup_objects", object_ids=[], question_type="info"),
        OntologyLink(action="lookup_objects", object_ids=["OBL-NOPE-01"], question_type="info"),
        OntologyLink(action="none", question_type="info"),
    ],
    ids=["empty_object_ids", "unknown_id", "action_none"],
)
def test_answer_info_question_when_lookup_fails_defers_to_rag(layer, link) -> None:
    answer, _ = run(layer, "계좌 개설은 어떻게 해요?", link)
    assert answer is not None
    assert answer.kind == "defer_to_rag"


# ---- 서비스: 판정 질문 실패 → 안내 답 (RAG로 넘기지 않음) ----


def test_answer_tosspay_rent_returns_guidance_with_page_12_and_contact_without_llm(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-EASYPAY-01")
    answer, fake = run(layer, "토스페이로 월세 내도 돼?", link)
    assert answer.kind == "guidance"
    assert lines(answer)[0] == GUIDANCE_FIRST_LINE
    assert "토스페이" in answer.answer
    assert any(line.startswith("- 근거(12쪽): ") for line in lines(answer))
    assert "1566-3344" in answer.answer
    assert fake.calls == []


def test_answer_judgment_with_unknown_id_returns_guidance(layer) -> None:
    answer, _ = run(layer, "이거 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-NOPE-01"))
    assert answer.kind == "guidance"
    assert lines(answer)[0] == GUIDANCE_FIRST_LINE


def test_answer_when_link_raises_runtime_error_returns_guidance(layer) -> None:
    answer, fake = run(layer, "월세 내도 돼?", error=RuntimeError("llm down"))
    assert answer.kind == "guidance"
    assert len(fake.calls) == 1


def test_answer_when_link_returns_invalid_output_returns_guidance(layer) -> None:
    try:
        OntologyLink.model_validate({"action": "not_an_action"})
    except ValidationError as exc:
        error = exc
    answer, _ = run(layer, "월세 내도 돼?", error=error)
    assert answer.kind == "guidance"


@pytest.mark.parametrize(
    ("question", "link"),
    [
        ("토스페이로 월세 내도 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01")),
        ("계좌이체로 월세 내도 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-CARD-01")),
        ("제로페이로 월세 내도 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_mentioned=True)),
        ("이거 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-NOPE-01")),
        ("이거 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-NOPE-01", question_type="info")),
        ("이거 돼?", OntologyLink(action="none", question_type="judgment")),
        ("키보드 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-STUDYDEVICES-01", unverified_alias=True)),
        ("3월 1일이면 몇 회차야?", OntologyLink(action="find_round", date="2026-03-01")),
    ],
    ids=["unverified_alias", "payment_mismatch", "payment_not_linked", "unknown_id",
         "judgment_action_info_type", "action_none_judgment", "link_flags_unverified", "round_out_of_range"],
)
def test_answer_judgment_failure_never_defers_to_rag(layer, question, link) -> None:
    answer, _ = run(layer, question, link)
    assert answer is not None
    assert answer.kind != "defer_to_rag"
    assert answer.kind == "guidance"
    assert lines(answer)[0] == GUIDANCE_FIRST_LINE


def test_answer_judgment_handler_failure_returns_guidance(layer, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("handler broke")

    monkeypatch.setitem(layer.handlers, "spending", boom)
    answer, _ = run(layer, "월세 계좌이체 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01"))
    assert answer.kind == "guidance"


def test_answer_successful_judgment_has_judgment_kind(layer) -> None:
    link = OntologyLink(action="evaluate_spending", target_id="SPD-RENT-01", payment_id="PAY-TRANSFER-01")
    answer, _ = run(layer, "월세 계좌이체 돼?", link)
    assert answer.kind == "judgment"
    assert answer.verdict == "conditional"


def test_ontology_answer_kind_defaults_to_judgment() -> None:
    assert OntologyAnswer(action="evaluate_spending", verdict="allowed", answer="x", sources=[], assumed=[]).kind == "judgment"


# ---- 하드코딩 금지 ----


@pytest.mark.parametrize("relative", ["handlers/lookup.py", "rag/answer.py"])
def test_lookup_and_guidance_code_has_no_object_ids_or_phone_numbers(relative) -> None:
    source = (ONTOLOGY_DIR / relative).read_text(encoding="utf-8")
    assert OBJECT_ID_PATTERN.findall(source) == []
    assert PHONE_PATTERN.findall(source) == []


@pytest.fixture(scope="module")
def medical_draft_layer(tmp_path_factory) -> OntologyLayer:
    """의료비(SPD-MEDICAL-01)만 draft로 되돌린 DB. 사람 검토 후에도 draft 판정 경로(unclear → 안내 답)를 확인한다."""
    import yaml

    directory = tmp_path_factory.mktemp("medical_draft")
    instances = directory / "instances"
    instances.mkdir()
    for path in sorted(INSTANCES_DIR.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for obj in doc.get("objects") or []:
            if obj["id"] == "SPD-MEDICAL-01":
                obj["review_status"] = "draft"
        (instances / path.name).write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    result = build_ontology_db(SCHEMA_PATH, instances, directory / "ontology.db", directory / "build_audit.db")
    assert result.ok, result.errors
    return OntologyLayer(directory / "ontology.db", directory / "audit.db", handlers=HANDLERS)


def test_answer_draft_category_unclear_never_defers_to_rag(medical_draft_layer) -> None:
    answer, _ = run(medical_draft_layer, "병원비도 돼?", OntologyLink(action="evaluate_spending", target_id="SPD-MEDICAL-01"))
    assert answer.kind == "guidance"
    assert lines(answer)[0] == GUIDANCE_FIRST_LINE


@pytest.mark.parametrize(("object_id", "remark"), [("ORG-CENTERJUNGGU-01", "2026년 개소 예정"), ("ORG-CENTERDDM-01", "2026년 이전 예정")])
def test_lookup_contact_shows_booklet_remark_first(layer, object_id, remark) -> None:
    # 책자 34쪽: 아직 열지 않았거나 옮길 센터는 주소를 확정처럼 보이지 않게 안내를 먼저 보여준다.
    result = layer.run_action("lookup_objects", {"object_ids": [object_id]})["result"]
    fields = result["objects"][0]["fields"]
    assert fields[0] == {"label": "안내", "value": remark}


def test_lookup_does_not_expose_internal_note(layer) -> None:
    # 공통 note는 내부 메모라 조회 답에 나오지 않는다(예: BEN-REWARD-01 "판정에 쓰지 않는다").
    result = layer.run_action("lookup_objects", {"object_ids": ["BEN-REWARD-01"]})["result"]
    assert all(f["label"] != "메모" and "판정에 쓰지" not in str(f["value"]) for f in result["objects"][0]["fields"])

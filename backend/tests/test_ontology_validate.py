import copy
import datetime as dt
import re

import pytest

from app.ontology.schema import (
    ActionTypeDef,
    LinkTypeDef,
    ObjectTypeDef,
    PropertyDef,
    Schema,
)
from app.ontology.validate import Violation, link_id, validate_instances

VERDICTS = ("allowed", "conditional", "prohibited", "unclear")


def prop(name: str, datatype: str, **kwargs) -> PropertyDef:
    return PropertyDef(name=name, datatype=datatype, **kwargs)


def obj_type(name: str, prefix: str, *properties: PropertyDef) -> ObjectTypeDef:
    return ObjectTypeDef(
        name=name,
        prefix=prefix,
        table=f"obj_{name.lower()}",
        label_ko=name,
        properties=tuple(properties),
    )


def link_type(name: str, from_types: tuple[str, ...], to_types: tuple[str, ...], *properties: PropertyDef) -> LinkTypeDef:
    return LinkTypeDef(name=name, from_types=from_types, to_types=to_types, properties=tuple(properties))


@pytest.fixture
def schema() -> Schema:
    object_types = (
        obj_type("Program", "PRG", prop("name", "string"), prop("monthly_amount", "int", min=0), prop("lifetime_once", "bool")),
        obj_type(
            "Requirement",
            "REQ",
            prop("kind", "enum", required=True, allowed=("age", "residence", "income", "employment", "education")),
            prop("min_value", "int"),
            prop("max_value", "int"),
            prop("basis_text", "text"),
        ),
        obj_type("Exclusion", "EXC", prop("order", "int", min=1, max=9)),
        obj_type("Exception", "EXP", prop("effect", "enum", allowed=("allow", "allow_if", "maintain", "extend")), prop("condition", "text")),
        obj_type("SpendingCategory", "SPD", prop("card_verdict", "enum", allowed=VERDICTS), prop("extra", "json")),
        obj_type("PaymentMethod", "PAY", prop("kind", "string")),
        obj_type(
            "Benefit",
            "BEN",
            prop("ratio", "float", min=0.0, max=1.0),
            prop("pay_date", "date"),
        ),
        obj_type("Citation", "CIT", prop("page", "int", required=True, min=1, max=35), prop("quote", "text", required=True)),
    )
    prefixes = "|".join(t.prefix for t in object_types)
    return Schema(
        version="0.1-test",
        booklet_year=2026,
        id_pattern=rf"^({prefixes})-[A-Z0-9]+(-[A-Z0-9]+)*-\d{{2}}$",
        common_properties=(
            prop("names", "list", required=True),
            prop("aliases", "list"),
            prop("unverified_aliases", "list"),
            prop("review_status", "enum", allowed=("draft", "reviewed")),
            prop("note", "text"),
        ),
        object_types=object_types,
        link_types=(
            link_type("has_requirement", ("Program",), ("Requirement",)),
            link_type("exception_of", ("Exception",), ("Requirement", "Exclusion")),
            link_type(
                "payment_rule",
                ("SpendingCategory",),
                ("PaymentMethod",),
                prop("verdict", "enum", required=True, allowed=VERDICTS),
                prop("condition", "text"),
            ),
            link_type("cited_by", ("*",), ("Citation",)),
        ),
        action_types=(
            ActionTypeDef(name="check_eligibility", handler_key="check_eligibility", input_schema={}, description="자격 판정"),
        ),
    )


def base_objects() -> list[dict]:
    return [
        {"id": "PRG-YOUTH-01", "type": "Program", "names": ["청년수당"], "monthly_amount": 500000, "citations": ["CIT-P07-01"]},
        {"id": "REQ-AGE-01", "type": "Requirement", "names": ["나이"], "kind": "age", "min_value": 19, "max_value": 34, "citations": ["CIT-P07-01"]},
        {"id": "EXC-STUDENT-01", "type": "Exclusion", "names": ["재학생"], "order": 4, "citations": ["CIT-P07-01"]},
        {"id": "EXP-OPENUNIV-01", "type": "Exception", "names": ["방송통신대"], "effect": "allow", "citations": ["CIT-P07-01"]},
        {"id": "SPD-RENT-01", "type": "SpendingCategory", "names": ["월세"], "card_verdict": "prohibited", "citations": ["CIT-P13-01"]},
        {"id": "PAY-TRANSFER-01", "type": "PaymentMethod", "names": ["계좌이체"], "citations": ["CIT-P13-01"]},
        {"id": "CIT-P07-01", "type": "Citation", "page": 7, "quote": "만 19~34세"},
        {"id": "CIT-P13-01", "type": "Citation", "page": 13, "quote": "현금 사용(계좌이체)은"},
    ]


def base_links() -> list[dict]:
    return [
        {"type": "has_requirement", "from": "PRG-YOUTH-01", "to": "REQ-AGE-01", "citations": ["CIT-P07-01"]},
        {"type": "exception_of", "from": "EXP-OPENUNIV-01", "to": "EXC-STUDENT-01", "citations": ["CIT-P07-01"]},
        {
            "type": "payment_rule",
            "from": "SPD-RENT-01",
            "to": "PAY-TRANSFER-01",
            "props": {"verdict": "conditional", "condition": "증빙 3종 제출"},
            "citations": ["CIT-P13-01"],
        },
    ]


def find(objects: list[dict], object_id: str) -> dict:
    return next(o for o in objects if o["id"] == object_id)


def codes(violations: list[Violation]) -> set[str]:
    return {v.code for v in violations}


def pairs(violations: list[Violation]) -> set[tuple[str, str]]:
    return {(v.code, v.ref) for v in violations}


# --- 정상 ---


def test_validate_instances_with_valid_data_returns_no_errors_and_no_warnings(schema) -> None:
    errors, warnings = validate_instances(schema, base_objects(), base_links())

    assert errors == []
    assert warnings == []


def test_validate_instances_with_valid_data_does_not_mutate_input(schema) -> None:
    objects, links = base_objects(), base_links()
    before = (copy.deepcopy(objects), copy.deepcopy(links))

    validate_instances(schema, objects, links)

    assert (objects, links) == before


def test_validate_instances_with_citation_without_names_returns_no_errors(schema) -> None:
    # Citation은 공통 속성 required(names)에서 면제된다.
    objects = base_objects()
    assert "names" not in find(objects, "CIT-P07-01")

    errors, _ = validate_instances(schema, objects, base_links())

    assert errors == []


def test_validate_instances_without_review_status_returns_no_errors(schema) -> None:
    # review_status는 기본값 draft라 생략해도 된다.
    objects = base_objects()
    assert all("review_status" not in o for o in objects)

    errors, _ = validate_instances(schema, objects, base_links())

    assert errors == []


@pytest.mark.parametrize("status", ["draft", "reviewed"])
def test_validate_instances_with_allowed_review_status_returns_no_errors(schema, status) -> None:
    objects = base_objects()
    find(objects, "REQ-AGE-01")["review_status"] = status

    errors, _ = validate_instances(schema, objects, base_links())

    assert errors == []


@pytest.mark.parametrize("value", ["2026-07-29", dt.date(2026, 7, 29)])
def test_validate_instances_with_iso_date_string_or_date_object_returns_no_errors(schema, value) -> None:
    objects = base_objects() + [
        {"id": "BEN-BONUS-01", "type": "Benefit", "names": ["취업성공금"], "ratio": 0.5, "pay_date": value, "citations": ["CIT-P07-01"]}
    ]

    errors, _ = validate_instances(schema, objects, base_links())

    assert errors == []


def test_validate_instances_with_json_property_dict_returns_no_errors(schema) -> None:
    objects = base_objects()
    find(objects, "SPD-RENT-01")["extra"] = {"group": "주거비", "limit": [1, 2]}

    errors, _ = validate_instances(schema, objects, base_links())

    assert errors == []


@pytest.mark.parametrize("page", [1, 35])
def test_validate_instances_with_citation_page_at_boundary_returns_no_errors(schema, page) -> None:
    objects = base_objects()
    find(objects, "CIT-P07-01")["page"] = page

    errors, _ = validate_instances(schema, objects, base_links())

    assert errors == []


def test_validate_instances_with_wildcard_link_from_any_type_returns_no_errors(schema) -> None:
    links = base_links() + [{"type": "cited_by", "from": "REQ-AGE-01", "to": "CIT-P07-01"}]

    errors, _ = validate_instances(schema, base_objects(), links)

    assert errors == []


# --- 필수값·허용값·범위·타입 ---


def test_validate_instances_with_missing_names_returns_missing_required(schema) -> None:
    objects = base_objects()
    del find(objects, "REQ-AGE-01")["names"]

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("missing_required", "REQ-AGE-01") in pairs(errors)


def test_validate_instances_with_missing_required_type_property_returns_missing_required(schema) -> None:
    objects = base_objects()
    del find(objects, "REQ-AGE-01")["kind"]

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("missing_required", "REQ-AGE-01") in pairs(errors)


@pytest.mark.parametrize("field", ["page", "quote"])
def test_validate_instances_with_citation_missing_page_or_quote_returns_missing_required(schema, field) -> None:
    objects = base_objects()
    del find(objects, "CIT-P07-01")[field]

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("missing_required", "CIT-P07-01") in pairs(errors)


def test_validate_instances_with_enum_value_outside_allowed_returns_not_allowed(schema) -> None:
    objects = base_objects()
    find(objects, "SPD-RENT-01")["card_verdict"] = "maybe"

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("not_allowed", "SPD-RENT-01") in pairs(errors)


def test_validate_instances_with_unknown_review_status_returns_not_allowed(schema) -> None:
    objects = base_objects()
    find(objects, "REQ-AGE-01")["review_status"] = "approved"

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("not_allowed", "REQ-AGE-01") in pairs(errors)


@pytest.mark.parametrize("page", [0, 36])
def test_validate_instances_with_citation_page_out_of_range_returns_out_of_range(schema, page) -> None:
    objects = base_objects()
    find(objects, "CIT-P07-01")["page"] = page

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("out_of_range", "CIT-P07-01") in pairs(errors)


@pytest.mark.parametrize("ratio", [-0.1, 1.5])
def test_validate_instances_with_float_out_of_range_returns_out_of_range(schema, ratio) -> None:
    objects = base_objects() + [
        {"id": "BEN-BONUS-01", "type": "Benefit", "names": ["취업성공금"], "ratio": ratio, "citations": ["CIT-P07-01"]}
    ]

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("out_of_range", "BEN-BONUS-01") in pairs(errors)


@pytest.mark.parametrize(
    ("object_id", "field", "value"),
    [
        ("CIT-P07-01", "page", "7"),
        ("REQ-AGE-01", "names", "나이"),
        ("PRG-YOUTH-01", "lifetime_once", "yes"),
        ("PRG-YOUTH-01", "monthly_amount", "50만 원"),
    ],
)
def test_validate_instances_with_wrong_value_type_returns_bad_type(schema, object_id, field, value) -> None:
    objects = base_objects()
    find(objects, object_id)[field] = value

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("bad_type", object_id) in pairs(errors)


@pytest.mark.parametrize("value", ["2026/07/29", "7월 29일"])
def test_validate_instances_with_non_iso_date_returns_bad_type(schema, value) -> None:
    objects = base_objects() + [
        {"id": "BEN-BONUS-01", "type": "Benefit", "names": ["취업성공금"], "pay_date": value, "citations": ["CIT-P07-01"]}
    ]

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("bad_type", "BEN-BONUS-01") in pairs(errors)


def test_validate_instances_with_undefined_property_returns_unknown_property(schema) -> None:
    objects = base_objects()
    find(objects, "REQ-AGE-01")["colour"] = "blue"

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("unknown_property", "REQ-AGE-01") in pairs(errors)


# --- ID 규칙·타입 ---


def test_validate_instances_with_lowercase_id_returns_bad_id(schema) -> None:
    objects = base_objects()
    find(objects, "REQ-AGE-01")["id"] = "req-age-1"

    errors, _ = validate_instances(schema, objects, [])

    assert ("bad_id", "req-age-1") in pairs(errors)


def test_validate_instances_with_prefix_of_other_type_returns_prefix_mismatch(schema) -> None:
    objects = base_objects() + [
        {"id": "SPD-AGE-01", "type": "Requirement", "names": ["나이"], "kind": "age", "citations": ["CIT-P07-01"]}
    ]

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("prefix_mismatch", "SPD-AGE-01") in pairs(errors)


def test_validate_instances_with_duplicate_id_returns_duplicate_id(schema) -> None:
    objects = base_objects() + [
        {"id": "REQ-AGE-01", "type": "Requirement", "names": ["연령"], "kind": "age", "citations": ["CIT-P07-01"]}
    ]

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("duplicate_id", "REQ-AGE-01") in pairs(errors)


def test_validate_instances_with_undefined_object_type_returns_unknown_type(schema) -> None:
    objects = base_objects() + [{"id": "REQ-GHOST-01", "type": "Ghost", "names": ["유령"], "citations": ["CIT-P07-01"]}]

    errors, _ = validate_instances(schema, objects, base_links())

    assert "unknown_type" in codes(errors)


# --- 인용 ---


def test_validate_instances_without_citations_key_returns_missing_citation_warning(schema) -> None:
    objects = base_objects()
    del find(objects, "REQ-AGE-01")["citations"]

    errors, warnings = validate_instances(schema, objects, base_links())

    assert errors == []
    assert ("missing_citation", "REQ-AGE-01") in pairs(warnings)


def test_validate_instances_with_empty_citations_returns_missing_citation_warning(schema) -> None:
    objects = base_objects()
    find(objects, "REQ-AGE-01")["citations"] = []

    errors, warnings = validate_instances(schema, objects, base_links())

    assert errors == []
    assert ("missing_citation", "REQ-AGE-01") in pairs(warnings)


def test_validate_instances_with_citation_object_does_not_warn_missing_citation(schema) -> None:
    _, warnings = validate_instances(schema, base_objects(), base_links())

    assert not any(v.ref.startswith("CIT-") for v in warnings)


def test_validate_instances_with_unknown_citation_id_returns_unknown_citation(schema) -> None:
    objects = base_objects()
    find(objects, "REQ-AGE-01")["citations"] = ["CIT-P99-01"]

    errors, _ = validate_instances(schema, objects, base_links())

    assert ("unknown_citation", "REQ-AGE-01") in pairs(errors)


def test_validate_instances_with_link_citing_unknown_citation_returns_unknown_citation(schema) -> None:
    links = base_links()
    links[0]["citations"] = ["CIT-P99-01"]

    errors, _ = validate_instances(schema, base_objects(), links)

    assert "unknown_citation" in codes(errors)


# --- 링크 ---


def test_validate_instances_with_undefined_link_type_returns_unknown_link_type(schema) -> None:
    links = base_links() + [{"type": "related_to", "from": "REQ-AGE-01", "to": "EXC-STUDENT-01"}]

    errors, _ = validate_instances(schema, base_objects(), links)

    assert "unknown_link_type" in codes(errors)


@pytest.mark.parametrize("end", ["from", "to"])
def test_validate_instances_with_missing_link_target_returns_dangling_link(schema, end) -> None:
    links = base_links()
    links[1][end] = "EXC-NOWHERE-01" if end == "to" else "EXP-NOWHERE-01"

    errors, _ = validate_instances(schema, base_objects(), links)

    assert "dangling_link" in codes(errors)


def test_validate_instances_with_link_between_wrong_types_returns_link_type_mismatch(schema) -> None:
    # payment_rule은 SpendingCategory → PaymentMethod만 허용한다.
    links = base_links() + [
        {"type": "payment_rule", "from": "REQ-AGE-01", "to": "CIT-P07-01", "props": {"verdict": "allowed"}}
    ]

    errors, _ = validate_instances(schema, base_objects(), links)

    assert "link_type_mismatch" in codes(errors)


def test_validate_instances_with_wildcard_link_to_wrong_type_returns_link_type_mismatch(schema) -> None:
    links = base_links() + [{"type": "cited_by", "from": "REQ-AGE-01", "to": "EXC-STUDENT-01"}]

    errors, _ = validate_instances(schema, base_objects(), links)

    assert "link_type_mismatch" in codes(errors)


def test_validate_instances_with_link_prop_outside_allowed_returns_not_allowed(schema) -> None:
    links = base_links()
    links[2]["props"]["verdict"] = "maybe"

    errors, _ = validate_instances(schema, base_objects(), links)

    assert "not_allowed" in codes(errors)


def test_validate_instances_with_link_missing_required_prop_returns_missing_required(schema) -> None:
    links = base_links()
    del links[2]["props"]["verdict"]

    errors, _ = validate_instances(schema, base_objects(), links)

    assert "missing_required" in codes(errors)


def test_validate_instances_with_undefined_link_prop_returns_unknown_property(schema) -> None:
    links = base_links()
    links[2]["props"]["weight"] = 3

    errors, _ = validate_instances(schema, base_objects(), links)

    assert "unknown_property" in codes(errors)


# --- 링크 ID ---


def test_link_id_with_same_input_returns_same_id() -> None:
    first = link_id("exception_of", "EXP-OPENUNIV-01", "EXC-STUDENT-01")
    second = link_id("exception_of", "EXP-OPENUNIV-01", "EXC-STUDENT-01")

    assert first == second
    assert re.fullmatch(r"LNK-[0-9a-f]{12}", first)


def test_link_id_with_different_direction_or_type_returns_different_id() -> None:
    base = link_id("exception_of", "EXP-OPENUNIV-01", "EXC-STUDENT-01")

    assert link_id("exception_of", "EXC-STUDENT-01", "EXP-OPENUNIV-01") != base
    assert link_id("cited_by", "EXP-OPENUNIV-01", "EXC-STUDENT-01") != base

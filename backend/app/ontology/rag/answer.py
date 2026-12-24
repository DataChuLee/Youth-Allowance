"""판정 결과를 답변 문장과 출처로 옮긴다.

결론 문장은 판정(verdict·status)으로 고른 고정 템플릿이다. LLM은 보조 설명만 쓰고,
보조 설명이 결론과 반대면 버린다(SPEC ⑤).
답의 종류(kind): judgment(판정) · lookup(정보 조회) · guidance(확인 불가 안내) · defer_to_rag(정보 질문을 기존 RAG에 맡김).
compose_answer가 None이면 판정 불가이고, 서비스가 질문 종류에 따라 안내 답 또는 RAG로 보낸다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.api.schemas import Source
from app.ontology.handlers.common import citation_ids_of

BOOKLET_TITLE = "청년수당 참여자 안내책자"
GUIDANCE_HEADLINE = "안내책자 기준으로 확인할 수 없는 질문입니다."
# 장애일 때 위 문장을 쓰면 책자에 있는 내용도 없는 것처럼 보인다.
OUTAGE_HEADLINE = "일시적인 오류로 답을 확인하지 못했습니다. 잠시 후 다시 질문해 주세요."
VERDICT_SENTENCES = {
    "allowed": "안내책자 기준으로 가능합니다.",
    "conditional": "안내책자 기준으로 조건부로 가능합니다.",
    "prohibited": "안내책자 기준으로 불가합니다.",
}
ASSUMED_LABELS = {
    "age": "나이", "residence_seoul": "거주지", "income_band": "소득", "employment_status": "고용 상태", "student_status": "학적",
    "flags": "제외 대상(기초생활수급·실업급여·유사 사업 참여 등) 해당 여부",
}
REPORT_TYPES = {
    "employment_startup": "취·창업", "other_program": "타사업참여", "enlistment": "입대", "further_education": "진학", "other": "기타",
}


@dataclass
class OntologyAnswer:
    action: str
    verdict: str
    answer: str
    sources: list[Source] = field(default_factory=list)
    assumed: list[str] = field(default_factory=list)
    kind: str = "judgment"


def _sources(citations: list[dict], action: str) -> list[Source]:
    return [
        Source(type="pdf", title=BOOKLET_TITLE, page=int(c["page"]), excerpt=str(c["quote"])[:280],
               chunk_id=f"ontology:{action}", score=1.0)
        for c in citations
    ]


def _evidence_lines(citations: list[dict]) -> list[str]:
    return [f"- 근거({c['page']}쪽): \"{c['quote']}\"" for c in citations]


def _citations(layer, result: dict) -> list[dict]:
    out = []
    for cid in result.get("citation_ids") or []:
        citation = layer.get_object(cid)
        if citation and citation.get("quote"):
            out.append(citation)
    return out


def _evidence_line(layer, result: dict) -> str | None:
    names = []
    # 항상 필요한 서류를 먼저, 해당자만 필요한 서류를 뒤에 둔다.
    items = sorted(result.get("evidence") or [], key=lambda i: i.get("required") == "if_applicable")
    for item in items:
        doc = layer.get_object(item["id"])
        if doc is None:
            continue
        name = (doc.get("names") or [doc["id"]])[0]
        names.append(f"{name}(해당자만)" if item.get("required") == "if_applicable" else name)
    return f"- 필요 서류: {', '.join(names)}" if names else None


def _payment_line(layer, result: dict) -> str | None:
    """결제수단을 말하지 않은 지출 질문: 어떤 결제수단 기준 판정인지 데이터의 이름으로 밝힌다."""
    method = layer.get_object(result["payment_id"]) if result.get("payment_id") else None
    if method is None:
        return None
    return f"- 결제수단: {(method.get('names') or [method['id']])[0]}로 결제할 때 기준입니다."


def _verdict_lines(layer, action: str, result: dict, assumed: list[str], payment_given: bool = True) -> tuple[str, list[str]] | None:
    verdict = result.get("verdict")
    if verdict not in VERDICT_SENTENCES:
        return None
    lines: list[str] = []
    if action == "check_eligibility" and assumed and verdict == "allowed":
        # 질문에 없는 요건은 통과로 가정했으니 확정할 수 없다.
        verdict = "conditional"
    lines.append(VERDICT_SENTENCES[verdict])
    condition = result.get("condition") or "; ".join(result.get("conditions") or [])
    if condition:
        lines.append(f"- 조건: {condition}")
    evidence = _evidence_line(layer, result)
    if evidence:
        lines.append(evidence)
    if action == "evaluate_spending" and not payment_given:
        payment = _payment_line(layer, result)
        if payment:
            lines.append(payment)
    if action == "check_eligibility" and assumed and verdict != "prohibited":
        labels = ", ".join(ASSUMED_LABELS.get(a, a) for a in assumed)
        lines.append(f"- 말씀하지 않은 요건({labels})은 따로 확인해야 합니다.")
    return verdict, lines


def _status_lines(layer, action: str, result: dict, extra: list[str]) -> tuple[str, list[str]] | None:
    """status 판정의 결론 줄. 근거로 더 보여줄 Citation ID는 extra에 담는다."""
    status = result.get("status")
    if action == "check_loss":
        if status == "lost":
            # 책자 사실(신고 시기·성공금 조건)은 코드에 쓰지 않고 데이터(절차 이름·근거 줄)에 맡긴다.
            lines = ["안내책자 기준으로 자격 상실 사유입니다."]
            for pid in result.get("procedure_ids") or []:
                procedure = layer.get_object(pid)
                if procedure:
                    lines.append(f"- 필요한 절차: {(procedure.get('names') or [pid])[0]}")
            if result.get("report_type"):
                lines.append(f"- 신고 유형: {REPORT_TYPES.get(result['report_type'], result['report_type'])}")
            if result.get("bonus_eligible"):
                # 성공금은 조건부 혜택이다. 조건과 근거는 triggers_benefit 링크 데이터에서 읽고, 조건을 못 찾으면 단정하지 않는다.
                for link in layer.links_of(result["loss_reason_id"], "triggers_benefit"):
                    if link["object"].get("status") == "planned":
                        continue
                    condition = link["props"].get("condition")
                    if condition:
                        name = (link["object"].get("names") or ["취업성공금"])[0]
                        lines.append(f"- {name}: 조건부 대상({condition})")
                        extra.extend(link.get("citation_ids") or [])
            else:
                lines.append("- 취업성공금 대상이 아닙니다.")
            return status, lines
        if status == "maintained":
            return status, ["안내책자 기준으로 자격이 유지됩니다."]
        return None
    if action == "calc_employment_bonus":
        if status == "ok":
            return status, [f"안내책자 기준으로 취업성공금은 {result['amount']:,}원이고 {result['pay_date']}에 지급됩니다.",
                            f"- 남은 지급 회차: {result['remaining_rounds']}회"]
        if status == "none":
            return status, ["안내책자 기준으로 남은 지급 회차가 없어 취업성공금은 없습니다."]
        return None
    if action == "find_round":
        if status != "ok":
            return None
        lines = []
        if result.get("round_no"):
            lines.append(f"안내책자 기준으로 {result['round_no']}회차 자기성장기록서 작성 기간({result['report_start']} ~ {result['report_end']})입니다.")
        else:
            lines.append("안내책자 기준으로 자기성장기록서 작성 기간이 아닙니다.")
        if result.get("next_pay_date"):
            lines.append(f"- 다음 지급일: {result['next_pay_date']}")
        return status, lines
    if action == "explain_exceptions":
        chain = result.get("chain") or []
        if not chain:
            return None
        lines = ["안내책자 기준으로 다음 예외가 있습니다."]
        for item in chain:
            exc = layer.get_object(item["id"]) or {}
            name = (exc.get("names") or [""])[0]
            # 객체 ID·enum은 보여주지 않는다. 조건 문장이 없으면 이름만 둔다.
            lines.append(f"- {name}: {item['condition']}" if item.get("condition") else f"- {name}")
        return "ok", lines
    return None


def _requirement_citations(layer) -> list[dict]:
    """자격 판정에 걸린 항목이 없을 때(모두 통과) 근거로 보여줄 신청 요건 근거."""
    ids = [c["id"] for r in layer.get_objects("Requirement") for c in r.get("citations") or []]
    return _citations(layer, {"citation_ids": list(dict.fromkeys(ids))})


def compose_answer(layer, action: str, result: dict, assumed: list[str], payment_given: bool = True) -> OntologyAnswer | None:
    built = _verdict_lines(layer, action, result, assumed, payment_given) if action in ("check_eligibility", "evaluate_spending") else None
    extra: list[str] = []
    if built is None and action not in ("check_eligibility", "evaluate_spending"):
        built = _status_lines(layer, action, result, extra)
    if built is None:
        return None  # 판정 불가: 기존 RAG로 넘긴다
    verdict, lines = built
    ids = list(dict.fromkeys([*(result.get("citation_ids") or []), *extra]))
    citations = _citations(layer, {"citation_ids": ids})
    if action == "check_eligibility" and not citations:
        citations = _requirement_citations(layer)
    lines += _evidence_lines(citations)
    return OntologyAnswer(action=action, verdict=verdict, answer="\n".join(lines), sources=_sources(citations, action),
                          assumed=list(assumed), kind="judgment")


LOOKUP_ACTION = "lookup_objects"
GUIDANCE_ACTION = "guidance"


def _format_value(value) -> str:
    return ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)


# 판정 결론 표현. RAG 답 가드(app/chat/routing.py)와 조회 답 가드가 같은 기준을 쓴다.
# 절차·서류 문장("결제한 내역", "확인할 수 없는", "~할 수 있습니다")은 막지 않고, 쓰기·결제 동사와 붙은 경우만 판정으로 본다.
_SPEND_VERB = r"(사용|쓸|쓰실|구매|구입|결제|살|사실|낼|내실|지출)(하실|할)?\s?수\s?"
VERDICT_PHRASE = re.compile(
    r"가능|불가|" + _SPEND_VERB + r"(있|없)"
    r"|안\s?(됩|돼|되)|허용|금지|(?<!결)제한(됩|되|된)|대상이\s?아닙|인정되지\s?않|해당하지\s?않"
    r"|(해|셔|써|사|내)도\s?(됩|돼|괜찮)|이용(하실|할)?\s?수\s?있|지원됩니다"
    r"|(?<!결)제한\s?업종(입|이|에\s?해당)|(결제|사용|이용|지급)(이|가)?\s?되지\s?않")


def _has_verdict(obj: dict) -> bool:
    return any(VERDICT_PHRASE.search(_format_value(f["value"])) for f in obj.get("fields") or [])


def split_lookup_objects(result: dict, *, strict: bool) -> tuple[list[dict], list[dict]]:
    """조회 객체를 (보여줄 것, 판정 표현 때문에 뺀 것)으로 나눈다. 필드 없는 객체는 둘 다 아니다.

    값 가드(사용자 결정 2026-12-03): 검토 전(draft) 객체의 판정문은 판정 핸들러를 거치지 않은 결론이라 항상 뺀다.
    reviewed 객체의 "불가" 등은 절차 조건이라 정보 질문에는 보여주고, 판정 신호가 있는 질문(strict)에서만 뺀다.
    """
    if result.get("status") != "ok":
        return [], []
    shown, dropped = [], []
    for obj in result.get("objects") or []:
        if not obj.get("fields"):
            continue
        guarded = strict or obj.get("review_status") != "reviewed"
        (dropped if guarded and _has_verdict(obj) else shown).append(obj)
    return shown, dropped


def compose_lookup_answer(layer, result: dict, *, strict: bool = False) -> OntologyAnswer | None:
    """정보 조회 답: 데이터 값(label_ko가 있는 공개 속성)과 근거만으로 만든다. 보여줄 내용이 없으면 None.

    값 가드로 뺀 객체(split_lookup_objects)는 이름·값·근거 모두 싣지 않는다.
    """
    objects, dropped = split_lookup_objects(result, strict=strict)
    if not objects:
        return None
    lines = ["안내책자 기준 안내입니다."]
    for obj in objects:
        lines.append(f"- {obj['name']}" + (" (검토 중인 제도로, 확정되지 않았습니다)" if obj.get("planned") else ""))
        lines += [f"  · {f['label']}: {_format_value(f['value'])}" for f in obj["fields"]]
    if dropped:  # 뺀 객체의 근거는 싣지 않는다
        result = {"citation_ids": citation_ids_of(*(layer.get_object(o["id"]) for o in objects))}
    citations = _citations(layer, result)
    lines += _evidence_lines(citations)
    return OntologyAnswer(action=LOOKUP_ACTION, verdict="ok", answer="\n".join(lines),
                          sources=_sources(citations, LOOKUP_ACTION), kind="lookup")


def _general_contacts(layer) -> list[tuple[dict, list[str]]]:
    """사업 전체 문의처(Program을 가리키는 contact_for 링크). 전화번호는 코드가 아니라 데이터에 있다."""
    contacts = []
    for program in layer.get_objects("Program"):
        for link in layer.links_of(program["id"], "contact_for", reverse=True):
            contacts.append((link["object"], link.get("citation_ids") or []))
    return contacts


def compose_guidance_answer(layer, *, hits=(), headline: str = GUIDANCE_HEADLINE) -> OntologyAnswer:
    """안내책자로 확인할 수 없는 질문의 안내 답. 미확인 표현이면 해당 항목과 근거, 마지막에 데이터의 문의처."""
    lines = [headline]
    citation_ids: list[str] = []
    for hit in hits:
        if hit.verified:
            continue
        target = layer.get_object(hit.object_id)
        if target is None:
            continue
        name = (target.get("names") or [target["id"]])[0]
        lines.append(f"- '{hit.term}'이(가) {name}에 해당하는지는 안내책자만으로 확인할 수 없습니다.")
        citation_ids += [c["id"] for c in target.get("citations") or []]
    citations = _citations(layer, {"citation_ids": list(dict.fromkeys(citation_ids))})
    lines += _evidence_lines(citations)
    # 문의처는 맨 끝에 둔다. 문의처의 근거(7쪽 문의처 표)는 출처에만 넣는다.
    contact_citation_ids: list[str] = []
    for contact, link_citations in _general_contacts(layer):
        name = (contact.get("names") or [contact["id"]])[0]
        lines.append(f"- 문의: {name} {contact.get('phone') or ''}".rstrip())
        contact_citation_ids += link_citations
    contact_citations = _citations(layer, {"citation_ids": [c for c in dict.fromkeys(contact_citation_ids) if c not in citation_ids]})
    return OntologyAnswer(action=GUIDANCE_ACTION, verdict="unclear", answer="\n".join(lines),
                          sources=_sources(citations + contact_citations, GUIDANCE_ACTION), kind="guidance")


def defer_to_rag_answer() -> OntologyAnswer:
    """정보 질문인데 온톨로지 조회로 답하지 못함: 기존 RAG에 맡긴다는 표시(답변 본문 없음)."""
    return OntologyAnswer(action="defer_to_rag", verdict="unclear", answer="", kind="defer_to_rag")


# 긍정 판정(allowed·conditional)에 붙으면 반대 결론으로 보는 표현
NEGATIVE = re.compile(r"불가|수 없|안 ?돼|안 ?됩|되지 않|제한|인정되지 않|허용되지 않|금지|못 |못[하해합]")
# 불가 판정에는 보조 설명을 붙이지 않지만(service), 직접 호출에 대비한 방어용 검사다.
POSITIVE = re.compile(r"가능합니다|할 수 있습니다")


def guard_explanation(verdict: str, text: str | None) -> str | None:
    """보조 설명이 결론과 반대면 버린다. "불가능"은 부정어로만 보고 긍정 판정의 반대로 친다."""
    if not text or not text.strip():
        return None
    body = text.strip()
    if verdict in ("allowed", "conditional") and NEGATIVE.search(body):
        return None
    if verdict == "prohibited" and POSITIVE.search(body.replace("불가능합니다", "")):
        return None
    return body

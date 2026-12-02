"""판정 결과를 답변 문장과 출처로 옮긴다.

결론 문장은 판정(verdict·status)으로 고른 고정 템플릿이다. LLM은 보조 설명만 쓰고,
보조 설명이 결론과 반대면 버린다(SPEC ⑤). 판정 불가(unclear)면 None을 돌려 기존 RAG로 넘길 수 있게 한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.api.schemas import Source

BOOKLET_TITLE = "청년수당 참여자 안내책자"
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
    lines += [f"- 근거({c['page']}쪽): \"{c['quote']}\"" for c in citations]
    sources = [
        Source(type="pdf", title=BOOKLET_TITLE, page=int(c["page"]), excerpt=str(c["quote"])[:280],
               chunk_id=f"ontology:{action}", score=1.0)
        for c in citations
    ]
    return OntologyAnswer(action=action, verdict=verdict, answer="\n".join(lines), sources=sources, assumed=list(assumed))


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

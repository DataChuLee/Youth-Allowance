# 온톨로지 기반 RAG (ontology) TODO
> 이슈: 없음 · SPEC: ./SPEC.md (승인됨 2026-12-02)

## NOW
- [ ] ② DB: `schema.yaml`(메타데이터), SQLAlchemy 메타 테이블, 메타 → 인스턴스 테이블 DDL, 적재 검증(허용값·필수값·ID 규칙·링크 대상·from/to 타입), 감사 DB 분리
- [ ] ② 인스턴스: 책자 7~18쪽(판정 핵심) → 나머지 쪽 순서로 `instances/*.yaml` 작성(`review_status: draft`, rules 검토분은 `reviewed`)

## 다음
- [ ] ③ 범용 API 3개(`/api/v1/ontology/types|objects/{type}|actions/{action}`) + `OntologyLayer`
- [ ] ④ 판정 핸들러 6개(check_eligibility, evaluate_spending, check_loss, calc_employment_bonus, find_round, explain_exceptions)
- [ ] ⑤ RAG 연결(`ONTOLOGY_ENABLED`) + `eval` 비교

## DONE
- 2026-12-02 SPEC 작성·승인. 공개본 안내책자 PDF 35쪽 전체를 읽고 객체 23종·링크 22종·액션 6개 설계

## 적재 상태 (쪽별)
| 쪽 | 상태 |
|---|---|
| 1~5, 7~9, 11~18, 20~24, 26~28, 30~35 | 미적재 |
| 6·10·19·25·29 | 장 표지(적재 대상 아님) |

## 검증 항목
- `venv/Scripts/python.exe -m pytest backend/tests -q` (리눅스: `venv/bin/python`)
- OCR 인용 대조: `Data/`가 있는 로컬에서 Citation 인용이 해당 쪽 OCR 원문에 있는지
- 사용 불가 업종 48개, 회차 6개, 제외 대상 9개, 서울청년센터 수가 책자와 같은지
- 판정 결과가 사람 검토 판정(rules 기준선 포함)과 같은지
- 취업성공금 9쪽 예시(6/12 신고 → 75만 원, 7/29)

## BLOCKER
- OCR 인용 대조는 `Data/upstage_youth_allowance_parse.jsonl`이 있는 로컬에서만 가능(클라우드 세션에는 없음)

## 결정 사항
- 기존 `app/rules`는 수정하지 않고 비교 기준선으로 둔다
- 감사기록은 ID·enum·판정·citation만 남긴다(PRD: 대화 기록 서버 미저장)
- 책자 안 불일치(2026-12-02 재검토): 기록서 기한은 24쪽 예외 조건부 적용, 지급 중단은 놓친 마감 후 첫 지급일부터, 실업급여는 자격 상실(기타 유형), 건강보험료 계좌이체는 conditional(rules 기준선과 다름), 취업성공금 지급일은 회차표 기준 8/28, 1회차 신고 기준일 4/21 특례
- 1차(2026년 4~10월) 일정만 적재, 웹 공고·2차 일정은 범위 밖

## 리뷰 기록
- (없음)

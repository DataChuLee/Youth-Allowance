# 온톨로지 기반 RAG (ontology) TODO
> 이슈: 없음 · SPEC: ./SPEC.md (승인됨 2026-12-02)

## NOW
- [x] ② DB: `schema.yaml`(메타데이터), SQLAlchemy 메타 테이블, 메타 → 인스턴스 테이블 DDL, 적재 검증(허용값·필수값·ID 규칙·링크 대상·from/to 타입), 원자적 재빌드, 감사 DB 분리
- [x] ② 인스턴스: `instances/01~06_*.yaml` 작성(`review_status: draft`, rules 검토분과 질문 7 재검토 6종은 `reviewed`)
- [x] 사람 검토: `review_status: draft` 인스턴스(증빙서류·절차·FAQ·지원 서비스 등)를 검토해 `reviewed`로 바꾼다
  - 2026-12-03 판정 영향 7건 reviewed(검토: 사용자, Claude가 책자 7·8·12·13·18·23·24·28쪽 이미지와 대조): SEL-PRIORITY-01·SEL-LOWINCOME-01·BEN-REWARD-01·CSQ-RESTORE-01·CSQ-MONITORSTOP-01(note "중단될 수 있음", 24쪽 근거 CIT-P24-09 추가)·SPD-MEDICAL-01·ACT-OVERBALANCE-01. 판정 변화: 의료비(결제수단 없음·카드) unclear→allowed, 잔액 초과 이체(없음·카드·계좌이체) unclear→conditional, 잔액 초과 이체 + 보전 unclear→prohibited(reviewer 지적으로 계좌 행위 × 결제수단 payment_rule 추가, 18쪽). 남은 73건은 모두 판정 핸들러가 읽지 않는 안내 정보다. 다음 검토부터 6개 액션 전체 before/after 비교.
  - 2026-12-03 FAQ 21건 reviewed(검토: 사용자, Claude가 책자 30~33쪽 이미지와 대조): 맞는 15건 그대로, 5건은 책자 문장에 맞게 답 수정(P30Q1 4월분 지급·환수 불가, P31Q3 의자, P31Q7 미진행 시 문장, P32Q2 책자에 없는 괄호 삭제, P33Q1 구제 불가·하루 이탈 시 중단), 빠져 있던 31쪽 Q2(개명 시 은행·청년몽땅 개인정보 불일치)를 FAQ-P31Q2-01·CIT-P31Q2-01로 추가. 판정 6개 액션 1,538건 before/after 동일. draft 판정문 경로 테스트는 FAQ만 draft로 되돌린 변형 DB로 유지
  - 2026-12-03 문의처 19곳 reviewed(검토: 사용자, Claude가 책자 26·28·34쪽 이미지와 대조, 34쪽 표는 고해상도로 재확인): 서울광역청년센터·서울시 일자리센터·서울청년센터 17곳의 전화·주소·가까운 역 모두 일치. 일자리센터 주소·운영 시간은 28쪽 문장대로 고침(내친구 서울 서울갤러리 '청년활력소', 월-금 오전 9시-오후 6시(토·일·공휴일 휴무))
  - 문의처 리뷰(✅ 승인) 🟡 반영(사용자 결정): Contact 공개 속성 `remark`(안내) 추가, 중구 "2026년 개소 예정"·동대문 "2026년 이전 예정"을 note에서 옮겨 조회 답 맨 앞에 보임. 💡 남김: 34쪽 Citation 하나를 17개 센터가 같이 씀(OCR 대조 때 확인)
  - 2026-12-03 절차 5·절차 단계 12 reviewed(검토: 사용자, Claude가 책자 9·11·15·20·22·23·24쪽 이미지와 대조): 16건 그대로, STP-EXTENSION-02 증빙을 24쪽대로 "본인 수술·입원 확인서 또는 직계가족·배우자·형제자매 사망확인서"로 고침. 판정 1,538건 before/after 동일
  - 절차 리뷰(✅ 승인) 💡 반영(사용자 결정): PRC-RECORD-01 요약에 "작성 마감일이 공휴일이면 1일씩 지연"(CIT-P20-03) 추가
  - 2026-12-03 증빙 9건 reviewed(검토: 사용자, Claude가 책자 13·14·16·17쪽 이미지와 대조): 7건 그대로, DOC-BILL-01 인정 서류를 14쪽대로 전기·수도·가스별로 나눔(수도는 카카오톡 아님, CIT-P14-13·14 추가), DOC-LOAN-01에 16쪽 상품명 조건('학자금' / '주택'·'전세' 명시, CIT-P16-02·03 추가). 판정 1,538건 verdict·근거 동일, evidence[].review_status만 draft→reviewed(10건). draft 증빙 표시는 변형 DB 테스트로 유지
  - 2026-12-03 일정 5·지원 서비스 3 reviewed(검토: 사용자, Claude가 책자 2·3·5·26·27·28쪽 이미지와 대조): 7건 그대로(사후 설문조사는 책자 "26년 10월 진행"을 10/1~10/31로 저장), SVC-JOBCENTER-01에 28쪽 이용대상(서울시 거주 39세 이하 취업희망자, 첫 상담 시 신분증 지참, CIT-P28-04) 추가
  - 사람 검토 완료: draft 0건(2026-12-03)
- [ ] 로컬에서 OCR 인용 대조 테스트 실행(`test_real_data_citation_quotes_appear_on_cited_booklet_page`), 불일치 인용 수정

## 다음
- [ ] 링크에도 근거 누락 경고(missing_citation) 추가 검토. 명시 링크 다수(blocked_at·requires_evidence·has_step·contact_for)에 citations가 없다
- [ ] 아무도 참조하지 않는 Citation 11개 연결 또는 정리
- [x] ④ 핸들러: `Exception.effect=extend` 구분은 대상 링크로 한다(나이는 Requirement를 가리키는 예외만 봄)
- [ ] ③ API: Windows에서는 서버가 ontology.db를 열고 있으면 `os.replace`가 실패한다. 연결 수명을 짧게 두거나 재빌드 절차(서버 중지)를 문서화
- [x] ③ 범용 API 3개(`/api/v1/ontology/types|objects/{type}|actions/{action}`) + `OntologyLayer`, /health `ontology_db`. 액션 핸들러는 아직 없어 501
- [x] ④ 판정 핸들러 6개(check_eligibility, evaluate_spending, check_loss, calc_employment_bonus, find_round, explain_exceptions)
- [x] ⑤-1~3 질문 연결 → 판정 → 답변 작성(`rag/`): 이름·별칭 일치 + LLM 구조화 출력(ID 목록 안), run_action(actor=agent), 결론 템플릿 + 보조 설명(반대 결론이면 버림), 판정 불가·연결 실패는 None. 로컬 확인 명령 `python -m app.ontology.rag.ask "질문"`
- [x] ⑤-4 /chat 연결 — 질문 종류별 담당(사용자 결정 2026-12-02): 판정 질문은 온톨로지만(실패하면 안내 답, RAG로 안 보냄), 정보 질문은 온톨로지 조회(`lookup_objects`, `label_ko`) → 못 찾으면 기존 RAG(정보 모드, 결론 가드), 인사는 일반 답변. `rag/chat.py`, `routes.py`, /health는 ontology_db 기준. 기존 RAG·rules 코드는 남김(⑥ 기준선). ⑤-5 스위치는 쓰지 않음
- [ ] 공개 배포 시 호출 횟수 제한 검토: `/chat`·`/chat/stream`(질문마다 OpenAI 비용)과 온톨로지 액션 API(호출마다 audit.db에 한 줄, 보존 기간·정리 미정). 로그인 없이도 IP별·전체 한도는 가능, 사용자별 제한은 로그인 도입 여부와 함께 정한다. 보류(2026-12-04)
- [ ] ⑥ `eval`: 구현 후 로컬에서 실제 LLM으로 평가(기존 RAG·rules 경로와 정확도·위험 허용·결론 바뀜 비교). 지표에 경로별 정확도, RAG로 간 비율, 가드 때문에 안내 답으로 바뀐 비율(RAG 답·조회 객체)을 넣는다. API 비용 문제로 보류(2026-12-03)

## DONE
- 2026-12-24 프롬프트를 `rag/prompts.py`로 모으고 이름·버전을 붙임(문구 그대로). 연결 LLM이 실패하면 장애 안내 답(`OntologyAnswerer.outage`)과 경고 로그(`core/SPEC.md`)
- 2026-12-23 챗봇 라우터 `rag/chat.py`를 `app/chat/routing.py`로 이동(이후 기록은 `app/chat/TODO.md`)
- 2026-12-04 PR #7 자동 리뷰 후속: 서버 시작 시 `ontology.db`가 없으면 경고 로그(`main.py` lifespan, 테스트 `test_startup.py`). 확인만 하고 고치지 않은 것: README에 build_db 단계 있음, 답변기 캐시는 요청마다 DB·카탈로그를 새로 읽어 재빌드가 바로 반영됨, 스트림 오류·IndexMissingError 안내 답 테스트 있음. 판정 API는 공개 책자 정보이고 LLM 비용·개인정보 저장이 없어 인증 없이 둔다. 호출 횟수 제한은 보류(사용자 결정 2026-12-04, 사용자별 제한은 로그인이 있어야 가능)
- 2026-12-03 main(PR #8 배포 준비 리팩토링) merge: `.gitignore` 충돌은 두 블록 유지. requirements.txt가 지워져 pyproject에 `sqlalchemy>=2.0` 추가(온톨로지 models·loader가 사용). main.py가 import 시점에 Settings()를 만들어 키 없는 환경(CI는 placeholder가 있어 영향 없음)에서 테스트 수집이 실패하므로 conftest에 가짜 `OPENAI_API_KEY` 기본값(setdefault). 판정 1,538건 변화 없음
- 2026-12-03 문서 개정: `docs/PRD.md`·`docs/architecture.md`·`README.md`에 온톨로지·질문 종류별 담당·상태값 매핑·/health 형식·온톨로지 API·감사 개인정보·빌드 명령 반영
- 2026-12-03 ⑤-4 질문 종류별 담당(`rag/chat.py`, `routes.py`), 조회 답 결론 가드, 판정 표현 보강. 테스트 `test_ontology_chat.py`·`test_ontology_lookup.py`
- 2026-12-02 ⑤-1~3 온톨로지 RAG(`rag/linker.py`·`answer.py`·`service.py`·`ask.py`), 테스트 `test_ontology_rag.py`(가짜 LLM). 확정할 수 없는 표현(unverified_aliases)이 확정 이름으로 따로 잡히지 않으면 판정하지 않음(예: 토스페이로 월세)
- 2026-12-02 ④ 판정 핸들러: `handlers/`, Exclusion·Exception `triggers` 데이터, 핸들러 404·422 통과, 테스트 `test_ontology_handlers.py`
- 2026-12-02 ③ 범용 API: errors·layer·api, 테스트 `test_ontology_layer.py`·`test_ontology_api.py`. 입력 검증 실패 감사에는 위반 종류만 남김(키 이름도 자유 텍스트라 저장 안 함)
- 2026-12-02 ② DB 구현: schema·validate·models·loader·audit·build_db, 테스트 `test_ontology_validate/loader/data.py`
- 2026-12-02 SPEC 작성·승인. 공개본 안내책자 PDF 35쪽 전체를 읽고 객체 23종·링크 22종·액션 6개 설계

## 적재 상태 (쪽별)
| 쪽 | 상태 |
|---|---|
| 2·3·5·7~9·11~18·20·22~24·26~28·30~34 | 적재(2026-12-02, 객체 436·링크 577) |
| 1·35 | 표지·발행 정보(Program.booklet_year로만 반영) |
| 4 | 핵심 질문 인덱스(해당 쪽 객체로 대체, 미적재) |
| 21 | 기록서 작성 항목 세부 안내(STP-RECORD-02로 요약, 세부 미적재) |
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
- 2026-12-03 사람 검토 2차(FAQ 21건) 리뷰(✅ 승인): 21건 책자 일치 확인, reviewed 판정문 FAQ는 판정 질문에서 strict라 안내 답이고 판정 핸들러 결론과 겹치지 않음. 🟡 반영(사용자 결정): P33Q3 취업 기준을 책자처럼 ①② 번호로, P33Q4에 33쪽 지급일 예시 추가. 💡 남김: FAQ 근거 quote를 질문 문장에서 답변 원문으로 바꾸기(OCR 대조 때), 판정문 FAQ와 판정 핸들러 결론 일치 검사 테스트
- 2026-12-03 사람 검토 7건 리뷰(❌→수정): 잔액 초과 이체 + 보전이 conditional(18쪽과 반대) → `payment_rule`을 AccountAction에도 허용하고 판정 3단계에서 계좌 행위 × 결제수단 규칙을 먼저 적용, 데이터 링크 ACT-OVERBALANCE-01 → PAY-REIMBURSE-01 prohibited(CIT-P18-01). 카드 조합은 그대로 conditional(사용자 결정). 해외 AI 보전 예외 불변 테스트
- 2026-12-03 reviewer 🟡 반영: RAG 결론 가드에 "제한 업종입니다"·"(결제|사용|이용|지급)이 되지 않" 추가("반영되지 않습니다"는 제외). 조회 가드로 빠지는 수는 그대로(정보 11·판정 12)
- 2026-12-03 ⑤-4 후속(사용자 결정): 조회 답 결론 가드(판정 표현이 있는 조회 객체 제외·근거 제외, 모두 빠지면 안내 답, RAG 안 감), 판정 표현을 `answer.VERDICT_PHRASE` 하나로(허용형 "~셔도 됩니다·이용하실 수 있습니다·지원됩니다" 추가), 질문 판정 표현 보강(쓸 수 있·낼 수 있·괜찮·되냐·됨?·지원해/되). 리뷰(❌→수정): `제한`·`수 없` 오탐("결제한 내역", "확인할 수 없는")을 좁힘, 값 가드 범위를 draft 객체 + 판정 신호 질문으로 좁힘(정보 질문은 모두 빠지면 RAG 보완), `split_lookup_objects` 하나로 정리, chat.py 안 쓰는 import 제거. 빠지는 조회 객체: 정보 질문 11·판정 신호 질문 12 — 사람 검토 때 FAQ 판정문을 판정 데이터로 옮길지 정한다
- 2026-12-03 ⑤-4 질문 종류별 담당 리뷰(❌→수정). 반영: LLM이 판정 질문을 정보로 잘못 표시하면 RAG로 가던 경로 차단(`may_defer_to_rag`: 판정 대상 확정 이름·판정 표현이 있으면 안내 답, judgment+lookup 실패도 안내 답), RAG 결론 가드 표현 확대(구매 가능·결제할 수 없·안 됩니다·허용·제한·대상이 아닙 등, 일반 "~할 수 있습니다"는 제외), 의도 분류 오류는 정책 질문으로 계속(500 회귀 수정), RAG 스트림 도중 오류는 안내 답(500 대신), 보조 설명 오류는 템플릿만, 별칭 검사는 지금 질문만(`answer(question, link_text=…)`), RAG insufficient_pdf_evidence는 문의처가 있는 안내 답, CLAUDE.md 액션 수 7. 남은 일: draft FAQ 답변이 조회 답에 판정처럼 보일 수 있음(사람 결정), RAG 스트림 버퍼링으로 첫 글자 지연
- 2026-12-02 ⑤-1~3 재검토(❌→수정). 반영: 자격 상실 답변의 취업성공금을 조건 없이 "대상입니다"로 말하던 회귀 → triggers_benefit 링크의 condition과 근거(9쪽)를 데이터에서 읽어 "조건부 대상(…)"으로 표시, 조건을 못 찾으면 단정하지 않음. 연도가 없으면 프롬프트의 연도 줄을 뺌, 보조 설명 부정 표현에 "못하/못해/못합" 추가. 남은 일: LLM 호출 예외(OpenAI 오류·ValidationError)의 None 폴백 범위는 ⑤-4 때 정한다
- 2026-12-02 ⑤-1~3 리뷰(❌→수정). 반영: 결제수단 누락으로 "가능"이 나오던 경로 차단(띄어쓰기 무시 별칭, 질문의 확정 결제수단 강제·불일치 시 판정 안 함, payment_mentioned인데 못 고르면 판정 안 함, 결제수단 기준 줄), 불가 판정에는 보조 설명 없음, 긍정 판정 보조 설명의 부정 표현 확대, 자격: 제외 대상(flags)을 묻지 않았으면 가정으로 보고 allowed를 conditional로 낮춤·통과 시 신청 요건 근거 표시, 판정 단계 AppError는 None, 예외 설명에 ID·enum 대신 이름, 상실 답변의 책자 사실 문장 제거(절차 이름은 데이터에서), 프롬프트 예시 제거·연도는 Program.booklet_year, 나이 요건이 정확히 하나일 때만 기본값
- 2026-12-02 ② DB 리뷰(✅ 승인, 🔴 없음). 반영한 🟡
  - 검증 이후 예외(스키마 오류·쓰기 실패)도 감사 1건(status=error, 예외 종류만) 남김
  - 감사 입력 화이트리스트: target_id·payment_id·object_id(객체 ID 형식일 때만)와 허용된 event만 저장
  - build_db CLI가 OpenAI 키 없이도 ONTOLOGY_DB_PATH·ONTOLOGY_AUDIT_DB_PATH를 따름
  - 스키마 무결성: 테이블·속성 이름 형식, 예약어(id·type·citations, meta_*·link_instance·audit_log), 없는 링크 대상 타입 거부
  - 중복 링크(duplicate_link) 거부, review_status 미기재는 draft로 저장
  - SPD-HEALTH-01 메모를 conditional 결정에 맞게 고치고 증빙 링크에 근거 쪽 추가
  - 데이터 회귀 테스트: 질문 7 재검토 6종 reviewed, 건강보험료 이체 conditional·증빙, 5회차 8/28, rules 대비 바뀐 판정은 건강보험료 이체 1건뿐
- 2026-12-02 후속 재검토(✅ 승인). 반영: 감사 event 값이 문자열이 아니면 버림(TypeError 방지), 감사 기록 실패가 원래 빌드 오류를 가리지 않음, Citation에는 review_status 기본값을 넣지 않음
- 2026-12-02 ③ API 리뷰(❌→수정). 반영: 원문 인용이 Citation 조회·follow=cited_by로 나가던 문제 → 메타데이터 `public: false`, 감사 ok result 화이트리스트, 핸들러 결과가 dict가 아니면 500+error 감사, dict가 아닌 payload도 rejected 감사, Citation 테이블 이름을 메타에서 읽고 요청당 1회, 메타 없는 DB는 503, 액션 입력 float·모르는 datatype 처리, 메타에 없는 타입·필터·링크는 인스턴스 SQL을 실행하지 않음을 테스트로 확인
- 2026-12-02 ③ 재검토(✅ 승인) 후속: 비공개 속성은 필터로도 422, 감사 citation_ids는 객체 ID 목록일 때만 저장(문자열을 글자로 쪼개지 않음), links_of docstring
- 2026-12-02 ④ 리뷰(❌→수정). 반영: draft 예외가 제외·요건을 풀던 문제 → unclear, draft 요건 통과도 unclear(allowed는 모두 reviewed일 때만), 계좌 행위에 결제수단을 주면 일괄 금지(간편결제 등)를 먼저 적용, planned 혜택 제외, 성공금 기준값이 비면 코드 대체값 없이 unclear, find_round에 status(회차 draft면 unclear), 성공금 금액은 round(), draft 경로 테스트 보강, 422 엔드투엔드에 rejected 감사 확인
- 2026-12-02 ④ 재검토(✅ 승인) 후속: draft 예외는 matched effect를 unknown으로 두고 조건 문장을 내보내지 않음, SPEC 액션 표에 find_round status 반영
- ④ 참고(리뷰 💡): 감사 object_ids로 민감한 해당 여부(예: EXC-LIVELIHOOD-01=기초생활수급)를 간접적으로 알 수 있다. 질문 1 결정 범위 안이지만 사람이 알고 넘어갈 것
- ④ 반영: 핸들러 status·verdict는 enum으로 고정(테스트), 감사 RESULT_KEYS에서 citation_ids를 빼 `*_ids` 검사로 통일
- ④ triggers는 책자 사실이 아니라 입력 연결 정보라 review_status는 그대로 둔다. 재학생 제외 triggers에 방통대 재학을 넣었다(제외 후 예외로 풀리는 SPEC 흐름)
- ③ 남은 제안: POST 본문이 JSON 객체가 아니면 FastAPI 422(감사 없음) — 입력 검증에 포함할지 SPEC에서 정하기, 같은 쿼리 키를 여러 번 주면 마지막 값만 씀
- 2026-12-02 근거 목록 리뷰 후속: 공통 속성(names·note 등)은 근거 목록에서 빼고, 값 변환을 `_decode`로 직접 조회와 통일
- 2026-12-02 사용자 결정: 근거에 원문 인용을 함께 준다(SPEC ③에 추가). schema.yaml에서 Citation.quote의 `public: false` 제거, `public` 플래그 기능은 유지. 원문이 사용자에게 보이므로 로컬 OCR 대조 테스트가 더 중요해졌다
- 미반영(다음 절로 이동): 링크 근거 누락 경고, 미참조 Citation, effect=extend 구분, Windows 재빌드

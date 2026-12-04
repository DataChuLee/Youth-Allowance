# 온톨로지 기반 RAG (ontology) SPEC
> 상태: 승인됨 (2026-12-02) · 승인 후 변경 사용자 재확인 완료 (2026-12-02)
> 이슈: 없음 (사용자 대화 요청, 브랜치 `feature/ontology-rag`)

청년수당 안내 책자의 정책 규칙을 **온톨로지(객체·링크·허용값)**로 정의하고 SQLite에 **메타데이터 테이블과 인스턴스 테이블**로 구축한다.
메타데이터만 읽는 **범용 API 3개**로 조회·판정한다. RAG는 이 API를 도구로 써서, 판정은 데이터로 하고 답변 문장만 LLM이 쓴다.

## 왜 (문제)
- 청크 RAG는 답변할 때마다 원문을 새로 해석한다. 그래서 예외 사슬(휴학생 제외 → 단 방통대 가능), 이름이 비슷한 항목(건강보험료 vs 보험료 납부), 조건부 판정(계좌이체는 증빙 시 인정)에서 틀린다([rules/TODO.md](../rules/TODO.md), EXP4·EXP5).
- `app/rules`는 지출·자격 2개 영역의 YAML과 전용 핸들러로 이 문제를 일부 풀었다. 하지만 영역마다 구조와 코드가 따로라 책자 전체로 넓히기 어렵다.
- 그래서 **책자 전체를 하나의 스키마(메타데이터)로 기술**한다. 서버 코드는 메타데이터만 읽고, 타입이 늘어도 바뀌지 않게 한다.

## 무엇을 (요구사항)
흐름: **① 온톨로지 설계 → ② DB(메타·인스턴스·감사) → ③ 범용 API → ④ 판정 핸들러 → ⑤ RAG 연결.** 단계별로 PR을 나눈다.

### ① 온톨로지 설계
**근거**
- 공개본 「2026 서울시 청년수당 참여자 안내책자」(PDF 35쪽, 2026년 4월 발행, 서울광역청년센터)를 1쪽부터 35쪽까지 모두 읽고 설계했다.
- PDF 쪽 번호는 인쇄 쪽 번호와 같다. 7·12·13·31쪽 내용이 기존 `rules` YAML의 인용과 일치하는 것으로 확인했다. 쪽별 커버리지는 아래 표에 있다.

**객체 타입** (23종)
| 타입 | ID 접두사 | 무엇 | 근거 쪽 | 주요 속성 |
|---|---|---|---|---|
| Program | `PRG` | 청년수당 사업 | 7 | name, booklet_year, monthly_amount, max_months, lifetime_once |
| Requirement | `REQ` | 신청 자격 요건(연령·거주·소득·고용·학력) | 7 | kind, min_value, max_value, unit, basis_text |
| Exclusion | `EXC` | 신청 제외 대상 9종 | 7 | order, period_text |
| Exception | `EXP` | 요건·제외·상실·의무의 예외 | 7·9·24 | effect(allow·allow_if·maintain·extend), max_value, condition |
| SimilarProgram | `SIM` | 중복 참여 불가 사업 | 7·9 | agency |
| SelectionRule | `SEL` | 예산 초과 시 우선 선정·정렬 기준 | 7 | priority_order, basis |
| LossReason | `LOS` | 참여 중 자격 상실 사유 | 9·33 | definition, report_type(취·창업·타사업참여·입대·진학·기타) |
| Benefit | `BEN` | 지원금·취업성공금·성과보상금(안) | 7·9·28·30·31·33 | amount, unit, ratio, cutoff_day, full_if_remaining, status(confirmed·planned) |
| PaymentRound | `RND` | 지급 회차 1~6 | 8·20·23 | round_no, pay_date, report_start, report_end, monitoring_start |
| Obligation | `OBL` | 참여자 의무(필수 이행, 자기성장기록서, 근로계약서, 현금 증빙, 상실 신고, 설문) | 5·8·20·22 | stage(pre_selection·participation), frequency, deadline_text |
| Consequence | `CSQ` | 위반 결과(자동 미선정, 지급 중단, 환수, 불인정·복원) | 5·8·9·13·24 | kind, timing |
| SpendingCategory | `SPD` | 지출 항목 | 8·12·13·14·31 | group, card_verdict, condition |
| PaymentMethod | `PAY` | 결제·이용 경로(카드, 계좌이체, 보전, 간편결제, 현금인출, 본인 계좌 이체, 해외결제) | 12·13·18 | kind, blanket_verdict(항목과 무관한 판정, 예: 간편결제 prohibited), default_verdict(payment_rule이 없을 때, 예: 계좌이체·보전 prohibited) |
| RestrictedIndustry | `IND` | 클린카드 사용 불가 48업종 | 12·31 | order |
| AccountAction | `ACT` | 결제가 아닌 계좌 행위(이월, 개인 돈 입금, 잔액 초과 이체) | 8·18·24·31 | verdict, condition |
| EvidenceDocument | `DOC` | 증빙서류와 유효성 기준 | 13·14·16·17·22 | required_fields, validity_rule, rejected_examples |
| Procedure | `PRC` | 절차(계좌 개설, 기록서 작성, 보완, 상실 신고, 기한 연장, 개명·정보 변경) | 9·11·15·20·23·24·30·31 | — |
| ProcedureStep | `STP` | 절차의 단계 | 같음 | order, text, channel(앱·웹·전화·방문·이메일) |
| ScheduleEvent | `EVT` | 연간 일정(예비 선정, 이의제기, 필수 이행 기간, 상실 신고 마감, 설문, 페스타) | 2·3·8·30·31 | start_date, end_date |
| SupportService | `SVC` | 성장지원 프로그램, 페스타, 일자리센터, 청년센터 | 26·27·28·34 | period_text, channel |
| Contact | `ORG` | 문의처·기관(콜센터, 은행, 청년센터 17곳) | 7·11·26·28·34 | remark(안내: 개소·이전 예정 등), phone, email, address, hours, nearest_station |
| Faq | `FAQ` | 자주 하는 질문 | 4·29~33 | question, answer |
| Citation | `CIT` | 책자 근거 | 전체 | page, quote |

모든 객체(Citation 제외)는 공통 속성 `names`(필수), `aliases`, `unverified_aliases`, `review_status`, `note`를 가진다.

**링크 타입** (22종)
| 링크 | from → to | 링크 속성 | 예 |
|---|---|---|---|
| `has_requirement` | Program → Requirement | — | |
| `excludes` | Program → Exclusion | — | |
| `exception_of` | Exception → Requirement·Exclusion·LossReason·Obligation | — | 방통대 → 재학생 제외, 기한 연장 → 기록서 제출 |
| `not_combinable_with` | Program → SimilarProgram | — | |
| `selects_by` | Program → SelectionRule | — | |
| `loses_by` | Program → LossReason | — | |
| `provides` | Program → Benefit | — | |
| `triggers_benefit` | LossReason → Benefit | condition | 취업 신고 → 취업성공금 |
| `has_round` | Program → PaymentRound | — | |
| `requires` | Program·LossReason·SpendingCategory → Obligation | — | 상실 사유 → 즉시 신고 |
| `on_violation` | Obligation → Consequence | timing | 기록서 미제출 → 지급 중단 |
| `payment_rule` | SpendingCategory·AccountAction → PaymentMethod | verdict, condition | 월세 × 계좌이체 → conditional, 잔액 초과 이체 × 보전 → prohibited |
| `requires_evidence` | SpendingCategory → EvidenceDocument | via(PaymentMethod ID), required(always·if_applicable) | 월세 → 주민등록등본(해당자만) |
| `blocked_at` | PaymentMethod → RestrictedIndustry | — | 카드 → 48업종 |
| `belongs_to_industry` | SpendingCategory → RestrictedIndustry | — | 노래방 이용 → 노래방 업종 |
| `has_procedure` | Obligation·LossReason·AccountAction → Procedure | — | |
| `has_step` | Procedure → ProcedureStep | order | |
| `scheduled_as` | Obligation·Procedure → ScheduleEvent·PaymentRound | — | |
| `contact_for` | Contact → 모든 객체 | topic | 신한은행 콜센터 → 계좌 개설 |
| `offers` | Program → SupportService | — | |
| `answers` | Faq → 모든 객체 | — | |
| `cited_by` | 모든 객체 → Citation | — | |

모든 링크는 링크 속성 `citation_ids`로 근거를 가진다. `follow`는 기본이 정방향이고, 역방향은 `follow=^링크명`으로 쓴다(예: Exclusion에서 `follow=^exception_of` → 예외 목록).

**ID 규칙**: `^(PRG|REQ|EXC|EXP|SIM|SEL|LOS|BEN|RND|OBL|CSQ|SPD|PAY|IND|ACT|DOC|PRC|STP|EVT|SVC|ORG|FAQ|CIT)-[A-Z0-9]+(-[A-Z0-9]+)*-\d{2}$`
- 접두사는 객체 타입과 일치해야 한다. 예: `REQ-AGE-01`, `EXC-STUDENT-01`, `EXP-OPENUNIV-01`, `SPD-RENT-01`, `PAY-TRANSFER-01`, `RND-R3-01`, `CIT-P13-02`
- 링크 ID는 `LNK-<12자리 hex>`로, (링크 타입, from, to) 해시로 만든다. 다시 적재해도 같은 ID가 나온다.

**값 타입과 허용값**
| 속성 | 값 |
|---|---|
| verdict | allowed · conditional · prohibited · unclear |
| review_status | draft · reviewed |
| Requirement.kind | age · residence · income · employment · education |
| Exception.effect | allow · allow_if(조건부 허용, 예: 근로계약서 제출 시) · maintain · extend |
| Benefit.status | confirmed · planned |
| Obligation.stage | pre_selection · participation |
| Consequence.kind | not_selected · payment_stopped · clawback · rejected_restore |
| 날짜 | ISO `YYYY-MM-DD` (책자는 2026년 기준) |
| 금액 | 원 단위 정수 |
| Citation.page | 1~35 |
| income_band | le_50 · gt_50_le_150 · gt_150 (책자: 50% 초과 ~ 150% 이하가 대상) |
| employment_status | unemployed · short_term(주 30시간 이하 또는 3개월 이하) · employed |
| student_status | none · enrolled · on_leave · grad_school · open_university(방송통신대·사이버대·학점은행제) · expected_graduate |
| eligibility flags | insured_worker · similar_program · past_participant · basic_livelihood · unemployment_benefit · military |
| check_loss event | employment · startup · further_education · relocation · enlistment · similar_program · unemployment_benefit · voluntary_quit |
| check_loss 출력 status | lost · maintained · unclear |
| PaymentRound 입력 날짜 | 2026-04-01 ~ 2026-10-31 (밖이면 422) |

판정 기준값은 **인스턴스 데이터**에 둔다. 예: 나이 19~34, 제대군인 37, 이체 기본 판정(`PaymentMethod.default_verdict`), 취업성공금 50%, 10일 기준일, 일일 이체 한도 100만 원.
`Benefit.status=planned`(2027 성과보상금(안))는 판정에 쓰지 않는다. 답변할 때는 "검토 중"으로만 안내한다.

**취업성공금 계산** (9·33쪽)
0. 신고일이 4/21 이하면 1회차 특례(30·31쪽)로 미참여 처리이고, 금액은 unclear다.
1. 지급일 D: 신고일이 그 달 10일 이하면 그 달의 회차 지급일, 11일 이상이면 다음 달의 회차 지급일이다.
2. 남은 회차 = 6 − (지급일이 D보다 앞선 회차 수)
3. 금액: 남은 회차가 1이면 50만 원 전액, 2 이상이면 남은 회차 × 50만 원 × 50%다. D가 6회차 지급일보다 뒤면 0원이다(지급할 회차 없음).
- 예(9쪽 예시 ①): 6/12 신고 → D=7/29, 앞선 회차 3개(4/29·5/29·6/29) → 남은 3회 → 75만 원
- 전제: 지급일 D 전 회차는 모두 지급됐다고 본다. 지급 중단 이력은 입력으로 받지 않는다.
- 지급 조건: 신고 유형이 취·창업이어야 하고, 사업 참여 후기를 작성해야 한다(9쪽).

**액션** (모두 읽기 전용 판정·계산)
| 액션 | 입력 | 출력 | 근거 쪽 |
|---|---|---|---|
| `check_eligibility` | age, is_veteran, residence_seoul(false면 비거주 제외 대상과 같은 효과), income_band, employment_status, student_status, flags(enum 목록) | verdict, 걸린 요건·제외·예외 ID, 남은 조건 | 7 |
| `evaluate_spending` | target_id(SPD·IND·ACT), payment_id(AccountAction이면 생략) | verdict, condition, 필요한 증빙 ID | 8·12·13·14·16·17·18·31 |
| `check_loss` | event, education_kind(student_status 값) | status(lost·maintained·unclear), 신고 유형, 신고 절차 ID, 취업성공금 대상 여부 | 9·33 |
| `calc_employment_bonus` | report_date(2026-04-01~10-31) | 금액, 지급일, 남은 회차 | 8·9·20·23·33 |
| `find_round` | date | 해당 회차, 기록서 작성 기간, 다음 지급일, status(ok·unclear) | 8·20·23 |
| `explain_exceptions` | object_id | 예외 사슬(대상 → 예외 → 효과) | 전체 |

**쪽별 커버리지** (적재 상태는 TODO.md에서 관리한다)
| 쪽 | 내용 | 주요 타입 |
|---|---|---|
| 1·35 | 표지·발행 정보 | Program(booklet_year) |
| 2·3 | 연간 일정(4~10월) | ScheduleEvent, PaymentRound |
| 4 | 핵심 질문 인덱스 | Faq |
| 5 | 목차, 예비·최종 선정자 필수 이행 | Obligation, Consequence |
| 6·10·19·25·29 | 장 표지 | (없음) |
| 7 | 개요, 자격, 제외, 유사 사업, 우선 선정, 문의처 | Program, Benefit, Requirement, Exclusion, Exception, SimilarProgram, SelectionRule, Contact |
| 8 | 지원금 사용 유의, 의무, 회차, 참여 기간 | SpendingCategory, Obligation, PaymentRound, AccountAction |
| 9 | 자격 상실, 신고, 취업성공금 | LossReason, Exception, Procedure, Benefit, Consequence |
| 11 | 계좌 개설, 한도제한계좌 | Procedure, ProcedureStep, Contact |
| 12 | 사용 가능·불가 항목, 48업종 | SpendingCategory, PaymentMethod, RestrictedIndustry |
| 13 | 계좌이체 허용 항목과 증빙 | PaymentMethod, payment_rule, requires_evidence, EvidenceDocument, Consequence |
| 14·16 | 증빙 유효성 기준 | EvidenceDocument |
| 15 | 이체확인증 발급 방법 | Procedure |
| 17 | 불인정 증빙 예시 | EvidenceDocument, Consequence |
| 18 | 잔액 초과 이체, 해외 AI 보전 | AccountAction, payment_rule |
| 20~22 | 자기성장기록서 작성 | Obligation, Procedure, PaymentRound |
| 23·24 | 보완, 복원, 기한 연장, 이월 | PaymentRound, Procedure, Exception, Consequence, AccountAction |
| 26~28 | 성장지원·페스타·일자리센터·성과보상제(안) | SupportService, Contact, Benefit(planned) |
| 30 | FAQ 개인정보 변경 | Faq, Procedure, ScheduleEvent |
| 31 | FAQ 계좌·지원금 사용 | Faq, SpendingCategory, RestrictedIndustry, AccountAction, Procedure, ScheduleEvent |
| 32 | FAQ 시스템·기록서 | Faq, Obligation, Consequence |
| 33 | FAQ 자격 상실·종료 | Faq, LossReason, Benefit |
| 34 | 서울청년센터 17곳 | Contact |

**책자 안의 불일치와 판정** (2026-12-02 재검토. 해당 쪽을 확대해 다시 읽고 판단을 고쳤다. 판정은 질문 7 "재검토 후 결정"에 따른다)
| 주제 | 책자 내용 | 판정 |
|---|---|---|
| 기록서 제출 기한 | 20쪽 "(예외 없음, 연장 없음)" ↔ 24쪽 "제출 기한 연장(예외적 허용)" | 일반 원칙과 명시된 예외다. 24쪽 조건(본인 수술·입원 또는 직계가족·배우자·형제자매 사망, 마감 후 2일 이내 신청, 발생일이 마감 기준 2주 이내)을 만족할 때만 연장한다 |
| 미제출 시 지급 중단 시점 | 20쪽 "다음 회차부터" ↔ 32쪽 "해당 월부터" | 모순이 아니다. 22쪽 예시(1회차 기록서 5/11~6/10 미제출 → 6/29부터 미지급)처럼 둘 다 "놓친 마감일 이후 첫 지급일"을 가리킨다. 그 날부터 중단으로 판정한다 |
| 실업급여 수급 | 9쪽 상실 사유 목록에 없음 ↔ 7쪽 제외 대상 8번 "신청 시점부터 사업 참여 종료일까지", 33쪽 "기타(타 시도 이사, 실업급여 수급, 자진 포기 등)" | 모순이 아니다. 9쪽 목록은 전부가 아니고 신고서 유형에 "기타"가 있다. 자격 상실, 신고 유형 "기타"로 판정한다 |
| 건강보험료 계좌이체 | 13쪽 이체 허용 표에 이름이 없음 ↔ 12쪽 "공과금(세금 및 연금 제외)", 13쪽 "주거비, 생활공과금, 교육비 3개 항목", 14쪽 국민건강보험 고지서 유효성 기준 | 공과금 경로로 conditional이다. 증빙은 국민건강보험 고지서 + 이체확인증이다. rules 기준선(unclear)과 달라지므로 eval에서 차이를 표시하고 정답 레이블도 conditional로 바꾼다 |
| 취업성공금 지급일 | 9쪽 예시 ②("7월 11일 ~ 8월 10일 자격 상실 신고 : 8월 29일 취업 성공금 지급")와 33쪽 표 "8월 29일" ↔ 9쪽 규칙 문장 "당월/다음 달 청년수당 지급일", 3·8·20·23쪽 5회차 지급일 8/28(금) | 규칙 문장과 회차표를 따른다(8/28). 8/29 예시 두 곳은 표기 오류 가능 근거로 함께 인용한다 |
| 첫 회차 신고 기준일 | 33쪽 "10일 기준" ↔ 30쪽 Q1·31쪽 Q7 "4/21(화)까지 신고 시 4월분 미지급, 미신고 시 지급 후 환수·취소 불가" | 1회차만 기준일이 4/21인 특례다. 4/21까지 신고하면 미참여 처리다. 이때 취업성공금은 책자에 근거가 없어 unclear다 |

### ② DB
- SQLite와 SQLAlchemy 2.0을 쓴다(확정).
- **온톨로지 DB**(`ONTOLOGY_DB_PATH`, 기본값 `backend/ontology.db`)는 YAML에서 다시 만드는 파생물이다.
  - 메타데이터: `meta_object_type`, `meta_property`, `meta_link_type`, `meta_action_type`, `meta_info(schema_version, booklet_year, built_at, source_hash)`
  - 인스턴스: 객체 타입마다 테이블(`obj_<type>`)을 두고 메타데이터로 생성한다. 링크는 공용 `link_instance`에 둔다.
- **감사 DB**(`ONTOLOGY_AUDIT_DB_PATH`, 기본값 `backend/audit.db`)는 재빌드해도 지우지 않는다.
  - `audit_log(id, ts, actor[loader·api·agent], action, schema_version, input, result, citation_ids, status, error)`
- 원본 파일은 `backend/app/ontology/schema.yaml`(메타데이터)과 `instances/*.yaml`(인스턴스)이다.
- 빌드는 임시 파일에 하고, 검증을 모두 통과하면 `os.replace`로 기존 `ontology.db`와 원자적으로 바꾼다. 위반이 하나라도 있으면 임시 파일을 버리고 위반 목록을 반환한다. 기존 DB는 그대로다.
- 적재 결과는 성공·실패 모두 감사 DB에 1건(actor=loader, status=ok·rejected)으로 남긴다.
- 감사기록 저장 규칙(질문 1)은 actor(loader·api·agent)와 관계없이 모든 기록에 적용한다. `error`에는 예외 종류와 메시지 코드만 남기고 입력값은 넣지 않는다.

### ③ 범용 API
`OntologyLayer`가 유일한 진입점이다. HTTP와 RAG 도구가 같은 레이어를 호출한다.
| 주소 | 동작 |
|---|---|
| `GET /api/v1/ontology/types` | 객체·속성·링크·액션 정의 |
| `GET /api/v1/ontology/objects/{type}` | `id`, 속성 필터, `follow`(링크), `depth`(최대 3)로 인스턴스를 읽는다 |
| `POST /api/v1/ontology/actions/{action}` | 정의 확인 → 입력 검증 → 핸들러 → 감사기록 |
- 메타데이터에 없는 타입·액션은 404, 없는 속성 필터·링크는 422다. 어느 경우든 조회도 실행도 하지 않는다.
- 인증은 없다(로컬 MVP). 공개 배포 시 `POST /actions` 남용으로 감사 DB 쓰기가 늘 수 있다는 점은 범위 밖 위험으로 둔다.
- SQL 식별자(테이블·컬럼)는 메타데이터에서 온 값만 쓴다.
- 응답의 근거에는 쪽수와 책자 원문 인용(quote)을 함께 준다. 메타데이터에서 `public: false`로 표시한 속성은 응답에도 필터에도 쓰지 않는다.
- 감사기록은 레이어가 감사 DB 트랜잭션 안에서 남긴다. 핸들러는 직접 기록하지 않는다.

### ④ 판정 핸들러
- `evaluate_spending` 판정 순서
  1. `PaymentMethod.blanket_verdict`가 있으면 그 값(예: 간편결제 prohibited)
  2. 대상이 RestrictedIndustry이거나 `belongs_to_industry`로 업종에 걸리고 경로가 카드면 prohibited
  3. 대상이 AccountAction이면 그 verdict. 단, 결제수단을 주었고 그 계좌 행위 × 결제수단의 `payment_rule`이 있으면 그 규칙(예: 잔액 초과 이체 + 보전 → prohibited, 18쪽)
  4. 경로가 카드면 `SpendingCategory.card_verdict`
  5. 카드 외 경로는 명시된 `payment_rule.verdict`(unclear도 명시값이다. 명시된 값은 default_verdict보다 우선한다)
  6. `payment_rule`이 없으면 `PaymentMethod.default_verdict`(예: 계좌이체·보전 prohibited)
  7. 그것도 없으면 unclear
  - `payment_id`가 없으면(결제수단을 모름) 카드·계좌이체·보전 경로를 모두 판정하고, allowed → conditional → unclear → prohibited 순서로 가장 유리한 결과를 고른다(rules 기준선과 같음).
- `check_eligibility`: 요건 평가 → 제외 대상 → 예외(override) 순서다. 예외에 해당해도 다른 요건이 남으므로 allowed가 아니라 conditional을 반환한다(rules 기준선과 같음). 모든 요건을 확인할 수 있고 걸림이 없을 때만 allowed다.
- `review_status=reviewed` 인스턴스만 판정에 쓴다.
- 판정 계산은 순수 함수로 두고 단위 테스트한다.

### ⑤ RAG 연결 (질문 종류별 담당, 사용자 결정 2026-12-02)
- 챗봇(`/chat`·`/chat/stream`)은 질문 종류마다 담당을 정한다. 스위치(`ONTOLOGY_ENABLED`·`RULES_ENABLED`)는 쓰지 않는다.

| 질문 종류 | 담당 | 실패하면 |
|---|---|---|
| 판정(가능 여부·자격·상실·성공금·회차·예외) | 온톨로지 판정 액션만 | **안내 답**(안내책자로 확인할 수 없음 + 데이터의 문의처). RAG로 보내지 않는다 |
| 정보(내용·기간·방법·연락처) | 온톨로지 조회(`lookup_objects`) | 기존 RAG(정보 모드, rules 분기 끔). RAG 답변이 가능/불가 결론을 내거나 `blocked_by_policy`면 안내 답으로 바꾼다 |
| 인사·일반 대화 | 기존 의도 분류 + 일반 답변 | — |

- 연결: 이름·별칭 일치(띄어쓰기 무시)를 먼저 보고, 다음에 LLM이 메타데이터 ID 목록 안에서 액션·입력·질문 종류를 고른다. `unverified_aliases`에 걸리면 판정 질문으로 보고 안내 답을 준다. 연결 LLM이 실패하면 안내 답이다.
- 조회 답은 `label_ko`가 있는 공개 속성의 값과 근거로만 만든다(무엇을 보여줄지는 메타데이터가 정한다).
- 기존 RAG·rules 코드는 저장소에 남긴다(⑥ 비교 평가의 기준선). RAG를 서비스에서 뺄지는 ⑥ 평가 뒤에 정한다.
- 답변 LLM은 판정을 바꾸지 않고 보조 설명만 쓴다. 불가 판정에는 보조 설명을 붙이지 않는다.
- 응답 `status`: 판정 prohibited → `blocked_by_policy`, 판정·조회 → `answered_from_pdf`, 안내 답 → `insufficient_pdf_evidence`(`needs_external_search=true`), RAG는 기존 status.
- 결론 문장은 verdict로 만든 템플릿 문장이다. LLM은 보조 설명만 쓴다. 보조 설명이 verdict와 반대 결론을 담으면 템플릿 문장만 쓴다. rules가 결정성 때문에 템플릿으로 바꾼 이력이 있어(rules/TODO.md), LLM이 결론을 쓰게 하면 "결론 바뀜 ≤ rules" 합격선을 넘을 위험이 있다.
- `/api/v1/chat`과 `/api/v1/chat/stream`(token·done 이벤트, `intent`)의 요청·응답 계약(`question`, `answer`, `sources`, `status`, `needs_external_search`)은 바꾸지 않는다.

## 인수조건 (테스트로 옮겨질 문장)

**설계·적재**
- [ ] `schema.yaml`의 모든 객체 타입은 접두사가 겹치지 않는다.
- [ ] 필수 속성(`names`)이 빠진 인스턴스가 있을 때 적재가 거부되고, 기존 `ontology.db`의 내용과 `meta_info.source_hash`가 그대로다.
- [ ] 허용값 밖의 `verdict`(예: `maybe`)가 있을 때 적재가 거부된다.
- [ ] 숫자 범위를 벗어난 값(예: `Citation.page = 0`)이 있을 때 적재가 거부된다.
- [ ] ID가 규칙에 맞지 않거나(`req-age-1`) 접두사가 타입과 다를 때(`SPD-...`를 Requirement에 사용) 적재가 거부된다.
- [ ] 링크 대상 ID가 없을 때 적재가 거부된다.
- [ ] 링크의 from/to 타입이 정의와 다를 때(예: `payment_rule`이 Requirement → Citation) 적재가 거부된다.
- [ ] 같은 YAML을 두 번 적재해도 행 수가 같다(멱등).
- [ ] 적재가 성공하면 status=ok, 실패하면 status=rejected인 actor=loader 기록이 1건 생긴다. 온톨로지 DB를 재빌드해도 감사 기록은 남아 있다.
- [ ] 같은 YAML을 두 번 적재해도 링크 ID가 같다.
- [ ] Citation이 없는 객체가 있으면 검증 리포트에 경고로 나온다.
- [ ] Citation 인용이 OCR 원문의 해당 쪽에 있다(공백·표 구분자 무시). `Data/`가 없으면 건너뛴다.

**범용 API**
- [ ] `GET /types`는 schema.yaml의 객체·링크·액션 수와 같은 수를 반환한다.
- [ ] `GET /objects/Requirement?id=REQ-AGE-01`은 속성값과 citation 쪽수를 반환한다.
- [ ] `GET /objects/Exclusion?id=EXC-STUDENT-01&follow=^exception_of`는 `EXP-OPENUNIV-01`을 포함한다(역방향).
- [ ] `GET /objects/Exception?id=EXP-OPENUNIV-01&follow=exception_of`는 `EXC-STUDENT-01`을 포함한다(정방향).
- [ ] 메타데이터에 없는 타입을 요청하면 404이고, SQL은 실행하지 않는다.
- [ ] 메타데이터에 없는 링크나 속성 필터를 요청하면 422이고, SQL은 실행하지 않는다.
- [ ] `depth`가 3을 넘으면 422다.
- [ ] 정의되지 않은 액션을 실행하면 404이고 감사기록이 남지 않는다.
- [ ] 입력 검증에 실패하면 422이고 status=rejected 감사기록이 남는다.
- [ ] 핸들러에서 예외가 나면 500이고 status=error 감사기록이 남는다.
- [ ] 타입을 하나 추가해 재빌드해도 라우터 코드 수정 없이 조회된다(테스트용 스키마로 확인).

**판정**
- [ ] 18세는 prohibited, 19세·34세는 나이 요건을 통과한다.
- [ ] 만 35세 제대군인이 아니면 `check_eligibility`가 prohibited, 제대군인이면 conditional(군 복무기간 확인 필요, 7쪽)이다. 37세는 conditional, 38세는 prohibited다.
- [ ] income_band가 le_50 또는 gt_150이면 prohibited, gt_50_le_150이면 소득 요건을 통과한다.
- [ ] 휴학생이면 prohibited, 방송통신대 재학생이면 `EXP-OPENUNIV-01`로 제외가 풀려 conditional이다.
- [ ] 단기근로자는 `allow_if` 예외로 conditional이고, 조건(근로계약서 제출)이 함께 반환된다.
- [ ] 월세를 계좌이체로 내면 conditional이고, 증빙 3종(임대차계약서·이체확인증·주민등록등본) ID가 반환된다.
- [ ] 간편결제는 항목과 무관하게 prohibited다(`blanket_verdict`).
- [ ] 노래방 업종(IND)을 카드로 결제하면 prohibited다.
- [ ] 식비를 카드로 내면 `card_verdict`인 allowed다.
- [ ] 식비를 계좌이체로 내면 `payment_rule`이 없어 `default_verdict`인 prohibited다.
- [ ] 이월(AccountAction)은 conditional이고, 조건(자기성장기록서 이월사유 작성)이 반환된다.
- [ ] 건강보험료 계좌이체는 명시된 `payment_rule(verdict=conditional)`로 conditional이고, 증빙으로 국민건강보험 고지서와 이체확인증 ID가 반환된다(12·13·14쪽). rules 기준선(unclear)과 다르다.
- [ ] 명시된 `payment_rule(verdict=unclear)`가 있으면 default_verdict보다 우선해 unclear다(테스트용 인스턴스로 확인).
- [ ] 해외 생성형 AI 구독료는 카드 prohibited, 보전 conditional이다.
- [ ] `payment_rule`도 없고 그 PaymentMethod의 `default_verdict`도 없는 조합은 unclear다.
- [ ] 해외 생성형 AI 구독료를 결제수단 없이 물으면 보전 경로의 conditional이다.
- [ ] 진학했는데 방송통신대학이면 `check_loss`가 `status=maintained`를 반환한다.
- [ ] event=employment이면 상실(lost)이고 취업성공금 대상이다. event=relocation이면 상실이지만 취업성공금 대상이 아니다.
- [ ] event=unemployment_benefit이면 lost이고 신고 유형은 기타다(7·9·33쪽, 질문 7(c)).
- [ ] `calc_employment_bonus(2026-06-12)`는 750,000원과 2026-07-29를 반환한다(9쪽 예시 ①).
- [ ] `calc_employment_bonus(2026-08-05)`는 D=8/28, 남은 2회라 500,000원(2 × 50만 × 50%)을 반환한다.
- [ ] `calc_employment_bonus(2026-09-05)`는 D=9/29, 남은 1회라 500,000원 전액을 반환한다(마지막 회차 예외).
- [ ] `calc_employment_bonus(2026-06-10)`은 D=6/29(남은 4회, 1,000,000원), `(2026-06-11)`은 D=7/29(남은 3회, 750,000원)다(10일 경계).
- [ ] `calc_employment_bonus(2026-09-11)`은 지급할 회차가 없어 0원이다.
- [ ] `calc_employment_bonus(2026-04-22)`는 D=5/29, 남은 5회라 1,250,000원이다.
- [ ] `calc_employment_bonus(2026-07-15)`는 지급일 2026-08-28을 반환하고, 9쪽 예시 ②와 33쪽 "8월 29일" Citation이 함께 반환된다.
- [ ] `calc_employment_bonus(2026-04-21)`은 4/21 특례로 unclear다(경계값, 4/22와 짝).
- [ ] `check_eligibility`에 `unemployment_benefit` 플래그를 주면 prohibited이고 7쪽 제외 대상 8번이 근거로 나온다.
- [ ] `calc_employment_bonus`에 4~10월 밖의 날짜(`2026-03-01`, `2026-11-01`)를 주면 422다.
- [ ] `find_round(2026-07-11)`은 3회차 작성 기간(7/11~8/10)을 반환한다.
- [ ] `find_round(2026-03-01)`은 422다.
- [ ] `explain_exceptions(OBL-RECORD-01)`이 24쪽 기한 연장 예외(`EXP-EXTENSION-01`)를 포함한다(질문 7(a)).
- [ ] `GET /objects/Consequence?id=CSQ-RECORD-STOP-01`의 `timing`은 "놓친 마감일 이후 첫 지급일"이고, citation에 20·22·32쪽이 있다(질문 7(b)).
- [ ] `check_eligibility`에 `similar_program` 플래그가 있으면 prohibited이고 `EXC-SIMILAR-01`이 근거로 나온다.
- [ ] `draft` 인스턴스만 걸리는 판정은 unclear다.

**개인정보 (질문 1 결정)**
- [ ] actor=api·agent 모두, `check_eligibility` 감사기록에 age·income_band·student_status·질문 원문·thread_id가 없고 액션명·객체 ID·판정·citation_ids·schema_version만 있다.
- [ ] 핸들러 예외로 status=error가 남을 때 `error`에 입력값이 들어가지 않는다.
- [ ] 감사기록에 남는 enum 입력은 객체 ID(category·payment)와 check_loss event뿐이다. 날짜와 프로필 enum(income_band 등)은 남기지 않는다.

**RAG 연결 (질문 종류별 담당)**
- [ ] 판정 질문은 어떤 실패 경로(미확인 표현, 결제수단 불일치·누락, unclear, 없는 ID, 판정 오류, 연결 실패)에서도 RAG를 호출하지 않고 안내 답이다.
- [ ] "토스페이로 월세 내도 돼?"는 안내 답이고, 간편결제 근거(12쪽)와 데이터의 문의처가 있다.
- [ ] "자기성장기록서 언제 써요?"는 조회 답이고, "매월 11일 ~ 다음달 10일"과 근거가 있다. `label_ko`가 없는 속성은 나오지 않는다.
- [ ] 정보 질문인데 조회로 못 찾으면 기존 RAG 답을 그대로 쓰고, RAG 답변에 판정 표현이 있거나 `blocked_by_policy`·`insufficient_pdf_evidence`면 안내 답으로 바꾼다. PDF 인덱스가 없거나 RAG 스트림이 도중에 실패해도 안내 답이다.
- [ ] RAG에 맡기는 것은 LLM이 정보 질문으로 표시했고, 질문에 판정 대상(지출 항목·결제수단·제한 업종·계좌 행위)의 확정 이름도 판정 표현(가능·되나요·사도 등)도 없을 때뿐이다. 하나라도 있으면 안내 답이다. 별칭·판정 표현 검사는 지금 질문만 보고, 연결 LLM에는 대화 기록을 붙인 문장을 준다.
- [ ] 의도 분류가 실패하면 정책 질문으로 보고 계속한다. 보조 설명 LLM이 실패하면 템플릿 결론만 준다.
- [ ] 조회 답에도 결론 가드를 쓴다: 값에 판정 표현이 있는 draft 객체(예: draft FAQ "가능합니다")는 항상 빼고 근거도 싣지 않는다. reviewed 객체는 질문에 판정 신호(may_defer_to_rag가 False)가 있을 때만 뺀다. 판정 신호가 있는데 모두 빠지면 안내 답, 정보 질문인데 모두 빠지면 RAG 보완(결론 가드)이다. 판정 표현 기준은 RAG 답 가드와 같고, 절차·서류 문장("결제한 내역", "확인할 수 없는")은 판정으로 보지 않는다.
- [ ] 인사는 일반 답변이고 온톨로지·RAG를 부르지 않는다.
- [ ] 가짜 LLM이 verdict와 반대 결론을 써도 응답의 결론 문장은 verdict 템플릿과 같다.
- [ ] verdict가 prohibited면 `status=blocked_by_policy`, 안내 답은 `insufficient_pdf_evidence`와 `needs_external_search=true`다.
- [ ] `/health`의 전체 상태는 `ontology_db` 기준이다.

## 범위 밖
- 범용 UI(메타데이터로 그리는 표·입력 화면), 온톨로지 관리 화면
- 상태를 바꾸는 액션(생성·수정·삭제). 인스턴스는 YAML 수정 + 재빌드로만 바꾼다
- MCP 서버, 에이전트 권한 등급(제안·승인)
- 그래프 DB, PostgreSQL 이전
- 웹 공고·FAQ 등 책자 밖 자료(2차 회차 일정 포함)
- 지도·사진·QR 같은 이미지 정보
- 기존 `app/rules` 수정·삭제(비교 기준선으로 유지)
- FAISS 인덱스·청킹 변경
- 인증·호출 제한(공개 배포 시 `POST /actions` 남용 위험)

## 평가 기준 (LLM 기능일 때만)
⑤ 단계에서 `eval` 스킬로 측정한다.
- 평가셋: 기존 개발셋(rules 실험에 쓴 42문항)과 판정 질문 확장분. 쪽별 커버리지를 넓혀 최소 60문항
- 지표: 결론 정확도, **위험 허용**(불가를 가능으로 답한 수), 실행 간 결론 바뀜(같은 질문 3회), 근거 쪽 포함률
- 합격선:
  - 결론 정확도가 기존 RAG·rules 경로 이상
  - 위험 허용 0건
  - 결론 바뀜이 rules 경로 이하
  - 근거 쪽 포함률 95% 이상

## 질문
1. 감사기록과 개인정보: PRD는 대화 기록을 서버에 저장하지 않는다고 정한다. 판정 액션의 감사기록에 무엇을 남길까?
   결정(사용자, 2026-12-02): 액션명, 대상 객체 ID, enum 입력(예: payment_id), 판정, citation_ids, schema_version만 남긴다. 질문 원문·thread_id·나이·소득 같은 수치·자유 텍스트는 남기지 않는다.
2. 인스턴스 작성 방식: 책자 전체를 사람이 직접 YAML로 쓸까, LLM 초안 뒤 사람이 검토할까?
   결정(사용자, 2026-12-02 — 제안대로): 책자를 직접 읽은 내용으로 에이전트가 `review_status: draft` YAML을 작성하고, 사람이 검토해 `reviewed`로 바꾼다. rules에서 사람이 이미 검토한 7·8·9·12~18·31쪽 내용은 바로 `reviewed`로 옮긴다.
3. 적재 범위: 설계는 책자 전체(35쪽)를 대상으로 했다. 인스턴스도 한 번에 전부 적재할까?
   결정(사용자, 2026-12-02 — 제안대로): 스키마는 전체를 확정한다. 인스턴스는 장 표지를 뺀 모든 쪽을 적재하고, 쪽별 커버리지 표에 적재 상태를 표시한다. PR이 너무 커지면 ②단계에서 7~18쪽(판정 핵심)과 나머지로 나눠 올린다.
4. 원문 근거: 이 세션은 공개본 PDF(이미지만 있는 35쪽)를 직접 읽어 설계했다. 인용 대조 테스트는 저장소의 Upstage OCR jsonl을 기준으로 한다.
   결정(사용자, 2026-12-02 — 제안대로): 인용은 책자 문장을 그대로 옮겨 적는다. OCR 대조 테스트는 `Data/`가 있는 로컬에서만 실행하고, 불일치는 사람이 검토하는 단계에서 고친다.
5. `check_eligibility`의 소득 입력: 중위소득 %를 숫자로 받을지 구간으로 받을지?
   결정(사용자, 2026-12-02 — 제안대로): `income_band`(le_50·gt_50_le_150·gt_150) enum으로 받는다. 정확한 금액 판정은 건강보험료 기준표가 필요하므로 범위 밖이다.
6. 감사 DB 파일 분리: 감사기록을 온톨로지 DB와 다른 파일에 둘까?
   결정(사용자, 2026-12-02): 분리한다(`backend/audit.db`). 온톨로지 DB는 재빌드할 때 통째로 새로 만들기 때문이다.
7. 책자 안의 불일치(위 목록)는 어떻게 판정할까?
   결정(사용자, 2026-12-02 — 제안대로): (a) 기록서 기한은 24쪽 예외 규칙을 적용한다(구체 조항 우선). (b) 중단 시점은 판정하지 않고 두 문장을 모두 근거로 보여준다(unclear). (c) 실업급여 수급은 LossReason으로 두되 `review_status: draft`로 두고 사람이 확인한다. (d) 건강보험료 계좌이체는 unclear를 유지한다.
   재검토 후 결정(사용자, 2026-12-02): (a)는 유지한다. (b)는 "놓친 마감일 이후 첫 지급일부터 중단"으로 판정한다(20·22·32쪽). (c)는 자격 상실, 신고 유형 "기타"로 판정한다(7·9·33쪽). (d)는 conditional로 바꾼다(국민건강보험 고지서 + 이체확인증, 12·13·14쪽). 추가: 취업성공금 지급일은 회차표 기준(8/28)으로 하고, 1회차 신고 기준일 4/21 특례를 넣는다(4/21까지 신고하면 취업성공금은 unclear). 원래 결정 (c)의 "draft로 두고 사람이 확인"은 이 결정으로 대체한다. 이 재검토에서 사용자가 판정을 정한 인스턴스(기록서 기한 연장, 지급 중단 시점, 실업급여 상실, 건강보험료 계좌이체, 4/21 특례, 회차표 지급일)는 `review_status: reviewed`로 적재한다.
8. 회차·날짜 범위: 책자는 2026년 1차(4~10월) 기준이다. 웹 공고에는 2차 회차 일정도 있다.
   결정(사용자, 2026-12-02 — 제안대로): 책자에 있는 1차 일정만 적재한다. 2차 일정은 범위 밖이다.

## 승인 후 변경 (2026-12-02, reviewer 지적 반영 — 사용자 재확인 완료)
| 변경 | 이유 |
|---|---|
| 감사기록 저장 규칙(질문 1)을 에이전트뿐 아니라 모든 actor(loader·api)에 적용 | HTTP로 직접 호출해도 나이·소득이 남지 않게 |
| 재빌드는 임시 파일 → `os.replace` 원자 교체, 적재 실패도 감사 1건 | "실패 시 기존 DB 유지" 인수조건과 질문 6의 "통째로 새로 만들기"가 충돌 |
| PaymentMethod `blanket_verdict`·`default_verdict`, 링크 `belongs_to_industry`, `evaluate_spending` 판정 순서 7단계, 결제수단 모를 때 규칙 | 간편결제·사용 불가 업종·이체 기본값을 스키마로 표현하기 위해 |
| Exception.effect `allow_if`, 예외 해당 시 conditional | rules 기준선과 같게, 단기근로자 조건부 허용 표현 |
| 액션 입력 enum, income_band 경계 이름(le_50 등), 취업성공금 계산식 | 테스트 입력과 기대값을 고정하기 위해 |
| ontology가 unclear면 rules를 건너뛰고 RAG, 결론은 verdict 템플릿 문장 | 경로와 결정성을 명확히 하기 위해 |
| `follow` 역방향 문법 `^링크명`, 없는 타입·액션 404 / 속성·링크 422, 결정적 링크 ID | API 동작을 테스트 하나로 고정하기 위해 |
| 근거에 원문 인용 포함(사용자 결정 2026-12-02). 메타데이터 `public` 플래그로 비공개 속성 지정 | RAG는 근거를 보여주는 것이 보통이고 `/chat`도 원문 발췌를 이미 준다 |
| Exclusion·Exception에 `triggers`(입력 연결 "필드=값") 추가. 재학생 제외 triggers에 방통대 재학 포함(예외로 풀림) | ④ 핸들러가 객체 ID를 코드에 쓰지 않고 입력과 제외·예외를 연결하기 위해(계획의 하드코딩 경계, 2026-12-02 승인) |
| `find_round` 출력에 `status`(ok·unclear) 추가. 쓴 회차가 draft면 unclear | 판정에 쓴 데이터가 draft면 unclear라는 규칙(SPEC 질문 2)을 회차 조회에도 맞추기 위해(④ 리뷰) |
| ⑤를 "질문 종류별 담당"으로 변경: 판정은 온톨로지만(실패하면 안내 답), 정보는 온톨로지 조회 → 기존 RAG(결론 가드), 스위치 없음. 조회 액션 `lookup_objects`와 속성 `label_ko` 추가, 안내 답의 문의처는 데이터 링크(Program ← contact_for) | 판정 질문이 다시 RAG로 가서 틀리는 것을 구조적으로 막고, 서술형 정보 질문의 범위는 유지하기 위해. RAG 제거는 ⑥ 평가 뒤 결정(사용자 결정 2026-12-02) |
| 조회 답 결론 가드: draft 객체의 판정문은 항상, reviewed 객체는 판정 신호가 있는 질문에서만 뺀다. 모두 빠지면 판정 신호 있음 → 안내 답, 없음 → RAG 보완. 판정 표현 기준을 RAG 가드와 하나로(`answer.VERDICT_PHRASE`), 질문·답 판정 표현 보강 | draft FAQ 등 판정 핸들러를 거치지 않은 판정문이 조회 답으로 나가는 것을 막기 위해(사용자 결정 2026-12-03) |
| `payment_rule`을 AccountAction에서도 쓴다(판정 3단계에서 결제수단 규칙 먼저) | 사람 검토(2026-12-03)로 잔액 초과 이체를 reviewed로 바꾸자 "보전으로 잔액 초과 이체"가 conditional이 됐다. 18쪽은 해외 AI 구독료 외 보전 불가. 해외 AI 예외는 지출 항목 쪽 규칙이라 충돌하지 않는다(사용자 결정 2026-12-03) |
| Contact에 공개 속성 `remark`(label_ko 안내)를 추가하고 중구·동대문 센터의 "2026년 개소·이전 예정"을 note에서 옮김 | 사람 검토로 문의처가 reviewed가 되자 아직 열지 않은 센터 주소가 확정처럼 조회 답에 나갔다. 공통 note는 다른 타입의 내부 메모도 담아 공개하지 않는다(사용자 결정 2026-12-03) |

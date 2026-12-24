# 온톨로지 기반 RAG (ontology)

## 목적 / 역할
> 안내책자의 정책 규칙을 온톨로지(메타데이터 + 인스턴스)로 SQLite에 두고, 메타데이터만 읽는 범용 API로 조회·판정한다. RAG는 이 API를 도구로 쓴다.

## API 엔드포인트 (③ 구현됨, `api.py`)
| 메서드 | 경로 | 설명 |
|--------|------|------|
| GET    | /api/v1/ontology/types | 객체·속성·링크·액션 정의 |
| GET    | /api/v1/ontology/objects/{type} | 인스턴스 조회, 링크 따라가기 |
| POST   | /api/v1/ontology/actions/{action} | 액션 정의 확인 → 입력 검증 → 핸들러 → 감사기록 |

## 모듈 (② 구현됨)
| 파일 | 역할 |
|---|---|
| `schema.yaml` | 메타데이터 원본(객체 23·링크 22·액션 7) |
| `instances/*.yaml` | 인스턴스 원본(쪽 묶음별, 파일 이름순으로 읽음) |
| `schema.py` | `load_schema()` → `Schema` 데이터클래스 |
| `validate.py` | `validate_instances()`(순수 함수, errors·warnings), `link_id()`(결정적 링크 ID) |
| `models.py` | 메타 테이블 + 메타로 만든 인스턴스 테이블(SQLAlchemy Core) |
| `loader.py` | `build_ontology_db()`: 임시 파일 빌드 → `os.replace`, 감사 1건 |
| `audit.py` | `record_audit()`: 객체 ID·event만 저장, WAL |
| `build_db.py` | CLI: `cd backend && python -m app.ontology.build_db` |
| `errors.py` | 404 not_found · 422 invalid · 503 unavailable · 500 handler_error · 501 not_implemented |
| `layer.py` | `OntologyLayer`: ontology.db의 meta_* 테이블을 읽어 `list_types`·`get_objects`(필터·follow·depth)·`run_action`(검증→핸들러→감사). 핸들러용 `get_object`·`links_of` |
| `api.py` | 범용 주소 3개 + `get_layer()`(Depends, 핸들러 레지스트리 `default_handlers()`) |
| `rag/` | ⑤: `linker.py`(alias_hits·build_catalog·OntologyLink(question_type·object_ids)·to_action_payload), `answer.py`(compose_answer·compose_lookup_answer·compose_guidance_answer·guard_explanation, OntologyAnswer.kind), `prompts.py`(연결·보조 설명 프롬프트), `service.py`(OntologyAnswerer: 판정·조회·안내·장애 안내·defer_to_rag), `ask.py`(로컬 CLI) |
| `handlers/` | ④ 판정 핸들러 6개(eligibility·spending·loss·bonus·rounds·exceptions) + 조회 `lookup.py` + `common.py`(best_verdict·triggers_match·citation_ids_of). `HANDLERS`는 handler_key → 함수 |

## 의존성 / 연관 모듈
- 의존: `app.core.config`(DB 경로), SQLAlchemy, PyYAML
- 사용됨: `app.main`(③ 범용 API), `app.api.routes`(답변기 생성), `app.chat.routing`(⑤ `/chat`·`/chat/stream`·legacy `/chat`의 라우팅. 정보 질문의 RAG 보완에 `app.graph.workflow`를 rules 끈 정보 모드로 쓴다)

## 기술 결정 사항
- 원본은 YAML(`schema.yaml`, `instances/*.yaml`), DB는 재빌드되는 파생물. 감사 DB는 별도 파일이라 재빌드해도 남는다
- SQL 식별자는 메타데이터에서 온 값만 쓴다. 메타에 없는 타입·속성·링크·액션은 조회도 실행도 하지 않는다
- 판정 기준값(나이 범위, 비율, 기준일 등)은 코드가 아니라 인스턴스 데이터에 둔다
- 레이어는 요청마다 읽기 전용(sqlite `mode=ro`) 연결을 열고 닫는다. 재빌드(os.replace)를 막지 않기 위해서다
- 응답의 근거는 쪽수와 원문 인용(quote)을 함께 준다(사용자 결정 2026-12-02). `public: false` 속성은 응답·필터·근거 목록에서 빠지고, 핸들러만 `get_object(..., include_private=True)`로 읽는다. 지금 비공개 속성은 없다. 역방향 링크는 `follow=^링크명`
- 감사 result는 화이트리스트(verdict·status·citation_ids·`*_id`·`*_ids` 등)만 남긴다. 응답에는 핸들러 결과를 그대로 준다
- 핸들러는 객체 ID를 코드에 쓰지 않는다(테스트로 검사). 객체는 속성(kind·event·kind=card 등)과 링크로 찾고, 입력↔제외·예외 연결은 데이터의 `triggers`("필드=값", list 입력은 포함 여부)로 한다. 코드에 있는 것은 판정 절차(SPEC ④의 단계 순서)와 요건 kind↔입력 대응표뿐이다
- 판정 근거 객체(요건·제외·예외·지출 항목·혜택·회차)가 draft면 unclear이고, allowed는 쓴 데이터가 모두 reviewed일 때만 나온다. 계좌 행위는 결제수단과 무관하지만 결제수단을 주면 일괄 금지(blanket_verdict)를 먼저 적용한다. planned 혜택은 판정에 쓰지 않는다. 증빙서류는 판정 근거가 아니라 안내 정보라 draft여도 판정은 그대로 두고 `evidence[].review_status`로 표시한다
- 핸들러가 던진 OntologyInvalidError·NotFound는 422·404 그대로 응답하고 감사는 rejected
- RAG: 결론 문장은 verdict 템플릿, LLM은 연결(ID 목록 안에서 고르기)과 보조 설명만. 보조 설명이 결론과 반대면 버림. 질문에 없는 자격 입력은 통과값(나이는 데이터의 하한)으로 채우고 allowed면 conditional로 낮춰 "말씀하지 않은 요건"을 적는다. 확정할 수 없는 표현이 확정 이름으로 따로 잡히지 않으면 판정하지 않는다. 결제수단: 질문의 확정 결제수단과 LLM 칸이 다르면 판정하지 않고, LLM이 비우면 질문의 결제수단으로 채운다. 결제수단을 말했는데 고르지 못하면 판정하지 않는다. 결제수단 없이 판정하면 "어느 결제수단 기준"인지 적는다. 별칭 비교는 띄어쓰기를 무시한다. 불가 판정에는 보조 설명을 붙이지 않는다
- 챗봇 = 질문 종류별 담당(사용자 결정 2026-12-02): 판정 질문은 온톨로지만 답하고 실패하면 안내 답(guidance, RAG로 안 보냄). 정보 질문은 `lookup_objects` 조회 → 못 찾으면 defer_to_rag로 기존 RAG(정보 모드)가 답하되, RAG 답변에 판정 표현이 있거나 blocked_by_policy·insufficient_pdf_evidence면 안내 답으로 바꾼다. defer는 `may_defer_to_rag`(정보 표시 + 판정 대상 확정 이름 없음 + 판정 표현 없음, 지금 질문 기준)일 때만. 연결 LLM 실패는 장애 안내 답(일시적인 오류 + 문의처), 의도 분류 실패는 정책 질문으로 계속, 보조 설명 실패는 템플릿만. RAG 스트림은 결론 가드 때문에 다 받은 뒤 줄 단위로 보낸다(도중 오류는 장애 안내 답). 인사는 기존 일반 답변
- 조회 답은 속성 메타데이터 `label_ko`가 있는 공개 속성만 보여준다. 값 가드(`answer.split_lookup_objects`, 판정 표현은 RAG 가드와 같은 `VERDICT_PHRASE`): draft 객체의 판정문은 항상 빼고(근거도), reviewed 객체는 판정 신호가 있는 질문에서만 뺀다. 모두 빠지면 판정 신호 있음 → 안내 답, 없음 → RAG 보완(사용자 결정 2026-12-03). 사람 검토 후(2026-12-03) 정보 질문에서 빠지는 조회 객체는 없고, 판정 신호 질문에서는 판정문이 있는 reviewed 객체(FAQ·PRC-ACCOUNT·PRC-LOSSREPORT·DOC-TELBILL 등)가 빠진다. 조회 대상 타입은 액션 input_schema의 `target_types`. 안내 답의 문의처는 Program을 가리키는 contact_for 링크(데이터)에서 찾고 맨 끝에 둔다
- `/health` 전체 상태는 ontology_db 기준(FAISS·Redis는 표시만). DB 파일이 없으면 서버 시작 때 `uvicorn.error` 로거로 경고를 남긴다(`main.py` lifespan)(서버는 뜸)
- 쪽 번호는 안내책자 인쇄 쪽 = PDF 쪽(1~35)
- 객체의 `citations`는 `cited_by` 링크로도 저장한다
- `03_spending.yaml`은 rules/spending.yaml(사람 검토)에서 변환했다. 이후 바뀐 판정은 건강보험료 계좌이체 conditional, 사람 검토로 reviewed가 된 의료비(카드 allowed, 8쪽)와 잔액 초과 이체(conditional, 18쪽. 보전으로는 payment_rule로 prohibited)다(2026-12-03). 계좌 행위도 결제수단을 주면 그 결제수단의 payment_rule(데이터)이 있으면 먼저 따른다

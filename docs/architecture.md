# 청년수당 RAG 챗봇 아키텍처

## 1. 아키텍처 요약

서비스는 로컬 MVP 기준으로 다음 요소로 구성된다.

- 참여자용 채팅 UI를 제공하는 Next.js 프론트엔드.
- API 라우팅, 챗봇 라우터, 온톨로지 레이어, RAG 실행을 담당하는 FastAPI 백엔드.
- 안내책자의 정책 규칙을 메타데이터·인스턴스로 둔 온톨로지 DB(SQLite `ontology.db`)와 액션 감사 DB(`audit.db`). 원본은 YAML이고 빌드 명령으로 다시 만든다.
- OCR 결과 로딩, 시맨틱 청킹, 임베딩, FAISS 연동을 담당하는 LangChain.
- 질문 처리 흐름을 상태 그래프로 관리하는 LangGraph.
- 로컬 영구 벡터 저장소인 FAISS와, 같은 청크로 만든 BM25.
- 임베딩과 답변 생성을 위한 OpenAI API.
- 설정된 경우 실행 추적을 남기는 LangSmith.

MVP의 답변 기준 문서는 `Data/청년수당 참여자 안내책자.pdf` 하나다.

챗봇은 **질문 종류별로 담당을 나눈다**(2026-12-02 결정).
- 판정 질문(사용 가능 여부·자격·자격 상실·취업성공금·지급 회차)은 온톨로지만 답한다.
- 정보 질문은 온톨로지 조회를 먼저 하고, 못 찾으면 기존 LangGraph RAG가 정보 모드(rules 분기 끔)로 보완한다.
- 인사·일반 대화는 일반 답변을 준다.

기존 RAG를 서비스에서 뺄지는 ⑥ 평가 뒤에 정한다. 온톨로지 상세는 `backend/app/ontology/SPEC.md`·`CLAUDE.md`를 따른다.

## 2. 시스템 구성도

```mermaid
flowchart LR
    User[참여자] --> Frontend[Next.js Frontend]
    Frontend -->|POST /api/v1/chat or /api/v1/chat/stream| Backend[FastAPI Backend]
    Frontend -->|GET /health| Backend

    Backend --> Router[Chat Router chat/routing.py]
    Router --> Answerer[OntologyAnswerer]
    Answerer --> Layer[Ontology Layer]
    Layer --> OntoDB[(ontology.db)]
    Layer --> AuditDB[(audit.db)]
    Answerer --> Linker[OpenAI Link Model]
    Router -->|info question, lookup failed| Graph[LangGraph RAG Workflow]
    Backend -->|/api/v1/ontology/*| Layer
    Build[build_db Command] --> OntoDB
    YAML[schema.yaml + instances/*.yaml] --> Build
    Graph --> Retriever[PDF Retriever]
    Retriever --> FAISS[(Local FAISS Index)]
    Retriever --> BM25[BM25 Lexical Search]
    FAISS --> Retriever
    BM25 --> Retriever
    Graph --> Cache[(Redis 검색 캐시, 선택)]
    Graph --> LLM[OpenAI Chat Model]
    Graph --> Trace[LangSmith Tracing]

    Indexing[Indexing Command] --> Loader[OCR JSONL Loader]
    Loader --> Splitter[Semantic Chunker]
    Splitter --> Embeddings[OpenAI Embeddings]
    Embeddings --> FAISSStore[FAISS]
    OCR[Data/upstage_youth_allowance_parse.jsonl] --> Loader
```

## 3. 런타임 채팅 흐름

### 3.1 질문 종류별 라우팅

```mermaid
sequenceDiagram
    participant F as Frontend
    participant R as Chat Router
    participant I as Intent Classifier
    participant A as OntologyAnswerer
    participant L as Ontology Layer
    participant G as LangGraph RAG

    F->>R: POST /api/v1/chat/stream
    R->>I: 일반 대화인가
    alt general_answer
        R-->>F: 일반 답변
    else 정책 질문
        R->>A: answer(질문, link_text=대화 기록 포함 문장)
        A->>A: 이름·별칭 일치
        alt 미확인 표현(예: 토스페이)
            A-->>R: 안내 답
            R-->>F: insufficient_pdf_evidence
        else 연결됨
        A->>L: run_action(판정 또는 lookup_objects)
        L-->>A: 결론·근거 citation_ids
        alt judgment / lookup / guidance
            A-->>R: 결론 템플릿 + 쪽수·원문 인용
            R-->>F: answered_from_pdf · blocked_by_policy · insufficient_pdf_evidence
        else defer_to_rag (정보 질문, 판정 신호 없음, 조회 실패)
            R->>G: 정보 모드 실행
            G-->>R: RAG 답
            R->>R: 결론 가드(판정 표현·blocked·insufficient면 안내 답)
            R-->>F: RAG 답 또는 안내 답
        end
        end
    end
```

- 연결 LLM이 실패하면 `run_action` 없이 안내 답이고, action이 `none`이면 `run_action` 없이 안내 답 또는 RAG 보완으로 간다.
- RAG로 넘기는 것은 LLM이 정보 질문으로 표시했고, 질문에 판정 대상(지출 항목·결제수단·제한 업종·계좌 행위)의 확정 이름도, 판정 표현(가능·되나요·사도 등)도 없을 때뿐이다(`may_defer_to_rag`).
- 결론 가드의 판정 표현 기준은 `answer.VERDICT_PHRASE` 하나다. 조회 답 가드도 같은 기준을 쓴다.
- RAG 스트림은 결론 가드 때문에 끝까지 받은 뒤 줄 단위로 보낸다. 도중 오류는 장애 안내 답이다.
- 의도 분류 실패는 정책 질문으로 계속하고, 보조 설명 LLM 실패는 템플릿 결론만 준다.
- 연결 LLM, RAG 근거 평가, RAG 답변 생성이 실패하면 장애 안내 답("일시적인 오류로 답을 확인하지 못했습니다…" + 문의처)을 준다. `status`는 안내 답과 같은 `insufficient_pdf_evidence`다.

### 3.2 RAG 보완 흐름(정보 질문)

```mermaid
sequenceDiagram
    participant U as 참여자
    participant F as Next.js Frontend
    participant A as FastAPI API
    participant G as LangGraph
    participant C as FAISS + BM25
    participant O as OpenAI

    U->>F: 질문 입력
    F->>A: POST /api/v1/chat/stream + thread_id + recent history
    A->>G: 질문으로 그래프 실행
    G->>C: FAISS + BM25 RRF 관련 PDF 청크 top-k 검색
    C-->>G: 페이지 메타데이터와 score가 있는 청크 반환
    G->>O: 근거 충분성 평가(LLM grader)
    alt PDF 근거 충분
        G->>O: 근거 기반 한국어 답변 생성
        O-->>G: 답변 토큰 반환
        G-->>A: token stream + sources + answered_from_pdf
        A->>A: 끝까지 받아 결론 가드 적용
    else PDF 근거 부족
        G-->>A: fallback + no sources + needs_external_search
    end
    A-->>F: 줄 단위 token 이벤트와 done 이벤트
    F-->>U: 답변과 출처 렌더링
```

## 4. Indexing 흐름

Indexing은 RAG 사전 준비 단계다. 이 프로젝트에서는 RAG에서 흔히 말하는 ingestion과 indexing을 같은 실무 흐름으로 본다.

```mermaid
flowchart TD
    PDF[PDF 안내책자] --> OCR[Upstage OCR, 사전 실행]
    OCR --> Extract[페이지별 OCR JSONL 로드]
    Extract --> Chunk[페이지별 시맨틱 청킹]
    Chunk --> Metadata[메타데이터 부착: source, page, chunk_id=sem_NNNN]
    Metadata --> Embed[OpenAI Embeddings 생성]
    Embed --> Store[FAISS 저장 + manifest.json]
```

정보 질문의 RAG 보완을 쓰려면 먼저 indexing 명령을 실행해야 한다. 챗봇에서는 FAISS 인덱스가 없어도 `index_missing`이 나오지 않는다. 정보 질문의 RAG 보완만 빠지고 안내 답을 준다. `index_missing`은 indexing·검색 모듈의 오류 코드로 남는다.

Indexing 명령은 성공 시 다음 검증 정보를 출력한다.

- 전체 페이지 수.
- 텍스트 추출 성공 페이지 수.
- 텍스트가 비어 있는 페이지 수.
- 전체 추출 문자 수.
- 생성된 청크 수.
- 샘플 청크와 해당 `page`, `chunk_id`.

빈 페이지가 과도하거나 전체 추출 문자 수가 너무 작으면 indexing은 실패해야 한다. MVP는 OCR을 포함하지 않으므로 이미지 기반 PDF는 별도 OCR 전처리가 필요하다는 오류를 반환한다.

## 5. LangGraph Workflow

```mermaid
stateDiagram-v2
    [*] --> classify_intent
    classify_intent --> general_answer: general_answer
    classify_intent --> plan_queries: rag
    plan_queries --> retrieve_pdf
    retrieve_pdf --> resolve_policy_precheck
    resolve_policy_precheck --> generate_blocked_answer: blocked
    resolve_policy_precheck --> grade_evidence: otherwise
    grade_evidence --> resolve_policy
    resolve_policy --> generate_blocked_answer: blocked
    resolve_policy --> generate_answer: answerable
    resolve_policy --> fallback_no_answer: insufficient
    general_answer --> [*]
    generate_blocked_answer --> [*]
    generate_answer --> [*]
    fallback_no_answer --> [*]
```

### 노드 책임

- `classify_intent`: 일반 대화와 정책 질문을 나눈다. 챗봇에서는 라우터가 이미 나눴으므로 항상 `rag`로 지나간다.
- `plan_queries`: 검색어를 여러 개 만든다. 명시적 제한 질문은 LLM 없이 정해진 규정 표현을 쓴다.
- `retrieve_pdf`: FAISS와 BM25 결과를 RRF로 합쳐 질문과 관련 있는 안내책자 청크를 검색한다. Redis 캐시가 있으면 먼저 본다.
- `resolve_policy_precheck`: 사용 제한 키워드와 LLM 확인으로 차단할 질문을 먼저 거른다.
- `grade_evidence`: LLM grader가 검색된 청크만으로 답할 수 있는지 판단한다.
- `resolve_policy`: 근거 평가 결과로 답변·차단·근거 부족을 정한다.
- `generate_answer`: 검색된 PDF 근거만 사용해 한국어 답변을 생성한다.
- `generate_blocked_answer`: 사용 제한 근거로 불가 답변을 만든다. 챗봇에서는 결론 가드가 안내 답으로 바꾼다.
- `fallback_no_answer`: 안내책자에서 답을 확인할 수 없을 때 안전한 fallback을 반환한다.

`RULES_ENABLED`를 켠 평가 실행에서는 `classify_intent` 다음에 이전 규칙 계층(`resolve_rules`, `generate_rule_answer`)이 들어간다. 챗봇은 항상 끄고 쓴다. 공식 출처 검색은 향후 확장이며 노드가 아직 없다.

### 근거 충분성 판단 기준

다음 조건을 모두 만족할 때 `answered_from_pdf`가 된다.

- `retrieve_pdf`가 최소 1개 이상의 청크를 반환한다.
- LLM evidence grader가 검색된 청크만으로 질문에 답할 수 있다고 판단하고, 실제로 검색된 `source_chunk_ids`를 고른다.

초기 검색 설정은 top-k 5를 기본값으로 한다. 최소 점수 기준(`MIN_SIMILARITY_SCORE`)은 LLM grader 없이 실행할 때(테스트 등)만 쓰고, 운영 경로에는 영향이 없다. 검색 점수는 유사도가 아니라 순위로 매긴 값이다.

LLM evidence grader는 다음 구조를 반환한다.

```json
{
  "is_sufficient": true,
  "reason": "질문한 카드 사용처 기준이 검색된 청크에 직접 설명되어 있음",
  "source_chunk_ids": ["pdf-page-12-chunk-2"]
}
```

`generate_answer`는 `source_chunk_ids`에 포함된 청크만 근거로 사용한다. grader가 `is_sufficient: false`를 반환하면 `fallback_no_answer`로 이동한다.

## 6. 백엔드 책임

백엔드는 작은 모듈 단위로 책임을 나눈다. 큰 의존 방향은 `api → chat → ontology·graph`, `graph → rag → core`이고, 하위 폴더가 상위 폴더를 import하지 않는지 `backend/tests/test_architecture.py`가 검사한다. 평가 기준선인 `rules`는 `graph`가 import한다. 응답 스키마(`api/schemas.py`)는 여러 모듈이 함께 쓴다.

### `chat`

- 질문을 일반 대화·온톨로지·RAG로 나눈다(`routing.py`).
- RAG 답에 결론 가드를 적용하고, 필요하면 안내 답으로 바꾼다.

### `ontology`

| 구성 | 역할 |
|---|---|
| `schema.yaml`, `instances/*.yaml` | 메타데이터·인스턴스 원본(객체 23·링크 22·액션 7) |
| `loader.py`, `build_db.py` | 검증 후 임시 파일로 빌드 → `os.replace`로 교체 |
| `layer.py` | `OntologyLayer`: 읽기 전용 연결, 메타데이터로만 조회·액션 실행, 감사 기록 |
| `api.py` | 범용 API 3개(`/api/v1/ontology/types`·`objects/{type}`·`actions/{action}`) |
| `handlers/` | 판정 6개(자격·지출·상실·성공금·회차·예외) + 조회. 객체 ID·기준값은 코드에 두지 않는다 |
| `rag/` | 연결(`linker`), 답변(`answer`: 결론 템플릿·결론 가드), 답변기(`service`), 로컬 CLI(`ask`) |

### `indexing`

- 안내책자 OCR 결과(JSONL)를 읽는다. PDF에 텍스트 레이어가 없어 OCR은 사전에 실행한다.
- 페이지 번호를 유지하며 페이지별로 시맨틱 청킹한다.
- 임베딩을 생성한다.
- 문서, 벡터, 메타데이터를 FAISS에 저장하고 재현용 `manifest.json`을 남긴다.
- 추출 품질 지표를 출력하고 비정상적인 추출 결과를 실패로 처리한다.

### `rag`

- 정보 질문 보완 경로에서만 쓴다.
- FAISS + BM25 하이브리드 retriever를 생성한다.
- 답변 프롬프트를 정의한다.
- 검색된 문서를 프론트엔드에 표시 가능한 source 객체로 정규화한다.
- top-k 같은 RAG 설정을 관리한다.
- 단계 사이에 주고받는 타입(`models.py`)과 Redis 검색 결과 캐시(`cache.py`)를 둔다.

### `graph`

- LangGraph state를 정의한다.
- 그래프 노드를 구현한다.
- 답변 생성과 fallback 분기를 처리한다.
- 향후 공식 검색 확장 지점을 기존 PDF RAG 흐름과 분리한다.

### `api`

- FastAPI 라우트를 제공한다.
- 요청과 응답 스키마를 검증한다.
- 그래프 출력을 프론트엔드 친화적인 JSON으로 변환한다.
- 스트리밍 요청에서는 답변을 줄 단위 `text/event-stream` 이벤트로 보낸다. RAG 답은 결론 가드를 적용하려고 끝까지 받은 뒤 보낸다.
- 알려진 오류를 안정적인 error code로 반환한다.

## 7. 프론트엔드 책임

프론트엔드는 참여자용 채팅 경험에 집중하는 Next.js 앱이다.

### 주요 컴포넌트

- `ChatPage`: 메인 페이지와 브라우저 세션 대화 상태를 관리한다.
- `MessageList`: 사용자 메시지와 챗봇 메시지를 순서대로 표시한다.
- `ChatInput`: 질문 입력과 전송을 처리한다.
- `QuickQuestionBar`: 자주 묻는 질문 버튼을 표시한다.
- `SourceList`: 챗봇 답변 아래에 PDF 페이지와 excerpt를 표시한다.

### 상태 관리

대화 상태는 브라우저에만 둔다. MVP에서는 계정, 쿠키 기반 대화 복원, 서버 DB 저장을 사용하지 않는다.

## 8. 데이터 계약

### Chat Request

```json
{
  "question": "청년수당 카드는 어디에서 사용할 수 있나요?"
}
```

### Chat Response

성공 계열 응답은 HTTP 200을 사용한다. PDF 근거가 부족한 경우도 시스템 오류가 아니므로 HTTP 200으로 반환한다.

```json
{
  "answer": "청년수당 사용처는 안내책자의 사용 기준에 따라 확인해야 합니다...",
  "sources": [
    {
      "type": "pdf",
      "title": "청년수당 참여자 안내책자",
      "page": 12,
      "excerpt": "관련 문단 일부...",
      "chunk_id": "pdf-page-12-chunk-2"
    }
  ],
  "status": "answered_from_pdf",
  "needs_external_search": false
}
```

상태값 매핑:

| 답 | status | needs_external_search |
|---|---|---|
| 인사·일반 대화 | `general_answer` | false |
| 온톨로지 판정 가능·조건부, 조회 답 | `answered_from_pdf` | false |
| 온톨로지 판정 불가 | `blocked_by_policy` | false |
| 안내 답(판정 못 함, RAG 근거 부족·판정 결론) | `insufficient_pdf_evidence` | true |
| RAG 정보 답(근거 충분, 판정 표현 없음) | `answered_from_pdf` | false |

근거 부족 응답:

```json
{
  "answer": "안내책자에서 해당 내용을 확인하지 못했습니다. 최신 공식 안내 확인이 필요할 수 있습니다.",
  "sources": [],
  "status": "insufficient_pdf_evidence",
  "needs_external_search": true
}
```

### Chat Stream Response

`POST /api/v1/chat/stream`은 `/api/v1/chat`과 같은 요청 body를 받고 `text/event-stream`을 반환한다. 답변 본문은 `token` 이벤트로 누적하고, 출처와 상태는 마지막 `done` 이벤트에서 확정한다. 브라우저의 `thread_id`와 최근 대화는 요청 단위로만 사용하며 서버에 저장하지 않는다.

```text
event: token
data: {"text":"안내책자 근거로 "}

event: done
data: {"answer":"안내책자 근거로 확인한 답변입니다.","sources":[],"status":"answered_from_pdf","needs_external_search":false,"intent":"rag"}
```

### Error Response

실행 실패는 HTTP 오류 상태와 공통 error response를 사용한다. SSE 생성 중 실패도 같은 필드를 가진 `error` 이벤트로 반환한다.

```json
{
  "code": "invalid_request",
  "message": "질문을 입력하세요."
}
```

권장 HTTP 매핑:

- `400 invalid_request`: 질문이 비었거나 1,000자를 넘음.
- `409 index_missing`: FAISS 인덱스가 없음(indexing·검색 모듈 오류 코드, 챗봇 응답에는 나오지 않음).
- `500 internal_error`: 예상하지 못한 서버 오류("서버 오류가 발생했습니다.").
- SSE `error` 이벤트 `generation_error`: 스트리밍 중 답변 생성 실패("답변 생성 중 오류가 발생했습니다.").
- `500 indexing_error`: indexing 실행 실패.

## 9. 권장 로컬 디렉터리 구조

```text
backend/
  app/
    api/
    chat/
    graph/
    indexing/
    rag/
    core/
    ontology/
      schema.yaml
      instances/
      handlers/
      rag/
  ontology.db
  audit.db
  faiss_rag_final/
frontend/
Data/
  youth_allowance.pdf
  upstage_youth_allowance_parse.jsonl
docs/
  PRD.md
  architecture.md
```

`backend/faiss_rag_final`은 indexing 명령으로 다시 만들 수 있는 로컬 데이터로 취급한다. `backend/ontology.db`도 YAML에서 다시 만드는 파생물이다(`cd backend && python -m app.ontology.build_db`). `audit.db`는 별도 파일이라 재빌드해도 남는다.

## 10. 설정

설정은 `.env`에서 읽는다.

예상 환경변수:

- `OPENAI_API_KEY`
- `LANGSMITH_API_KEY`
- `LANGSMITH_TRACING`
- `LANGSMITH_PROJECT`
- `LLM_TIMEOUT_SECONDS`(기본 30), `LLM_MAX_RETRIES`(기본 1): 질문 처리 중 OpenAI에 한 번 시도할 때의 제한 시간과 재시도 횟수. 기본값이면 호출 하나가 최대 60초 남짓 걸린다
- `ONTOLOGY_DB_PATH`, `ONTOLOGY_AUDIT_DB_PATH`(기본값은 `backend/` 아래 `ontology.db`·`audit.db`)

애플리케이션은 secret 값을 출력하면 안 된다. LangSmith 설정이 없어도 로컬 개발은 가능해야 하며 `LANGSMITH_TRACING`의 기본값은 비활성화다. OpenAI 설정이 없으면 indexing 또는 답변 생성 시 명확히 실패해야 한다.

### 10.1 Redis cache 직렬화 경계

- 캐시 키는 질문, 서버가 메모리에 올린 인덱스의 식별값(파일 내용 해시), 검색 설정(임베딩 모델, top-k, 후보 수,
  RRF 값)으로 만든다. 인덱스를 다시 만들고 서버를 재시작하면 이전 결과를 쓰지 않는다. 인덱스를 읽지 못하면 캐시도 쓰지 않는다.
- 검색 결과는 `rag:v7` namespace에 `page_content`, JSON으로 정규화한
  `metadata`, `score`만 저장한다.
- pickle을 읽거나 쓰지 않는다. 이전 버전 값은 조회 및 flush 대상에서 제외하고
  TTL에 따라 자연 만료시킨다.
- JSON 파싱 실패, schema/version 불일치, 예상하지 못한 타입은 cache miss다.
- Redis get/set/delete 장애는 검색 요청으로 전파하지 않는다.

### 10.2 FAISS 신뢰 경계

설치된 LangChain FAISS 포맷은 벡터 데이터 `index.faiss`와 docstore 및
index-to-document ID 매핑 `index.pkl`을 함께 로드한다. `FAISS.load_local`의
`allow_dangerous_deserialization=True`는 후자의 pickle 역직렬화 때문에 필요하다.
현행 인덱스에는 pickle을 대체하는 안전한 동등 파일이 없으므로 이번 단계에서는
포맷을 임의로 바꾸지 않는다.

위험 옵션을 사용하기 전에 다음 경계를 코드로 검사한다.

- 인덱스 디렉터리는 애플리케이션이 관리하는 `backend/` 루트 내부여야 한다.
- `index.faiss`와 `index.pkl`은 모두 존재하는 일반 파일이어야 하며 symlink는
  허용하지 않는다.
- 경로는 배포 설정으로만 정하며 요청 파라미터, 업로드 파일, 외부 URL에서 받지 않는다.
- 신뢰할 수 있는 빌드 과정에서 직접 생성한 인덱스만 배치한다. 다운로드했거나 출처와
  무결성을 검증하지 않은 인덱스는 로드하지 않는다.
- 검증 실패나 인덱스 손상은 로드하지 않고 검색 불가 오류로 처리한다. PDF에
  텍스트 레이어가 없어 PDF 기반 BM25 fallback은 두지 않는다.

### 10.3 운영 개인정보 로그 체크리스트

- 애플리케이션 로그에는 question, history, 전체 request body, 답변, LangGraph state,
  source 본문을 남기지 않는다.
- 오류 관측은 request_id, 오류 code, 처리 단계처럼 비식별 정보만 사용한다.
- thread_id가 꼭 필요할 때도 원문 대신 배포 계층에서 단방향 해시 또는 일부 마스킹을
  적용한다.
- LangSmith 추적은 기본으로 꺼져 있다. 켜도 입력·출력·오류 문구는 항상 숨기고, 단계·모델·시간·토큰 수·프롬프트
  이름과 버전만 보낸다(`core/tracing.py`).
- LLM 실패 로그에는 단계 이름과 오류 종류만 남긴다.
- reverse proxy와 API gateway에서 request/response body logging을 비활성화하고
  access log에는 경로, 상태 코드, 지연 시간만 남긴다.
- debug logging은 운영 기본값에서 비활성화하고 보존 기간과 접근 권한을 정한다.

## 11. 오류 처리

알려진 오류는 다음과 같다.

- PDF 파일 없음.
- PDF 텍스트 추출 실패.
- PDF 텍스트 추출 품질 부족.
- FAISS 인덱스 없음.
- OpenAI API 실패.
- rate limit 또는 네트워크 실패.
- 프론트엔드에서 백엔드 연결 실패.
- PDF 근거 부족.
- 온톨로지 API: `404` 없는 타입·객체, `422` 입력 오류(감사 rejected), `501` 핸들러 없음, `503` DB·메타데이터 없음, `500` 핸들러 오류.
- 챗봇에서는 온톨로지 DB를 읽을 수 없거나 판정·연결에 실패하면 HTTP 오류 대신 안내 답을 준다. 정보 질문 보완 중 FAISS 인덱스가 없을 때도 안내 답이다.

프론트엔드는 stack trace나 secret 설정을 노출하지 않고 사용자에게 이해 가능한 오류 메시지를 보여준다.

## 12. 테스트 전략

백엔드 테스트는 다음을 확인한다.

- indexing이 FAISS 인덱스와 manifest를 생성한다.
- indexing이 페이지 수, 빈 페이지 수, 추출 문자 수, 청크 수를 출력한다.
- 텍스트 추출 결과가 비정상적으로 작으면 indexing이 실패한다.
- 청크 메타데이터에 `source`, `page`, `chunk_id`가 포함된다.
- `/health`가 `ontology_db` 기준으로 `ok`·`degraded`를 반환하고, `dependencies`에 FAISS·Redis·온톨로지 DB 상태를 표시한다.
- `/chat`이 answer, sources, status, `needs_external_search`를 반환한다.
- `/chat/stream`이 답변 `token` 이벤트와 최종 `done` 이벤트를 반환한다.
- 근거가 부족하면 `insufficient_pdf_evidence`를 반환한다.
- 근거가 부족한 질문에서는 일반 지식 답변을 생성하지 않는다.
- 챗봇에서 인덱스가 없으면 `index_missing` 대신 안내 답을 준다.
- 온톨로지(`backend/tests/test_ontology_*.py`, LLM은 가짜 callable)
  - 빌드 검증(ID 규칙·허용값·링크), 범용 API, 감사 화이트리스트.
  - 판정 핸들러(코드에 객체 ID 없음 검사 포함), 조회, 연결·답변 템플릿·결론 가드.
  - 챗봇 라우팅: 판정 질문은 어떤 실패 경로에서도 RAG를 부르지 않는다.

프론트엔드 테스트 또는 수동 검증은 다음을 확인한다.

- FAQ 빠른 질문 버튼이 채팅 요청을 보낸다.
- 사용자 메시지와 챗봇 답변이 순서대로 표시된다.
- 출처 목록이 챗봇 답변 아래에 표시된다.
- 요청 중 로딩 상태가 표시된다.
- 백엔드 연결 실패 시 오류 상태가 표시된다.
- 새로고침하면 채팅 기록이 사라진다.

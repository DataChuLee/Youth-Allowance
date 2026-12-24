# 청년수당 RAG 챗봇

> 청년수당 참여자 안내책자를 기반으로 질문에 답변하고, 답변 근거가 된 PDF 페이지와 문단을 함께 제공하는 로컬 RAG 웹앱입니다.

## 데모

- 시연 영상: 별도 업로드 예정
- 실행 방식: 로컬 FastAPI 백엔드 + Next.js 프론트엔드
- 기준 문서: `Data/청년수당 참여자 안내책자.pdf`

## 프로젝트 개요

청년수당 참여자는 카드 사용처, 증빙, 자격상실, 참여 중단 등 여러 안내 사항을 PDF 안내책자에서 직접 찾아야 합니다. 이 프로젝트는 PDF 안내책자를 검색 가능한 지식 기반으로 만들고, 사용자가 자연어로 질문하면 관련 근거를 찾아 답변하는 RAG 챗봇입니다.

판정 질문(사용 가능 여부·자격·자격 상실·취업성공금·지급 회차)은 **온톨로지**로 답합니다. 안내책자의 정책 규칙을 메타데이터·인스턴스 데이터(SQLite)로 만들고, 판정 핸들러가 결론을 내며, 답변은 결론 템플릿과 쪽수·원문 인용으로 보여줍니다. 정보 질문은 온톨로지 조회를 먼저 하고, 못 찾으면 아래 PDF RAG가 보완합니다(질문 종류별 담당, 상세는 `backend/app/ontology/SPEC.md`).

단순히 LLM에게 질문을 넘기는 방식이 아니라, 안내책자에서 검색된 근거가 충분할 때만 답변을 생성합니다. PDF에서 확인되지 않은 질문은 일반 지식으로 추측하지 않고 `insufficient_pdf_evidence` 상태와 `needs_external_search=true`를 반환하도록 설계했습니다.

## 주요 기능

- 온톨로지 기반 판정·조회(범용 API `/api/v1/ontology/*`, 감사 기록) 및 질문 종류별 챗봇 라우팅
- 안내책자 OCR 결과(Upstage) 기반 시맨틱 청킹 및 FAISS 벡터 인덱싱
- 사용자 질문에 대한 PDF 기반 질의응답
- 답변별 출처 페이지, 청크 ID, 관련 문단 excerpt 표시
- LangGraph 기반 RAG 처리 흐름 구성
- 근거 부족 시 안전한 fallback 응답 반환
- FastAPI 기반 `/health`, `/chat`, `/chat/stream` API 제공
- Next.js 기반 채팅 UI, 빠른 질문 버튼, 출처 목록 렌더링
- 채팅 기록은 서버에 저장하지 않고 브라우저 세션 상태로만 유지

## 기술 스택

| 영역 | 기술 |
| --- | --- |
| Frontend | Next.js, React, TypeScript, Vitest |
| Backend | FastAPI, Python, Pydantic |
| RAG | LangChain, LangGraph |
| Ontology | SQLite + SQLAlchemy Core (메타데이터·인스턴스 테이블) |
| Vector Store | FAISS + BM25 (RRF) |
| LLM | OpenAI Chat Model, OpenAI Embeddings |
| Observability | LangSmith optional tracing |
| Test | pytest, Vitest |

## 아키텍처

```mermaid
flowchart LR
    User[사용자] --> Frontend[Next.js Frontend]
    Frontend -->|POST /api/v1/chat/stream| Backend[FastAPI Backend]
    Backend --> Router[Chat Router]
    Router -->|판정·조회| Ontology[(Ontology Layer, SQLite)]
    Router -->|정보 질문 보완| Graph[LangGraph Workflow]
    Graph --> Retriever[PDF Retriever]
    Retriever --> Search[(FAISS + BM25 RRF)]
    Graph --> Evidence[Evidence Assessment]
    Evidence --> Generator[Answer Generation]
    Generator --> Backend
    Backend --> Frontend
```

## RAG 처리 흐름

아래는 정보 질문을 RAG가 보완할 때의 흐름입니다. 판정 질문은 RAG로 가지 않고, 온톨로지가 판정하지 못하면 안내 답(확인할 수 없음 + 문의처)을 줍니다.

1. 사용자가 프론트엔드에서 질문을 입력합니다.
2. 프론트엔드는 기본적으로 `POST /api/v1/chat/stream`으로 질문, 탭 단위 `thread_id`, 최근 대화 최대 4개를 전달합니다.
3. 백엔드는 FAISS와 BM25 결과를 RRF로 결합해 PDF 청크를 검색합니다. FAISS 인덱스가 없으면 RAG 보완 없이 안내 답(확인할 수 없음 + 문의처)을 줍니다.
4. LangGraph 워크플로가 검색 결과의 근거 충분성을 판단합니다.
5. 근거가 충분하면 PDF 근거만 사용해 답변을 생성하고, 스트리밍 요청에서는 판정 표현이 있는지 끝까지 확인한 뒤 줄 단위로 보냅니다.
6. 근거가 부족하면 답변을 추측하지 않고 fallback 응답을 반환합니다.
7. 프론트엔드는 답변과 출처 목록을 함께 렌더링합니다.

## 핵심 구현 포인트

### 1. 출처 추적 가능한 PDF 인덱싱

PDF를 단순 텍스트로만 저장하지 않고, 각 청크에 `source`, `page`, `chunk_id`, `excerpt` 메타데이터를 함께 보존했습니다. 이를 통해 답변 생성 후 사용자에게 "어떤 페이지의 어떤 문단을 근거로 답했는지"를 보여줄 수 있습니다.

### 2. 근거 부족 응답 정책

RAG 챗봇에서 가장 중요한 문제는 근거 없는 답변 생성입니다. 이 프로젝트는 검색 결과가 없거나, 검색된 청크만으로 답변하기 어렵다고 판단되면 일반 지식으로 답하지 않습니다.

```json
{
  "status": "insufficient_pdf_evidence",
  "needs_external_search": true
}
```

### 3. 확장 가능한 LangGraph 워크플로

질문 처리는 검색어 생성(`plan_queries`), 검색(`retrieve_pdf`), 정책 판단(`resolve_policy`), 근거 평가(`grade_evidence`), 답변 생성(`generate_answer`), 근거 부족 안내(`fallback_no_answer`) 단계로 분리했습니다. 이후 공식 출처 검색, 관리자 문서 업로드, 답변 품질 평가 같은 기능을 추가할 수 있도록 RAG 흐름을 노드 단위로 구성했습니다.

## API 계약

### `GET /health`

```json
{
  "status": "ok",
  "dependencies": {"faiss_index": "ok", "redis_cache": "unavailable", "ontology_db": "ok"},
  "config": {"chat_model": "...", "embedding_model": "...", "retrieval_top_k": 5}
}
```

전체 `status`는 `ontology_db` 기준(`ok`·`degraded`)입니다.

### `POST /api/v1/chat`

기존 `POST /chat`은 임시 호환 경로이며 deprecated입니다. 제거 버전과 날짜는 아직
정해지지 않았으며, 확정 전에는 `Sunset` 헤더를 보내지 않습니다.

요청:

```json
{
  "question": "청년수당 카드는 어디에서 사용할 수 있나요?",
  "thread_id": "browser-tab-uuid",
  "history": []
}
```

PDF 근거 기반 답변:

```json
{
  "answer": "안내책자 근거를 바탕으로 생성된 답변입니다.",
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

근거 부족 응답:

```json
{
  "answer": "안내책자에서 해당 내용을 확인하지 못했습니다. 최신 공식 안내 확인이 필요할 수 있습니다.",
  "sources": [],
  "status": "insufficient_pdf_evidence",
  "needs_external_search": true
}
```

### `POST /api/v1/chat/stream`

요청 body는 `/api/v1/chat`과 동일합니다. 응답은 `text/event-stream`이며 프론트엔드는 `token` 이벤트로 답변을 누적하고 `done` 이벤트에서 출처와 상태를 확정합니다.

`thread_id`는 브라우저 탭 식별용이며 서버 세션 저장 키로 사용하지 않습니다. 최근 문맥은 프론트엔드가 `history`로 전달하고 서버는 요청 종료 후 폐기합니다.

```text
event: token
data: {"text":"안내책자 근거로 "}

event: done
data: {"answer":"안내책자 근거로 확인한 답변입니다.","sources":[],"status":"answered_from_pdf","needs_external_search":false,"intent":"rag"}
```

## 프로젝트 구조

```text
backend/
  app/
    api/
    chat/       # 질문 종류별 라우팅
    core/
    graph/
    indexing/
    ontology/   # schema.yaml, instances/, handlers/, rag/
    rag/
  tests/
frontend/
  app/
  components/
  lib/
  __tests__/
docs/
Data/
```

## 실행 방법

### 1. 환경 변수 설정

프로젝트 루트에 `.env` 파일을 생성합니다.

```env
OPENAI_API_KEY=...
OPENAI_CHAT_MODEL=gpt-4o-mini
OPENAI_EMBEDDING_MODEL=text-embedding-3-large
# OpenAI에 한 번 시도할 때의 제한 시간(초)과 재시도 횟수. 30초·1회면 호출 하나가 최대 60초 남짓 걸린다.
LLM_TIMEOUT_SECONDS=30
LLM_MAX_RETRIES=1
# true로 켜도 질문·답변·오류 문구는 숨기고 단계·시간·토큰 수·프롬프트 버전만 보낸다.
LANGSMITH_TRACING=false
LANGSMITH_API_KEY=...
LANGSMITH_PROJECT=youth-allowance-rag
OCR_JSONL_PATH=Data/upstage_youth_allowance_parse.jsonl
FAISS_INDEX_DIR=backend/faiss_rag_final
RETRIEVAL_TOP_K=5
# 프론트엔드 주소(쉼표 구분). 비우면 localhost:3000/3001만 허용한다.
CORS_ORIGINS=http://localhost:3001
```

프론트엔드의 API 주소는 `frontend/.env.local`에 둡니다. Next.js는 `frontend/` 폴더의 env 파일만 읽습니다.

```env
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

### 배포할 때

- 백엔드는 저장소 루트에서 `pip install -e ./backend -c backend/constraints.txt`로 설치합니다. 의존성은 `backend/pyproject.toml`에 선언하고 버전은 `backend/constraints.txt`로 고정합니다. 규칙 YAML과 인덱스 경로가 소스 폴더 기준이라 editable 설치로 씁니다.
- 백엔드 환경변수 `CORS_ORIGINS`에 배포한 프론트엔드 주소를 넣습니다. 예: `CORS_ORIGINS=https://youth.example.com`
- `NEXT_PUBLIC_API_BASE_URL`은 `npm run build`할 때 코드에 고정됩니다. 빌드 **전에** 배포한 백엔드 주소로 설정합니다. 비어 있으면 사용자 브라우저가 `http://localhost:8000`으로 요청합니다.
- 검색 인덱스(`FAISS_INDEX_DIR`)는 서버가 처음 검색할 때 한 번 읽고 재사용합니다. 인덱스를 다시 만들면 서버를 재시작합니다.

### 2. 백엔드 실행

저장소 루트에서 가상환경을 만들고 설치·테스트합니다.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -e ./backend -c backend/constraints.txt
.\venv\Scripts\python.exe -m pytest backend/tests -q
```

온톨로지 DB와 인덱스 생성, 서버 실행은 `backend/`에서 합니다. 인덱스 생성(`app.indexing.index_pdf`)에는 `Data/`의 OCR 결과와 OpenAI API 키가 필요합니다. 인덱스가 없어도 서버는 실행되며, 정보 질문의 RAG 보완만 빠집니다.

```powershell
cd backend
..\venv\Scripts\python.exe -m app.ontology.build_db
..\venv\Scripts\python.exe -m app.indexing.index_pdf
..\venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

`app.ontology.build_db`는 `app/ontology/schema.yaml`과 `instances/*.yaml`을 검증해 `backend/ontology.db`를 만듭니다(경로는 `ONTOLOGY_DB_PATH`·`ONTOLOGY_AUDIT_DB_PATH`로 바꿀 수 있음). 실제 LLM으로 온톨로지 답변만 확인하려면 `backend/`에서 다음을 실행합니다(OpenAI API 키 필요).

```powershell
..\venv\Scripts\python.exe -m app.ontology.rag.ask "쿠팡에서 키보드를 사도 되나요?"
```

### 3. 프론트엔드 실행

백엔드 서버는 켜 둔 채 새 터미널을 열고 저장소 루트에서 시작합니다.

```powershell
cd frontend
npm ci
npm test
npm run build
npm run dev
```

프론트엔드는 기본적으로 `http://localhost:3001`에서 실행됩니다. `/`는 서비스 소개, 상담 화면은 `/chat`입니다.

### 4. 화면 증거 촬영 (선택, 개발 도구)

UI 변경 PR에 수정 전후 화면을 첨부할 때 사용합니다. 저장소 루트에서 프로젝트 venv로 실행합니다.

```powershell
.\venv\Scripts\python.exe -m pip install -e "./tools[qa]"
.\venv\Scripts\python.exe -m playwright install chromium
.\venv\Scripts\python.exe -m qa_evidence tmp/scenario.json --output tmp/evidence/run-01
.\venv\Scripts\python.exe -m pytest tools/tests -q
```

시나리오 형식과 GitHub 첨부 방법은 `docs/QA_EVIDENCE.md`를 참고합니다.

## 검증 항목

- 온톨로지 DB 빌드가 오류 0건으로 끝나는지 확인
- `/health`가 정상 응답을 반환하는지 확인
- 인덱싱 후 `backend/faiss_rag_final/`에 `index.faiss`, `index.pkl`, `manifest.json`이 생성되는지 확인
- `/chat`이 `answer`, `sources`, `status`, `needs_external_search`를 반환하는지 확인
- `/chat/stream`이 `token` 이벤트와 최종 `done` 이벤트를 반환하는지 확인
- PDF 근거가 있는 질문에서 페이지와 excerpt가 표시되는지 확인
- 근거가 부족한 질문에서 fallback 응답이 반환되는지 확인
- 프론트엔드에서 빠른 질문, 로딩 상태, 출처 목록, 오류 상태가 정상 렌더링되는지 확인

## 문서

- `docs/PRD.md`: 제품 요구사항과 MVP 범위
- `docs/architecture.md`: 시스템 구조, 질문 종류별 라우팅, RAG 흐름, API 계약
- `backend/app/ontology/SPEC.md`·`CLAUDE.md`: 온톨로지 설계·판정 절차·인수조건, 모듈 구성
- `DESIGN.md`: UI 및 구현 설계 메모
- `docs/QA_EVIDENCE.md`: 화면 증거 촬영·첨부 도구 사용법

## 보안 및 제한사항

- `.env`, `venv/`, `Data/`, FAISS 인덱스는 Git에 포함하지 않습니다.
- OpenAI API Key와 LangSmith API Key는 로그에 출력하지 않습니다.
- 질문, 최근 대화 `history`, 답변, 출처 본문은 기본 애플리케이션 로그에 기록하지
  않습니다. Redis 연결 로그에도 URL이나 인증정보를 남기지 않습니다.
- MVP에서는 채팅 기록을 서버 DB에 저장하지 않습니다.
- Redis 검색 캐시는 인덱스와 검색 설정별로 나누고, `rag:v7` namespace의 최소 JSON 문서 schema만 사용합니다.
  외부 값이 손상됐거나 schema가 다르면 cache miss로 처리하며 이전 pickle 캐시는
  읽지 않습니다.
- LangChain의 현재 FAISS 저장 형식은 `index.faiss` 외에 docstore와 ID 매핑이
  pickle인 `index.pkl`을 사용합니다. 따라서 애플리케이션이 관리하는
  `backend/` 내부 고정 경로에서 신뢰할 수 있는 indexing 과정으로 직접 생성한 두
  파일만 로드합니다. 다운로드했거나 출처와 무결성을 확인하지 않은 FAISS 인덱스는
  절대 배치하거나 로드하지 않습니다.
- 안내책자 PDF는 텍스트 레이어가 없는 이미지 기반이므로, 인덱싱은 Upstage OCR
  결과(`Data/upstage_youth_allowance_parse.jsonl`)를 입력으로 사용합니다. OCR 실행
  자체는 인덱싱 명령에 포함되지 않습니다.
- 인덱싱은 `manifest.json`에 임베딩 모델, 청킹 설정, 입력 파일 해시, 청크 해시,
  커밋 SHA를 기록합니다. 평가 결과는 이 manifest와 함께 보관합니다.
- 외부 공식 출처 검색은 MVP 이후 확장 기능으로 분리했습니다.

## 향후 개선

- 서울시 또는 공식 청년수당 안내 페이지 검색 연동
- OCR 실행을 인덱싱 파이프라인에 통합
- 관리자용 문서 업로드 및 재인덱싱 기능
- 답변 품질 평가 자동화
- 배포 환경 구성 및 운영 모니터링

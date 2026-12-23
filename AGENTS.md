# Repository Guidelines

## 프로젝트 구조 및 모듈 구성

이 저장소는 청년수당 안내책자를 근거로 답하는 챗봇입니다. FastAPI 백엔드와 Next.js 프론트엔드로 구성됩니다. 판정 질문은 온톨로지로만 답하고, 정보 질문은 온톨로지 조회를 먼저 한 뒤 PDF RAG가 보완합니다.

- `README.md`는 실행 방법, 환경 변수, API 계약을 담은 프로젝트 진입 문서입니다.
- `docs/PRD.md`는 제품 범위, API 동작, 성공 기준, 수동 검증 질문을 정의합니다.
- `docs/architecture.md`는 시스템 구조, 질문 종류별 라우팅, RAG 흐름, API 계약을 설명합니다.
- 기능 폴더의 `SPEC.md`, `CLAUDE.md`, `TODO.md`는 그 기능의 요구사항, 구성, 남은 일을 기록합니다(있는 폴더만).
- `.claude/CLAUDE.md`는 에이전트 작업 흐름과 훅이 강제하는 검사를 설명합니다.
- `Data/`에는 원본 PDF와 인덱싱 입력인 Upstage OCR 결과(`upstage_youth_allowance_parse.jsonl`)가 들어갑니다. Git에서 무시되며 커밋하면 안 됩니다.
- `.env`와 `venv/`는 로컬 전용이며 Git에서 무시됩니다.
- FAISS 인덱스(`backend/faiss_rag_final/`), 온톨로지 DB(`backend/ontology.db`), 감사 DB(`backend/audit.db`)는 로컬에서 생성하며 Git에서 무시됩니다.

새 코드는 아래 구조를 따르세요.

```text
backend/app/
  api/        # 라우터, 요청·응답 스키마
  chat/       # 질문 종류별 라우팅(온톨로지·RAG 조정)
  core/       # 설정, 오류
  graph/      # LangGraph RAG 워크플로
  indexing/   # OCR 결과 청킹, FAISS 인덱스 생성
  ontology/   # 정책 규칙 데이터(YAML), 판정 핸들러, 질문 연결·답변
  rag/        # 검색, 검색 결과 캐시, 근거 판단, 답변 생성
  rules/      # 이전 규칙 계층(챗봇에서는 쓰지 않음, 평가용)
backend/tests/       # 백엔드 테스트
backend/benchmarks/  # 평가 데이터셋, 실행 도구, 결과 보고서
frontend/            # app/, components/, lib/, __tests__/
tools/               # 화면 증거 촬영 도구(qa_evidence)
docs/                # PRD, 아키텍처, QA 증거 안내
```

## 빌드, 테스트, 개발 명령

가상환경을 켠 상태를 기준으로 합니다. Windows에서 켜지 않았다면 `python` 대신 루트에서는 `venv/Scripts/python.exe`, `backend/`에서는 `../venv/Scripts/python.exe`를 쓰세요. 명령을 바꾸면 이 섹션과 `README.md`를 함께 고치세요.

저장소 루트에서 실행합니다.

- `python -m venv venv`: 로컬 Python 환경을 생성합니다.
- `python -m pip install -e ./backend -c backend/constraints.txt`: 백엔드 의존성을 고정된 버전으로 설치합니다. 의존성은 `backend/pyproject.toml`에 선언하고, 바꾸면 `backend/constraints.txt`를 다시 만드세요(명령은 `backend/pyproject.toml` 주석 참고).
- `python -m pytest backend/tests -q`: 백엔드 테스트를 실행합니다.

`backend/`에서 실행합니다.

- `python -m app.ontology.build_db`: 온톨로지 DB를 만듭니다.
- `python -m app.indexing.index_pdf`: FAISS 인덱스를 만듭니다. `Data/`의 OCR 결과와 OpenAI 키가 필요합니다.
- `python -m uvicorn app.main:app --reload --port 8000`: 백엔드 서버를 실행합니다.

`frontend/`에서 실행합니다.

- `npm ci`: `package-lock.json` 기준으로 의존성을 설치합니다.
- `npm test`, `npm run build`: 테스트와 빌드를 실행합니다.
- `npm run dev`: 개발 서버를 `http://localhost:3001`에서 실행합니다.

PR과 `main` push에서는 `.github/workflows/ci.yml`이 백엔드·프론트엔드·하네스·QA 도구 테스트를 실행합니다.

## 코딩 스타일 및 명명 규칙

`api`, `core`, `graph`, `indexing`, `ontology`, `rag`처럼 아키텍처 경계에 맞춘 작은 모듈을 사용하세요. 문서화된 LangGraph 워크플로와 맞도록 `retrieve_pdf`, `assess_evidence`, `generate_answer` 같은 이름을 선호합니다. API 스키마는 요청의 `question`, `thread_id`, `history`와 응답의 `answer`, `sources`, `status`, `needs_external_search`, `intent`를 중심으로 안정적으로 유지하세요.

Python은 4칸 들여쓰기, 공개 함수 타입 힌트, 요청/응답 계약을 위한 Pydantic 모델을 사용합니다. TypeScript/React는 `MessageList`, `SourceList` 같은 PascalCase 컴포넌트명과 camelCase 변수를 사용합니다.

클래스 기반 객체지향만 고집하지 말고, 클래스와 함수형 스타일을 목적에 맞게 함께 사용하세요. 임베딩 모델, 벡터 인덱스, DB/LLM 클라이언트, 검색기처럼 상태나 외부 리소스를 오래 들고 있어야 하는 구성요소는 `HybridRRFRetriever`, `OntologyLayer`, `OntologyAnswerer` 같은 클래스로 캡슐화합니다. 클래스의 공개 메서드는 작고 의도가 드러나야 하며, 내부 상태 변경은 필요한 범위로 제한하세요.

텍스트 정제, 청크 분할, 메타데이터 변환, 검색 결과 점수 계산, 근거 충분성 판단, 프롬프트 문자열 생성, API 응답 포맷 변환처럼 입력과 출력이 명확한 로직은 가능한 한 순수 함수로 구현하세요. 예: `chunk_page`, `rrf_merge_documents`, `document_to_source`, `build_pdf_answer_messages`. 순수 함수는 숨겨진 공유 상태에 의존하지 말고, 필요한 값은 인자로 받고 결과는 반환값으로 돌려줍니다.

코드 작성 시 복잡한 로직, 비즈니스 규칙, 예외 처리에는 이해하기 쉬운 한글 주석을 작성하세요. 특히 RAG 판단 기준, 프롬프트 제약, PDF 근거 부족 처리처럼 프로젝트 도메인 맥락이 필요한 부분은 의도를 남기세요. 단순한 대입이나 함수명만으로 의미가 명확한 코드는 주석 처리하지 마세요.

데이터 변환, 검증, RAG 처리 로직은 함수형 패턴을 우선합니다. 순수 함수, 명시적 입력/출력, 작은 조합 가능한 함수로 나누고, 공유 상태 변경은 필요한 경우로 제한하세요. FastAPI 라우터, LangGraph 상태 흐름, React 상태 관리처럼 부수효과가 자연스러운 영역은 해당 프레임워크 관례를 따릅니다.

새 기능 단위가 별도 모듈로 추가될 때는 기능별 폴더를 만들고 해당 폴더에 `TODO.md`를 생성하세요. 작은 수정이나 기존 기능 변경에는 기존 문서를 업데이트하는 것으로 충분합니다. `TODO.md`에는 결정 사항, 남은 일, 검증 항목을 계속 기록해 이후 기여자가 맥락을 빠르게 파악할 수 있게 하세요.

## 테스트 지침

백엔드 테스트는 `backend/tests/`, 프론트엔드 테스트는 `frontend/__tests__/`에 추가하세요. 도구·하네스·벤치마크 테스트는 각 폴더의 기존 위치를 따르고, 실행 명령은 도구·하네스는 `.claude/CLAUDE.md`, 벤치마크는 `backend/benchmarks/README.md`를 참고하세요. 백엔드 테스트는 PDF 인덱싱 실패, `/health`, `/api/v1/chat`, `/api/v1/chat/stream`, 온톨로지 판정·조회, 응답 상태(`general_answer`, `answered_from_pdf`, `insufficient_pdf_evidence`, `blocked_by_policy`), FAISS 인덱스가 없을 때의 안내 답을 다뤄야 합니다. 프론트엔드는 빠른 질문 버튼, 로딩 상태, 출처 렌더링, 백엔드 오류 상태를 확인하세요.

테스트 이름은 동작을 설명하도록 작성합니다. 예: `test_chat_rag_index_missing_returns_guidance`.

## 커밋 및 풀 리퀘스트 지침

커밋은 추가한 파일을 기준으로 가능한 한 분리하세요. 새 파일이 여러 개 추가되면 각 파일 또는 밀접하게 연결된 파일 묶음별로 별도 커밋을 만듭니다. 커밋 메시지는 파일명만 쓰지 말고 “무엇을 바꿨는지”가 드러나도록 `종류(범위): 설명` 형식으로 짧게 쓰세요. 종류는 `feat`, `fix`, `refactor`, `test`, `docs`, `chore`를 사용합니다. 예: `feat(rag): swap retrieved chunks for parent sections`, `docs(ontology): 판정 API 공개 유지 기록`.

기본 흐름은 `git add` → `git commit` → `git push` → PR 생성 → 리뷰/수정 → merge입니다. PR은 GitHub에 브랜치를 push한 뒤 생성합니다.

가능하면 에이전트를 활용해 다음 작업을 자동화하세요.

- 변경 파일을 확인하고 파일/기능 단위로 분류합니다.
- 각 단위별로 `git add`와 `git commit`을 실행합니다.
- 현재 작업 브랜치를 원격 저장소에 push합니다.
- GitHub CLI(`gh`)가 설정되어 있으면 PR을 생성하고 제목/본문을 작성합니다.
- PR 생성 전후로 `/review` 또는 코드 리뷰 요청을 실행해 버그, 리스크, 누락 테스트를 점검합니다.
- 리뷰 결과나 PR 코멘트를 반영하고 추가 커밋 후 다시 push합니다.

풀 리퀘스트에는 요약, 변경 영역, 수행한 검증, UI 변경 시 스크린샷을 포함하세요. 관련 이슈가 있으면 연결하세요. merge는 가능하더라도 테스트와 리뷰 상태를 확인한 뒤 사용자 확인 후 진행하세요. `.env`, `venv/`, FAISS 인덱스, `Data/` 파일은 절대 포함하지 마세요.

## 보안 및 설정

비밀 값은 `.env`에만 보관하세요. OpenAI 또는 LangSmith 키를 로그에 남기면 안 됩니다. 사용자 질문과 LangSmith 추적 정보는 민감할 수 있으므로, MVP에서는 채팅 기록을 서버에 저장하지 마세요.

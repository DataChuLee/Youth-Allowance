# core (설정·오류) TODO
> 이슈: 없음 · SPEC: ./SPEC.md

## NOW
- [ ] 확인 필요: SPEC의 설치 명령(`pip install -e ./backend`)에 `-c backend/constraints.txt` 반영(사람 승인)
- [ ] 확인 필요: `.claude/hooks/gate.py`의 `CONFIG_NAMES`에 `constraints.txt` 추가(지금은 고정만 바꾸면 커밋 전 리뷰 대조에서 빠짐)
- [ ] 요청 횟수 제한(감사 5번)은 공개 배포를 정할 때 함께 정한다
- [ ] 벤치마크도 `configure_tracing()`을 부르게 할지 정한다. 지금은 셸에 LangSmith 변수를 켜 두면 내용이 가려지지 않은 채 전송될 수 있다(추정, 2026-12-24 리뷰)
- [ ] 사람 확인: 키가 있는 로컬에서 실제 OpenAI·LangSmith 연결 한 번 확인(제한 시간, 추적에 내용이 없는지)

## DONE
- 2026-12-24 LLM 안정성·추적(SPEC "LLM 안정성·추적·캐시"): 제한 시간 30초·재시도 1회, 질문 1,000자 제한, LLM 실패 로그, `LLMStageError`, LangSmith 연결과 내용 숨김, 프롬프트 이름·버전
- 2026-12-23 `RetrievalUnavailableError`를 `rag/retrieval.py`에서 `core/errors.py`로 이동. 인덱스 검증과 검색이 함께 쓴다. HTTP 오류가 아니라 `RuntimeError`인 것은 그대로다
- 2026-12-23 `cache.py`를 `app/rag/cache.py`로 이동. 검색 결과 전용이라 `core`가 상위 폴더를 import하지 않게 함
- 2026-12-23 의존성 버전을 `backend/constraints.txt`로 고정(간접 의존성 포함, Windows·Linux 공용). 선언은 계속 `pyproject.toml`에 두고 설치할 때 `-c`로 적용한다. 시작 버전은 PR #13 CI에서 통과한 조합 그대로. 직접 의존성의 빠진 고정은 `test_constraints.py`가 검사
- 2026-11-29 CORS 허용 출처를 `CORS_ORIGINS`(쉼표 구분)로 설정 가능하게 함. 기본값은 localhost 3000/3001
- 2026-11-29 `requirements.txt` 삭제, 설치는 `pip install -e ./backend`(pyproject)로 일원화, `pyyaml` 명시
- 2026-11-29 공유 검색기 생성 구간에 락 추가(서버 시작 직후 동시 요청이 인덱스를 여러 번 읽지 않게)
- 2026-11-29 검색기 프로세스 공유(`app/rag/retrieval.py`의 `get_shared_retriever`)

## BLOCKER
- (없음)

## 리뷰 기록
- 2026-12-24 reviewer ✅ 승인 (🔴 없음). 반영: 🟡 검색어 생성 실패 결과 캐시 제외, 🟡 `langsmith` 직접 의존성 선언, 🟡 벤치마크에 실패 원인 기록, 🟡 PRD의 유사도 기준 정리, 💡 스트리밍 실패·온톨로지 연결 추적 테스트, 💡 스트림 API 설명
- 남김 💡: 검색 자체를 쓸 수 없을 때(인덱스 손상, 두 검색 모두 실패)는 장애 안내가 아니라 "안내책자 기준으로 확인할 수 없는 질문입니다"가 나간다
- 2026-11-29 reviewer ✅ 승인 (🔴 없음). 반영: 🟡 README·SPEC 설치를 `pip install -e`로(일반 설치는 rules YAML 누락·경로 기준이 site-packages로 바뀜), 🟡 검색기 생성 락, 💡 `.env.local` 문구 통일, 💡 conftest `raising=False` 제거
- 남김 🟡: `app.main`이 import 시점에 로컬 루트 `.env`를 읽어, `CORS_ORIGINS`에서 localhost:3001을 빼면 `test_cors_preflight_allows_configured_origin`이 실패한다. `CORS_ORIGINS` 변경은 재시작해야 반영된다
- 남김 💡: `agent-build.yml`·`agent-fix.yml`의 `pip install -e ./backend pyyaml`에서 `pyyaml`은 이제 중복(무해, 하네스 변경이라 이번 범위 밖)

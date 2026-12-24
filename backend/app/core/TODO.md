# core (설정·오류) TODO
> 이슈: 없음 · SPEC: ./SPEC.md

## NOW
- [ ] 확인 필요: SPEC의 설치 명령(`pip install -e ./backend`)에 `-c backend/constraints.txt` 반영(사람 승인)
- [ ] 확인 필요: `.claude/hooks/gate.py`의 `CONFIG_NAMES`에 `constraints.txt` 추가(지금은 고정만 바꾸면 커밋 전 리뷰 대조에서 빠짐)
- [ ] 감사 4~7번: 질문 길이 제한, rate limit, LLM timeout, 근거 평가 실패 처리

## DONE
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
- 2026-11-29 reviewer ✅ 승인 (🔴 없음). 반영: 🟡 README·SPEC 설치를 `pip install -e`로(일반 설치는 rules YAML 누락·경로 기준이 site-packages로 바뀜), 🟡 검색기 생성 락, 💡 `.env.local` 문구 통일, 💡 conftest `raising=False` 제거
- 남김 🟡: `app.main`이 import 시점에 로컬 루트 `.env`를 읽어, `CORS_ORIGINS`에서 localhost:3001을 빼면 `test_cors_preflight_allows_configured_origin`이 실패한다. `CORS_ORIGINS` 변경은 재시작해야 반영된다
- 남김 💡: `agent-build.yml`·`agent-fix.yml`의 `pip install -e ./backend pyyaml`에서 `pyyaml`은 이제 중복(무해, 하네스 변경이라 이번 범위 밖)

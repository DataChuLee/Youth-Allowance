# core (설정·캐시·오류) TODO
> 이슈: 없음 · SPEC: ./SPEC.md

## NOW
- [ ] 감사 4~7번: 질문 길이 제한, rate limit, LLM timeout, 근거 평가 실패 처리

## DONE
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

# QA 캡처 증거 TODO

## NOW
- [ ] `pip install -e "./tools[qa]"` + `playwright install chromium` 후 브라우저 검사(`-m browser`) 실행
- [ ] `frontend` 채팅 화면용 시나리오 작성 (빠른 질문 → 답변·출처 표시 확인)
- [ ] 실제 이슈/PR에서 `gh --attach` 게시·원격 첨부 확인 (대상 미지정)
- [ ] 전체 페이지 촬영(`full_page=True`)에서 화면 아래 고정(sticky) 요소가 중간에 그려지고 그 아래가 빈칸으로 찍힌다 (2026-11-28 채팅 화면 모바일). 뷰포트 촬영 옵션 검토

## DONE (이 저장소, 2026-11-28)
- 원본 하네스 저장소에서 `tools/qa_evidence`로 이식, `tools/pyproject.toml`로 독립 설치·테스트
- 프로젝트 `venv`에 editable 설치, `python -m qa_evidence --help` 실행 확인
- 기본 검사 `pytest tools/tests`: 27 passed, 4 deselected (browser 미실행)
- Stop 게이트(tools .py·pyproject.toml 변경 시)·CI harness job에 기본 검사 연결

## BLOCKER
- 브라우저 미설치: 실제 캡처·마스킹 동작은 이 저장소에서 아직 미확인

## 리뷰 기록
- 2026-11-28 이식 리뷰: 필수 수정 없음. SPEC·TODO의 원본 저장소 기록 분리, README·venv 명령 안내 권장 → 반영
- 💡 미반영: `__main__.py`의 `except Exception`이 내부 오류까지 `browser_unavailable`로 기록 (원본과 같은 동작)

## 원본 저장소 기록 (참고, 이 저장소의 검증 아님)
- 실제 Chromium 브라우저 검사 통과, 오류·수정 후 PNG 직접 확인
- Fieldnotes 프론트 데모(`tools/examples/qa-demo`)와 Chromium 테스트 2개

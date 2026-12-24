# chat (질문 종류별 라우팅) TODO
> 이슈: 없음 · SPEC: ../ontology/SPEC.md (⑤ 챗봇 연결)

## NOW
- (없음)

## DONE
- 2026-12-24 RAG의 근거 평가·답변 생성 LLM이 실패하면 500 대신 장애 안내 답을 준다(`core/SPEC.md`). LLM 실패가 아닌 오류는 500 그대로다
- 2026-12-23 RAG 워크플로(`graph/workflow.py`) 리팩토링. 일반 응답과 스트림이 의존성 조립·그래프 실행을 함께 쓴다. `chat`이 쓰는 `augment_question_with_history`는 공개 이름으로 바꿈. 동작 변경 없음
- 2026-12-23 의존 방향 테스트 보완: `api`를 제외한 폴더는 `api.schemas`만 import할 수 있게 검사(PR #15 자동 리뷰 의견)
- 2026-12-23 `ontology/rag/chat.py`를 `chat/routing.py`로 이동(사용자 승인). 온톨로지와 RAG를 모두 부르는 조정자라 온톨로지 밖에 둔다. 동작 변경 없음

## 결정 사항
- 큰 의존 방향: `api → chat → ontology·graph`, `graph → rag → core`. 온톨로지는 `chat`·`graph`·`rag`를 import하지 않는다(`backend/tests/test_architecture.py`가 검사)
- 응답 타입(`ChatResponse`·`Source`)은 API 계약이라 `api/schemas.py`에 두고 여러 모듈이 가져다 쓴다
- `graph → rules` 의존은 ⑥ 평가에서 기준선으로 쓴 뒤 정리한다

## BLOCKER
- (없음)

## 리뷰 기록
- 2026-12-23 reviewer ✅ 승인(🔴 없음). 반영: 🟡 의존 방향 테스트가 상대 import를 거부, 🟡 온톨로지 문서의 사용처 보완, 💡 의존 방향 설명 정확화

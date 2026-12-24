# RAG TODO

## 결정 사항

- 단계 사이에 주고받는 타입은 `rag/models.py`, 검색 결과 캐시는 `rag/cache.py`에 둔다(2026-12-23). `graph`와 서로 import하던 순환을 끊기 위해서다.
- 채팅 그래프는 FAISS + BM25(RRF) 검색 결과를 먼저 가져온 뒤, 최소 similarity 기준을 통과한 PDF 청크만 LLM 답변 생성에 전달한다.
- 인덱스가 없거나 PDF 근거가 약하면 기존 fallback 응답을 유지한다.
- LLM 답변 생성 프롬프트는 PDF 근거만 사용하도록 제한한다.
- 키워드 사전 차단은 `blocker_check.py`의 LLM 확인기를 거친다. 실제 지출이 제한 항목이 아니라고 명시한 후보만 풀고,
  호출 실패·출력 오류면 차단을 유지한다. 기준선에서 정상 질문 17개 중 10개가 키워드만으로 차단됐다(`benchmarks/BASELINE_V1.md`).
- 키워드 차단은 사전 점검에서만 판단하고, 최종 정책 판단은 근거 평가 결과만 쓴다.
- 검색기(FAISS + BM25)는 `get_shared_retriever`가 프로세스당 한 번 만들어 재사용한다(2026-11-29).
  이전에는 검색어마다 새로 만들어 질문 하나에 최대 6번, 회당 2~5초가 걸렸다. 인덱스를 다시 만들면 서버를 재시작한다.
- JSON을 돌려주는 LLM 단계(의도 분류·질의 생성·근거 평가·차단 확인)의 체인은 `llm.py`의 `create_json_chain`으로 만든다(2026-12-23). 단계별 모델·프롬프트는 `tests/test_json_llm_steps.py`가 고정한다.
- FAISS 인덱스의 신뢰 경계 검증과 로드는 `faiss_index.py`, 검색과 결과 병합은 `retrieval.py`에 둔다(2026-12-23). 검색 단계의 동작은 `tests/test_retrieval_steps.py`가 고정한다.
- 검색이나 인덱스 로드가 실패하면 `retrieval.py`가 WARNING 로그를 남긴다(2026-12-24). 한쪽 검색만 실패하면 답변은 그대로 나가 장애를 알기 어려웠다. 오류 문구에는 키 일부나 질문이 섞일 수 있어 오류 종류만 남긴다.
- 검색이 하나라도 실패한 결과는 답변에는 쓰되 캐시에 저장하지 않는다(2026-12-24). 저장하면 장애가 풀린 뒤에도 TTL 동안 품질이 낮은 답이 나간다. 실패 여부는 `retrieval.py`의 `track_search_failures`가 요청마다 따로 모은다.

- 프롬프트는 모두 `prompts.py`에 두고 이름·버전을 붙인다(2026-12-24). 문구를 바꾸고 버전을 그대로 두면 `tests/test_prompts.py`가 실패한다.
- 검색 캐시 키에 메모리에 올린 인덱스의 식별값과 검색 설정을 넣는다(2026-12-24). 질문만 쓰면 인덱스를 바꾸고 재시작해도 TTL 동안 이전 결과가 나왔다. 검색을 주입한 실행은 캐시를 쓰지 않는다. 검색어 생성 프롬프트처럼 결과를 바꾸는 변경은 `CACHE_NAMESPACE`를 직접 올린다.
- 검색어 생성 LLM이 실패해 원 질문만으로 찾은 결과도 캐시에 저장하지 않는다(2026-12-24, 리뷰 의견).

## 남은 일

- LLM 기반 evidence grader를 추가해 단순 score 기준보다 보수적으로 근거 충분성을 판단한다.
- 실제 안내책자 인덱스와 OpenAI API로 수동 질문 세트를 검증한다.
- similarity threshold와 top-k 값을 수동 검증 결과에 맞춰 조정한다.

## 검증 항목

- `venv\Scripts\python.exe -m pytest backend\tests`
- `venv\Scripts\python.exe -m app.indexing.index_pdf`
- 인덱싱 후 `/chat`에 대표 질문을 보내 `answered_from_pdf`와 출처 렌더링을 확인한다.

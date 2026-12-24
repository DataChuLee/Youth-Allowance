# core

## 목적 / 역할
> 설정(`config.py`), 앱 오류 타입(`errors.py`), LLM 호출 공통 규칙(`llm.py`), LangSmith 추적(`tracing.py`).

## 의존성 / 연관 모듈
- 의존: pydantic-settings, langsmith
- 사용됨: `app.main`과 나머지 `app` 하위 폴더 전체

## 기술 결정 사항
- `get_settings()`는 `lru_cache`라 import 시점에 부르지 않는다. 테스트가 바꾼 환경변수가 반영되지 않기 때문이다. `main.py`의 CORS는 `Settings()`를 새로 만들어 읽는다.
- `CORS_ORIGINS`는 쉼표 구분 문자열로 받고 `Settings.cors_origin_list`로 나눈다. 배포 플랫폼의 환경변수 입력에 JSON을 넣지 않아도 되게 하려는 것이다.
- import 시점에 `Settings()`를 만들기 때문에 `OPENAI_API_KEY`가 없으면 서버가 시작할 때 바로 실패한다(배포 설정 누락을 일찍 드러냄).
- 질문 처리에 쓰는 OpenAI 클라이언트는 `llm.openai_client_options()`로 만든다. LangChain은 지정하지 않으면 제한 시간을 두지 않는다.
- 답에 꼭 필요한 LLM 단계는 `llm.llm_stage()`로 감싼다. 라우터는 `LLMStageError`만 장애 안내 답으로 바꾸고, 단계 밖의 오류는 500으로 둔다. 단계 안에서는 오류 종류를 가리지 않는다. OpenAI의 비정상 응답이 `TypeError`로도 올라와, 종류로 거르면 LLM 실패가 500이 될 수 있다. 대신 로그의 오류 종류로 구분한다.
- 프롬프트는 `llm.Prompt`(이름·버전)로 정의한다. 문구를 바꾸면 버전을 올리고 `tests/test_prompts.py`에 새 줄을 더한다.
- 추적은 서버 시작 때(`main.py` lifespan)와 `ontology/rag/ask.py`, `benchmarks/run_*.py`에서 `configure_tracing()`으로 정한다. 꺼져 있을 때도 명시적으로 꺼서 셸에 남은 추적 변수로 내용이 전송되지 않게 한다. LangSmith의 입력·출력 숨김은 오류 문구를 가리지 않아 anonymizer로 따로 가린다.

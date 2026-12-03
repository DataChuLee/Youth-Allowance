# core

## 목적 / 역할
> 설정(`config.py`), Redis 쿼리 캐시(`cache.py`), 앱 오류 타입(`errors.py`).

## 의존성 / 연관 모듈
- 의존: pydantic-settings, redis
- 사용됨: `app.main`, `app.api`, `app.graph`, `app.rag`

## 기술 결정 사항
- `get_settings()`는 `lru_cache`라 import 시점에 부르지 않는다. 테스트가 바꾼 환경변수가 반영되지 않기 때문이다. `main.py`의 CORS는 `Settings()`를 새로 만들어 읽는다.
- `CORS_ORIGINS`는 쉼표 구분 문자열로 받고 `Settings.cors_origin_list`로 나눈다. 배포 플랫폼의 환경변수 입력에 JSON을 넣지 않아도 되게 하려는 것이다.
- import 시점에 `Settings()`를 만들기 때문에 `OPENAI_API_KEY`가 없으면 서버가 시작할 때 바로 실패한다(배포 설정 누락을 일찍 드러냄).

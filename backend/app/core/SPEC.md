# 배포 준비 (감사 1·2·3) SPEC
> 상태: 승인됨 (2026-11-29)
> 이슈: 없음 (ponytail-audit 2026-11-29 결과 1·2·3번)

서버에 올리기 전에 막히는 세 가지를 고친다. 질문마다 검색 인덱스를 다시 읽는 문제, 배포 주소에서 CORS가 막히는 문제, Linux에서 설치가 안 되는 `requirements.txt`.

## 왜 (문제)
- 질문 하나에 검색어가 최대 6개이고, 검색어마다 FAISS 파일을 읽고 BM25를 새로 만든다(로컬 측정 2~5초/회).
- CORS 허용 출처가 localhost로 고정돼 배포 도메인의 프론트가 API를 부를 수 없다.
- `requirements.txt`에 Windows 전용 `pywin32`가 있어 Linux 설치가 실패한다.

## 무엇을 (요구사항)
- 검색기(FAISS + BM25)는 프로세스에서 처음 쓸 때 한 번 만들고 재사용한다. 인덱스를 다시 만들면 서버를 재시작한다.
- CORS 허용 출처는 환경변수 `CORS_ORIGINS`(쉼표 구분)로 정한다. 기본값은 지금의 localhost 4개다.
- `requirements.txt`를 지우고 설치는 `pip install -e ./backend`(pyproject) 하나로 한다. 앱이 직접 쓰는 `PyYAML`을 pyproject에 적는다.
- README에 배포 설정(`CORS_ORIGINS`, 프론트 빌드 전 `frontend/.env.local`의 `NEXT_PUBLIC_API_BASE_URL`)을 적는다.

## 인수조건
- [x] 같은 설정으로 검색을 여러 번 해도 검색기 생성(FAISS 로드)은 한 번만 일어난다
- [x] 인덱스가 없어 첫 생성이 실패하면 실패를 저장하지 않고, 다음 호출에서 다시 시도한다
- [x] `CORS_ORIGINS="https://a.example, https://b.example"`이면 두 출처의 preflight가 허용되고 다른 출처는 허용되지 않는다
- [x] `CORS_ORIGINS`가 없으면 기존 localhost 4개가 허용된다
- [ ] `requirements.txt`가 없어도 CI(`pip install -e ./backend`)와 backend pytest가 통과한다

## 범위 밖
- 질문 길이 제한, rate limit, LLM timeout, 근거 평가 실패 처리 (감사 4~7번)
- Dockerfile·배포 플랫폼 설정 (배포 환경 미정)
- 인덱스 무중단 교체(hot reload)

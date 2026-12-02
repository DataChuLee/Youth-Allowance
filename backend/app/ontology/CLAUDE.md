# 온톨로지 기반 RAG (ontology)

## 목적 / 역할
> 안내책자의 정책 규칙을 온톨로지(메타데이터 + 인스턴스)로 SQLite에 두고, 메타데이터만 읽는 범용 API로 조회·판정한다. RAG는 이 API를 도구로 쓴다.

## API 엔드포인트 (③ 구현됨, `api.py`)
| 메서드 | 경로 | 설명 |
|--------|------|------|
| GET    | /api/v1/ontology/types | 객체·속성·링크·액션 정의 |
| GET    | /api/v1/ontology/objects/{type} | 인스턴스 조회, 링크 따라가기 |
| POST   | /api/v1/ontology/actions/{action} | 액션 정의 확인 → 입력 검증 → 핸들러 → 감사기록 |

## 모듈 (② 구현됨)
| 파일 | 역할 |
|---|---|
| `schema.yaml` | 메타데이터 원본(객체 23·링크 22·액션 6) |
| `instances/*.yaml` | 인스턴스 원본(쪽 묶음별, 파일 이름순으로 읽음) |
| `schema.py` | `load_schema()` → `Schema` 데이터클래스 |
| `validate.py` | `validate_instances()`(순수 함수, errors·warnings), `link_id()`(결정적 링크 ID) |
| `models.py` | 메타 테이블 + 메타로 만든 인스턴스 테이블(SQLAlchemy Core) |
| `loader.py` | `build_ontology_db()`: 임시 파일 빌드 → `os.replace`, 감사 1건 |
| `audit.py` | `record_audit()`: 객체 ID·event만 저장, WAL |
| `build_db.py` | CLI: `cd backend && python -m app.ontology.build_db` |
| `errors.py` | 404 not_found · 422 invalid · 503 unavailable · 500 handler_error · 501 not_implemented |
| `layer.py` | `OntologyLayer`: ontology.db의 meta_* 테이블을 읽어 `list_types`·`get_objects`(필터·follow·depth)·`run_action`(검증→핸들러→감사). 핸들러용 `get_object`·`links_of` |
| `api.py` | 범용 주소 3개 + `get_layer()`(Depends, 핸들러 레지스트리 `default_handlers()`) |

## 의존성 / 연관 모듈
- 의존: `app.core.config`(DB 경로), SQLAlchemy, PyYAML
- 사용됨: `app.api.routes`(③), `app.graph.workflow`(⑤)

## 기술 결정 사항
- 원본은 YAML(`schema.yaml`, `instances/*.yaml`), DB는 재빌드되는 파생물. 감사 DB는 별도 파일이라 재빌드해도 남는다
- SQL 식별자는 메타데이터에서 온 값만 쓴다. 메타에 없는 타입·속성·링크·액션은 조회도 실행도 하지 않는다
- 판정 기준값(나이 범위, 비율, 기준일 등)은 코드가 아니라 인스턴스 데이터에 둔다
- 레이어는 요청마다 읽기 전용(sqlite `mode=ro`) 연결을 열고 닫는다. 재빌드(os.replace)를 막지 않기 위해서다
- 응답의 근거는 쪽수만 준다. 원문 인용은 메타데이터 `public: false`(Citation.quote)로 표시해 Citation 조회·follow 대상에서도 빼고, 필터로도 쓸 수 없다. 핸들러는 `get_object(..., include_private=True)`로 읽는다. 역방향 링크는 `follow=^링크명`
- 감사 result는 화이트리스트(verdict·status·citation_ids·`*_id`·`*_ids` 등)만 남긴다. 응답에는 핸들러 결과를 그대로 준다
- 쪽 번호는 안내책자 인쇄 쪽 = PDF 쪽(1~35)
- 객체의 `citations`는 `cited_by` 링크로도 저장한다
- `03_spending.yaml`은 rules/spending.yaml(사람 검토)에서 변환했다. 이후 바뀐 판정은 건강보험료 계좌이체 conditional뿐이다

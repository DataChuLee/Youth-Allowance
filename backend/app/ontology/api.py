"""범용 온톨로지 API. 타입별 주소 없이 주소 3개로 모든 타입을 다룬다.

    GET  /api/v1/ontology/types
    GET  /api/v1/ontology/objects/{type_name}?id=&follow=&depth=&<속성>=<값>
    POST /api/v1/ontology/actions/{action_name}

타입이 늘어도 이 파일은 바뀌지 않는다. 판단은 모두 OntologyLayer가 메타데이터로 한다.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request

from app.core.config import get_settings
from app.ontology.layer import Handler, OntologyLayer

RESERVED_QUERY_KEYS = frozenset({"id", "follow", "depth"})

router = APIRouter(prefix="/ontology", tags=["ontology"])


def default_handlers() -> dict[str, Handler]:
    """handler_key(schema.yaml 액션) → 판정 핸들러."""
    from app.ontology.handlers import HANDLERS

    return dict(HANDLERS)


def get_layer() -> OntologyLayer:
    settings = get_settings()
    return OntologyLayer(settings.ontology_db_path, settings.ontology_audit_db_path, default_handlers())


@router.get("/types", summary="온톨로지 타입 조회", description="객체·속성·링크·액션 정의를 반환합니다.")
def list_types(layer: OntologyLayer = Depends(get_layer)) -> dict:
    return layer.list_types()


@router.get(
    "/objects/{type_name}",
    summary="온톨로지 인스턴스 조회",
    description=(
        "메타데이터로 테이블을 찾아 인스턴스를 읽습니다. `id`, `follow`(링크 이름, 역방향은 `^링크명`), "
        "`depth`(1~3) 외의 쿼리 파라미터는 속성 필터입니다. 근거는 쪽수만 반환합니다."
    ),
)
def get_objects(
    type_name: str,
    request: Request,
    id: str | None = Query(default=None),
    follow: str | None = Query(default=None),
    depth: int = Query(default=1),
    layer: OntologyLayer = Depends(get_layer),
) -> list[dict]:
    filters = {k: v for k, v in request.query_params.items() if k not in RESERVED_QUERY_KEYS}
    return layer.get_objects(type_name, object_id=id, filters=filters, follow=follow, depth=depth)


@router.post(
    "/actions/{action_name}",
    summary="온톨로지 액션 실행",
    description="액션 정의 확인 → 입력 검증 → 핸들러 호출 → 감사기록. 모든 액션은 읽기 전용 판정·계산입니다.",
)
def run_action(
    action_name: str,
    payload: dict[str, Any] = Body(default_factory=dict),
    layer: OntologyLayer = Depends(get_layer),
) -> dict:
    return layer.run_action(action_name, payload, actor="api")

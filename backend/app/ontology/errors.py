"""온톨로지 레이어 오류. main.py의 AppError 핸들러가 {"code", "message"}로 응답한다."""

from app.core.errors import AppError


class OntologyNotFoundError(AppError):
    """메타데이터에 없는 타입·액션, 또는 없는 ID."""

    error_code = "ontology_not_found"
    status_code = 404


class OntologyInvalidError(AppError):
    """메타데이터에 없는 속성 필터·링크, 허용 범위 밖 depth, 액션 입력 검증 실패."""

    error_code = "ontology_invalid_request"
    status_code = 422


class OntologyUnavailableError(AppError):
    """온톨로지 DB가 아직 빌드되지 않았다."""

    error_code = "ontology_unavailable"
    status_code = 503


class OntologyHandlerError(AppError):
    """액션 핸들러가 예외를 냈다."""

    error_code = "ontology_handler_error"
    status_code = 500


class OntologyNotImplementedError(AppError):
    """액션 정의는 있지만 핸들러가 등록되지 않았다."""

    error_code = "ontology_not_implemented"
    status_code = 501

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import health_router, legacy_router, router
from app.core.config import Settings
from app.core.errors import AppError
from app.core.tracing import configure_tracing
from app.ontology.api import router as ontology_router

# uvicorn 기본 로깅 설정은 uvicorn 로거에만 형식을 붙이므로, 시작 경고가 "WARNING:" 형식으로 보이게 같은 로거를 쓴다.
logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = Settings()
    configure_tracing(settings)
    # DB가 없으면 챗봇이 오류 없이 모든 질문에 안내 답만 주므로, 서버는 띄우되 로그로 알린다.
    db_path = settings.ontology_db_path
    if not db_path.is_file():
        logger.warning(
            "온톨로지 DB가 없습니다: %s. 판정·조회 대신 안내 답만 나갑니다. "
            "backend 폴더에서 `python -m app.ontology.build_db`로 만드세요.",
            db_path,
        )
    yield


app = FastAPI(
    title="청년수당 안내 챗봇 API",
    description=(
        "서울시 청년수당 안내책자를 기반으로 하이브리드 RAG(FAISS + BM25) + LangGraph 워크플로우로 "
        "질문에 답변하는 챗봇 API입니다. 멀티턴 대화 및 출처 score 반환을 지원합니다."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    # get_settings()는 결과를 캐시하므로 import 시점에 부르면 테스트가 바꾼 환경변수가 반영되지 않는다.
    allow_origins=Settings().cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(router, prefix="/api/v1")
app.include_router(ontology_router, prefix="/api/v1")
app.include_router(legacy_router)


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.error_code, "message": exc.message},
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, __: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"code": "invalid_request", "message": "요청 형식이 올바르지 않습니다."},
    )


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = "not_found" if exc.status_code == 404 else "http_error"
    message = str(exc.detail) if isinstance(exc.detail, str) else "HTTP 요청 처리에 실패했습니다."
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": code, "message": message},
    )


@app.exception_handler(Exception)
async def unexpected_error_handler(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={"code": "internal_error", "message": "서버 오류가 발생했습니다."},
    )

import json
from collections.abc import Iterator
from functools import lru_cache

from fastapi import APIRouter, Response
from fastapi.responses import StreamingResponse

from app.api.schemas import (
    ChatRequest,
    ChatResponse,
    ErrorResponse,
    HealthConfig,
    HealthDependencies,
    HealthResponse,
)
from app.chat.routing import prepare_ontology_chat_stream, rag_info_mode_dependencies, run_ontology_chat
from app.core.config import get_settings
from app.core.errors import InvalidRequestError
from app.graph.workflow import PreparedChatStream
from app.rag.cache import get_query_cache

# 프론트엔드 입력창(ChatInput.tsx)의 제한과 같아야 한다.
MAX_QUESTION_LENGTH = 1000

router = APIRouter()
health_router = APIRouter()
legacy_router = APIRouter()


@health_router.get(
    "/health",
    response_model=HealthResponse,
    summary="서비스 헬스체크",
    description=(
        "온톨로지 DB 상태로 전체 상태를 판단합니다. FAISS 인덱스와 Redis는 정보 질문의 RAG 보완에만 쓰여 상태만 표시합니다."
    ),
)
def health() -> HealthResponse:
    settings = get_settings()

    faiss_ok = (settings.faiss_index_dir / "index.faiss").exists()
    redis_ok = get_query_cache().enabled
    ontology_ok = settings.ontology_db_path.is_file()

    # 챗봇은 온톨로지가 먼저 답한다(판정은 온톨로지만). FAISS·Redis가 없어도 서비스는 동작한다.
    overall = "ok" if ontology_ok else "degraded"

    return HealthResponse(
        status=overall,
        dependencies=HealthDependencies(
            faiss_index="ok" if faiss_ok else "missing",
            redis_cache="ok" if redis_ok else "unavailable",
            ontology_db="ok" if ontology_ok else "missing",
        ),
        config=HealthConfig(
            chat_model=settings.openai_chat_model,
            embedding_model=settings.openai_embedding_model,
            retrieval_top_k=settings.retrieval_top_k,
        ),
    )


@router.post(
    "/chat",
    response_model=ChatResponse,
    responses={400: {"model": ErrorResponse}},
    summary="단발 질의응답",
    description=(
        "청년수당 관련 질문에 대해 안내책자 근거 기반 답변을 반환합니다. "
        "`thread_id`는 탭 식별용이며, 멀티턴 문맥은 `history`로 전달합니다. 서버는 대화를 저장하지 않습니다."
    ),
)
def chat(request: ChatRequest) -> ChatResponse:
    return execute_chat(request)


@legacy_router.post(
    "/chat",
    response_model=ChatResponse,
    deprecated=True,
    responses={400: {"model": ErrorResponse}},
    summary="단발 질의응답 (deprecated)",
    description="호환성을 위한 임시 경로입니다. 새 클라이언트는 POST /api/v1/chat을 사용하세요.",
)
def legacy_chat(request: ChatRequest, response: Response) -> ChatResponse:
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = '</api/v1/chat>; rel="successor-version"'
    return execute_chat(request)


@lru_cache(maxsize=1)
def get_chat_answerer():
    """온톨로지 답변기(실제 LLM). 테스트에서는 이 함수를 바꿔 끼운다."""
    from app.ontology.rag.service import create_answerer

    return create_answerer()


@lru_cache(maxsize=1)
def get_intent_classifier():
    from app.rag.intent import create_intent_classifier

    return create_intent_classifier()


def validated_question(request: ChatRequest) -> str:
    question = request.question.strip()
    if not question:
        raise InvalidRequestError("질문을 입력하세요.")
    # 스키마의 max_length로 막으면 이유를 알 수 없는 일반 422 문구가 나가서 여기서 검사한다.
    if len(question) > MAX_QUESTION_LENGTH:
        raise InvalidRequestError(f"질문은 {MAX_QUESTION_LENGTH:,}자까지 입력할 수 있습니다.")
    return question


def execute_chat(request: ChatRequest) -> ChatResponse:
    question = validated_question(request)
    # 질문 종류별 담당: 판정은 온톨로지만, 정보는 온톨로지 조회 → 기존 RAG(정보 모드), 인사는 일반 답변.
    rag_chat, _ = rag_info_mode_dependencies()
    return run_ontology_chat(
        question,
        [message.model_dump() for message in request.history],
        answerer=get_chat_answerer(),
        classify_intent=get_intent_classifier(),
        rag_chat=rag_chat,
    )


@router.post(
    "/chat/stream",
    summary="스트리밍 질의응답 (SSE)",
    responses={400: {"model": ErrorResponse}},
    description=(
        "답변을 Server-Sent Events 형식으로 줄 단위 스트리밍합니다.\n\n"
        "이벤트 순서: `token` (반복) → `done` (최종 응답 + 출처)\n\n"
        "오류 발생 시 `error` 이벤트가 전송됩니다."
    ),
)
def chat_stream(request: ChatRequest) -> StreamingResponse:
    question = validated_question(request)
    _, rag_stream = rag_info_mode_dependencies()
    prepared = prepare_ontology_chat_stream(
        question,
        [message.model_dump() for message in request.history],
        answerer=get_chat_answerer(),
        classify_intent=get_intent_classifier(),
        rag_stream=rag_stream,
    )
    return StreamingResponse(
        stream_chat_events(prepared),
        media_type="text/event-stream",
    )


def stream_chat_events(prepared: PreparedChatStream) -> Iterator[str]:
    answer_parts: list[str] = []

    try:
        for token in prepared.chunks:
            if not token:
                continue
            answer_parts.append(token)
            yield format_stream_event("token", {"text": token})
    except Exception:
        yield format_stream_event(
            "error",
            {"code": "generation_error", "message": "답변 생성 중 오류가 발생했습니다."},
        )
        return

    full_answer = "".join(answer_parts)

    response = ChatResponse(
        answer=full_answer,
        sources=prepared.sources,
        status=prepared.status,
        needs_external_search=prepared.needs_external_search,
        intent=prepared.intent,
    )
    yield format_stream_event("done", response.model_dump())


def format_stream_event(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

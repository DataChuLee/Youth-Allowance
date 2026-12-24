from collections.abc import Iterator

from langchain_core.documents import Document
from langchain_openai import ChatOpenAI

from app.core.config import Settings
from app.core.llm import Prompt, openai_client_options
from app.rag.models import PolicyDecision
from app.rag.prompts import ANSWER, FOOD_DELIVERY_GUIDANCE, NO_EXTRA_GUIDANCE, POLICY_CONTEXT

FOOD_DELIVERY_PLATFORM_TERMS = ("배민", "배달", "배달의민족", "음식배달", "음식 배달")


def create_answer_llm(settings: Settings, prompt: Prompt) -> ChatOpenAI:
    """최종 답변용 LLM. 답변 모델만 바꿔 보는 비교 실험을 위해 질의 생성·평가 모델과 분리한다."""
    model = settings.openai_answer_model or settings.openai_chat_model
    # gpt-5 계열 추론 모델은 temperature=0을 받지 않아 기본값을 쓴다.
    sampling = {} if model.startswith("gpt-5") else {"temperature": 0}
    return ChatOpenAI(model=model, metadata=prompt.metadata, **openai_client_options(settings), **sampling)


def format_context(documents: list[Document]) -> str:
    return "\n\n".join(
        (
            f"[chunk_id={document.metadata.get('chunk_id')} "
            f"page={document.metadata.get('page')}]\n{document.page_content}"
        )
        for document in documents
    )


def is_food_delivery_platform_question(question: str) -> bool:
    return any(term in question for term in FOOD_DELIVERY_PLATFORM_TERMS)


def build_question_specific_guidance(question: str) -> str:
    if is_food_delivery_platform_question(question):
        return FOOD_DELIVERY_GUIDANCE
    return NO_EXTRA_GUIDANCE


def generate_policy_context_answer(
    question: str,
    documents: list[Document],
    settings: Settings,
) -> str:
    llm = create_answer_llm(settings, POLICY_CONTEXT)
    messages = build_policy_context_messages(question, documents)
    response = llm.invoke(messages)
    return str(response.content).strip()


def build_policy_context_messages(
    question: str,
    documents: list[Document],
) -> list[tuple[str, str]]:
    return [
        ("system", POLICY_CONTEXT.system),
        (
            "human",
            POLICY_CONTEXT.user.format(
                question=question,
                pdf_context=format_context(documents) if documents else "검색된 PDF 근거가 없습니다.",
                question_guidance=build_question_specific_guidance(question),
            ),
        ),
    ]


def stream_policy_context_answer(
    question: str,
    documents: list[Document],
    settings: Settings,
) -> Iterator[str]:
    llm = create_answer_llm(settings, POLICY_CONTEXT)
    yield from stream_chat_content(
        llm,
        build_policy_context_messages(question, documents),
    )


def generate_pdf_answer(question: str, documents: list[Document], settings: Settings) -> str:
    llm = create_answer_llm(settings, ANSWER)
    messages = build_pdf_answer_messages(question, documents)
    response = llm.invoke(messages)
    return str(response.content).strip()


def build_pdf_answer_messages(question: str, documents: list[Document]) -> list[tuple[str, str]]:
    return [
        ("system", ANSWER.system),
        (
            "human",
            ANSWER.user.format(
                question=question,
                context=format_context(documents),
            ),
        ),
    ]


def stream_pdf_answer(
    question: str,
    documents: list[Document],
    settings: Settings,
) -> Iterator[str]:
    llm = create_answer_llm(settings, ANSWER)
    yield from stream_chat_content(llm, build_pdf_answer_messages(question, documents))


def stream_chat_content(llm: ChatOpenAI, messages: list[tuple[str, str]]) -> Iterator[str]:
    for chunk in llm.stream(messages):
        content = getattr(chunk, "content", "")
        if isinstance(content, str):
            if content:
                yield content
            continue
        if content:
            yield str(content)


def build_blocked_answer(decision: PolicyDecision) -> str:
    blocker_messages = [blocker.message for blocker in decision.matched_blockers]
    detail = " ".join(dict.fromkeys(blocker_messages))
    return (
        "안내책자 근거를 기준으로 보면 해당 방식은 사용하기 어렵습니다. "
        f"{detail} "
        "가능한 항목에 해당하더라도 질문에 포함된 결제 방식, 거래 방식, 사용 목적이 사용 불가 조건과 충돌하면 불가 조건을 우선 적용해야 합니다."
    ).strip()


def build_fallback_answer() -> str:
    return "안내책자에서 해당 내용을 확인하지 못했습니다. 최신 공식 안내 확인이 필요할 수 있습니다."


def build_general_answer(question: str) -> str:
    normalized = " ".join(question.split())
    identity_terms = ("누구", "뭐하는", "정체", "소개", "할 수 있어", "기능", "사용법")
    greeting_terms = ("안녕", "하이", "hello", "hi")

    if any(term in normalized for term in identity_terms):
        return (
            "저는 서울 청년수당 참여자 안내책자를 바탕으로 청년수당 사용처, 사용 제한, "
            "카드 결제 방식, 증빙 관련 질문을 도와드리는 챗봇입니다. "
            "안내책자 근거가 충분한 경우에는 출처와 함께 답변합니다."
        )

    if any(term.lower() in normalized.lower() for term in greeting_terms):
        return (
            "안녕하세요. 저는 서울 청년수당 참여자 안내책자를 바탕으로 청년수당 사용처, "
            "제한 항목, 카드 결제, 증빙 관련 질문을 도와드리는 챗봇입니다. "
            "궁금한 내용을 물어봐 주세요."
        )

    return (
        "저는 청년수당 안내를 돕는 챗봇이라 일반 정보는 답변하지 않습니다. "
        "청년수당 사용처, 제한 항목, 카드 결제, 증빙 관련 질문을 물어봐 주세요."
    )

from collections.abc import Callable

from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.rag.llm import create_json_chain
from app.rag.models import IntentDecision
from app.rag.prompts import (
    INTENT_CLASSIFIER_SYSTEM_PROMPT,
    INTENT_CLASSIFIER_USER_PROMPT,
)

ClassifyIntent = Callable[[str], IntentDecision | dict]


def normalize_intent_decision(decision: IntentDecision | dict) -> IntentDecision:
    try:
        return IntentDecision.model_validate(decision)
    except (TypeError, ValidationError):
        return IntentDecision(intent="rag", reason="invalid classifier output")


def create_intent_classifier(settings: Settings | None = None) -> ClassifyIntent:
    resolved_settings = settings or get_settings()
    chain = create_json_chain(
        resolved_settings,
        resolved_settings.openai_chat_model,
        INTENT_CLASSIFIER_SYSTEM_PROMPT,
        INTENT_CLASSIFIER_USER_PROMPT,
    )

    def classify(question: str) -> IntentDecision:
        return normalize_intent_decision(chain.invoke({"question": question}))

    return classify

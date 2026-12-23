"""JSON을 돌려주는 LLM 단계 4개의 모델·프롬프트·출력 해석을 고정한다(실제 호출 없음)."""

import json

import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai import ChatOpenAI

from app.core.config import Settings
from app.rag import prompts
from app.rag.blocker_check import create_blocker_confirmer
from app.rag.evidence import create_evidence_grader
from app.rag.intent import create_intent_classifier
from app.rag.models import PolicyBlocker
from app.rag.query_planner import create_query_planner

SETTINGS = Settings(
    _env_file=None, openai_api_key="test-key", openai_chat_model="chat-model", openai_blocker_check_model="blocker-model"
)
DOCUMENT = Document(page_content="본문", metadata={"chunk_id": "c1", "page": 3})
CONTEXT = "[chunk_id=c1 page=3]\n본문"
BLOCKER = PolicyBlocker(key="k", label="간편결제", message="불가")


@pytest.fixture
def llm(monkeypatch) -> dict:
    recorded: dict = {}

    def generate(self, messages, *args, **kwargs):
        recorded.update(
            api_key=self.openai_api_key.get_secret_value(),
            model=self.model_name,
            temperature=self.temperature,
            messages=[(m.type, m.content) for m in messages],
        )
        content = f"```json\n{json.dumps(recorded['reply'])}\n```"
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=content))])

    monkeypatch.setattr(ChatOpenAI, "_generate", generate)
    return recorded


@pytest.mark.parametrize(
    ("create", "args", "reply", "check", "model", "system", "user", "values"),
    [
        (create_intent_classifier, ("질문",), {"intent": "general_answer"}, lambda r: r.intent == "general_answer",
         "chat-model", prompts.INTENT_CLASSIFIER_SYSTEM_PROMPT, prompts.INTENT_CLASSIFIER_USER_PROMPT,
         {"question": "질문"}),
        (create_query_planner, ("질문",), {"queries": ["확장"]}, lambda r: r.queries == ["확장"],
         "chat-model", prompts.QUERY_PLANNER_SYSTEM_PROMPT, prompts.QUERY_PLANNER_USER_PROMPT, {"question": "질문"}),
        (create_evidence_grader, ("질문", [DOCUMENT]), {"is_sufficient": True}, lambda r: r.is_sufficient is True,
         "chat-model", prompts.EVIDENCE_GRADER_SYSTEM_PROMPT, prompts.EVIDENCE_GRADER_USER_PROMPT,
         {"question": "질문", "context": CONTEXT}),
        (create_blocker_confirmer, ("질문", [BLOCKER]),
         {"checks": [{"key": "k", "spend_matches": False, "payment_matches": False}]}, lambda r: r == [],
         "blocker-model", prompts.BLOCKER_CHECK_SYSTEM_PROMPT, prompts.BLOCKER_CHECK_USER_PROMPT,
         {"question": "질문", "candidates": "- k: 간편결제 (불가)"}),
    ],
    ids=["intent", "query-planner", "evidence", "blocker"],
)
def test_json_step_uses_expected_model_and_prompt(llm, create, args, reply, check, model, system, user, values) -> None:
    llm["reply"] = reply

    result = create(SETTINGS)(*args)

    assert check(result)
    assert (llm["api_key"], llm["model"], llm["temperature"]) == ("test-key", model, 0)
    assert llm["messages"] == [("system", system.format(**values)), ("human", user.format(**values))]

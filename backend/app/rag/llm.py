from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable
from langchain_openai import ChatOpenAI

from app.core.config import Settings


def create_json_chain(settings: Settings, model: str, system_prompt: str, user_prompt: str) -> Runnable:
    """프롬프트 → LLM → JSON 파싱 체인. 의도 분류·질의 생성·근거 평가·차단 확인이 함께 쓴다."""
    llm = ChatOpenAI(api_key=settings.openai_api_key, model=model, temperature=0)
    prompt = ChatPromptTemplate.from_messages([("system", system_prompt), ("human", user_prompt)])
    return prompt | llm | JsonOutputParser()

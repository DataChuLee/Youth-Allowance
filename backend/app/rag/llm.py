from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import Runnable
from langchain_openai import ChatOpenAI

from app.core.config import Settings
from app.core.llm import Prompt, openai_client_options


def create_json_chain(settings: Settings, model: str, prompt: Prompt) -> Runnable:
    """프롬프트 → LLM → JSON 파싱 체인. 의도 분류·질의 생성·근거 평가·차단 확인이 함께 쓴다."""
    llm = ChatOpenAI(model=model, temperature=0, metadata=prompt.metadata, **openai_client_options(settings))
    template = ChatPromptTemplate.from_messages([("system", prompt.system), ("human", prompt.user)])
    return template | llm | JsonOutputParser()

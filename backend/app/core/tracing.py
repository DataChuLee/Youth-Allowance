"""LangSmith 추적 설정. 질문·답변·책자 본문·오류 문구는 보내지 않는다."""

import logging
from typing import Any

import langsmith

from app.core.config import Settings

logger = logging.getLogger(__name__)


def _hide_error(data: dict[str, Any]) -> dict[str, Any]:
    # hide_inputs·hide_outputs는 오류 문구를 가리지 않는다. 오류에는 LLM 출력이나 질문이 섞일 수 있다.
    return {**data, "error": "[숨김]"} if "error" in data else data


def configure_tracing(settings: Settings) -> bool:
    """설정에 따라 추적을 켜거나 끈다. 켰으면 True.

    SDK는 환경변수만 읽어 설정 파일의 값을 모르므로 여기서 직접 전달한다. 꺼져 있을 때도 명시적으로 꺼서,
    셸에 남은 추적 변수 때문에 내용이 가려지지 않은 채 전송되는 일을 막는다.
    """
    enabled = settings.langsmith_tracing and bool(settings.langsmith_api_key)
    if settings.langsmith_tracing and not enabled:
        logger.warning("LANGSMITH_API_KEY가 없어 추적 없이 실행합니다.")
    if not enabled:
        langsmith.configure(enabled=False)
        return False
    client = langsmith.Client(
        api_key=settings.langsmith_api_key, hide_inputs=True, hide_outputs=True, anonymizer=_hide_error
    )
    langsmith.configure(client=client, enabled=True, project_name=settings.langsmith_project or None)
    return True

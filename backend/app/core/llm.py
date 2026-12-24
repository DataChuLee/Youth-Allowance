"""LLM 호출이 함께 쓰는 규칙: 제한 시간, 실패 표시와 로그, 프롬프트 이름·버전."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from app.core.config import Settings


@dataclass(frozen=True)
class Prompt:
    """버전을 붙인 프롬프트. 문구를 바꾸면 version을 올린다(`tests/test_prompts.py`가 검사)."""

    name: str
    version: str
    system: str
    user: str
    # 질문에 따라 골라 넣는 문구. 버전 검사에 함께 넣으려고 둔다.
    extras: tuple[str, ...] = ()

    @property
    def metadata(self) -> dict[str, str]:
        """추적에 남길 정보. 어떤 프롬프트로 나온 답인지 찾을 때 쓴다."""
        return {"prompt_name": self.name, "prompt_version": self.version}


class LLMStageError(RuntimeError):
    """답을 만드는 데 꼭 필요한 LLM 단계가 실패했다. 원래 오류는 `__cause__`에 있다."""

    def __init__(self, stage: str) -> None:
        super().__init__(f"LLM 단계 실패: {stage}")
        self.stage = stage


@contextmanager
def llm_stage(stage: str) -> Iterator[None]:
    """LLM 단계의 오류를 LLMStageError로 바꿔, 코드 오류와 구분할 수 있게 한다."""
    try:
        yield
    except Exception as exc:
        raise LLMStageError(stage) from exc


def log_llm_failure(logger: logging.Logger, stage: str, exc: BaseException) -> None:
    # 오류 문구에는 질문이나 키 일부가 섞일 수 있어 종류만 남긴다.
    logger.warning("LLM 단계 실패: %s (%s)", stage, type(exc).__name__)


def openai_client_options(settings: Settings) -> dict[str, Any]:
    """질문 처리에 쓰는 OpenAI 클라이언트의 공통 옵션. LangChain은 지정하지 않으면 제한 시간을 두지 않는다."""
    return {
        "api_key": settings.openai_api_key,
        "timeout": settings.llm_timeout_seconds,
        "max_retries": settings.llm_max_retries,
    }

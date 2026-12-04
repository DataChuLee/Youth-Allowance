import os
from pathlib import Path

import pytest

# app.main이 import 시점에 Settings()를 만들기 때문에, 테스트 수집 단계에서 키가 필요하다.
# 환경변수가 없을 때만 테스트용 가짜 값을 넣는다(실제 테스트 값은 아래 isolate_env가 정한다).
# CI는 job env로 placeholder를 주지만, .env도 환경변수도 없는 로컬·클라우드 세션에는 이 줄이 필요하다.
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key")


@pytest.fixture(autouse=True)
def isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("OPENAI_CHAT_MODEL", "test-chat-model")
    monkeypatch.setenv("OPENAI_EMBEDDING_MODEL", "test-embedding-model")
    monkeypatch.setenv("FAISS_INDEX_DIR", str(tmp_path / "faiss_rag_final"))
    monkeypatch.setenv("OCR_JSONL_PATH", str(tmp_path / "ocr.jsonl"))
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.delenv("LANGCHAIN_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def reset_shared_retrievers(monkeypatch: pytest.MonkeyPatch) -> None:
    # 프로세스 공유 검색기가 테스트 사이에 남아 다른 테스트의 가짜 검색기를 돌려주지 않게 한다.
    from app.rag import retrieval

    monkeypatch.setattr(retrieval, "_SHARED_RETRIEVERS", {})

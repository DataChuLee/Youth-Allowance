from pathlib import Path

import pytest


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

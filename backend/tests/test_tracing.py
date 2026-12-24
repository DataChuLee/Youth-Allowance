"""LangSmith 추적: 설정으로 켜지고, 전송 내용에 질문·답변·본문·오류 문구가 없다.

가짜 LangSmith 서버를 로컬에 띄워 SDK가 실제로 보낸 바이트를 검사한다.
"""

import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import langsmith
import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_openai import ChatOpenAI
from langsmith import run_trees, utils

from app.core.config import Settings
from app.core.llm import LLMStageError
from app.core.tracing import configure_tracing
from app.graph import workflow
from app.graph.workflow import prepare_chat_stream, run_chat_graph
from app.main import app
from app.ontology.rag import service
from app.rag.cache import DisabledQueryCache
from app.rag.models import RetrievedDocument

SECRETS = ("SECRETQUESTION", "SECRETHISTORY", "SECRETBODY", "SECRETANSWER", "SECRETERROR")
USAGE = {"input_tokens": 4321, "output_tokens": 1, "total_tokens": 4322}


@pytest.fixture
def server(monkeypatch):
    bodies: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            bodies.append(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        do_GET = do_POST = do_PATCH = _reply

        def log_message(self, *_args) -> None:
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("LANGSMITH_ENDPOINT", f"http://127.0.0.1:{httpd.server_port}")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    # 본문을 그대로 검사할 수 있게 압축을 끈다.
    monkeypatch.setenv("LANGSMITH_DISABLE_RUN_COMPRESSION", "true")
    utils.get_env_var.cache_clear()
    yield bodies
    langsmith.configure(client=None, enabled=None, project_name=None)
    utils.get_env_var.cache_clear()
    httpd.shutdown()
    httpd.server_close()


def sent(bodies: list[bytes]) -> str:
    if run_trees._CLIENT is not None:
        run_trees._CLIENT.flush()
    return b"\n".join(bodies).decode("utf-8", "replace")


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, openai_api_key="test-key", app_env="production", **overrides)


@pytest.fixture
def fake_llm(monkeypatch):
    replies = {
        "query planner": '{"rewritten_query": "SECRETQUESTION", "queries": []}',
        "evidence grader": '{"is_sufficient": true, "support_level": "direct", "reason": "SECRETBODY", "source_chunk_ids": ["c1"]}',
        "intent classifier": '{"intent": "rag", "reason": "SECRETQUESTION"}',
    }

    def generate(_self, messages, *_args, **_kwargs):
        text = next((reply for key, reply in replies.items() if key in messages[0].content), "SECRETANSWER")
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text, usage_metadata=USAGE))])

    def stream(_self, _messages, *_args, run_manager=None, **_kwargs):
        chunk = ChatGenerationChunk(message=AIMessageChunk(content="SECRETANSWER", usage_metadata=USAGE),
                                    generation_info={"finish_reason": "stop"})
        if run_manager:
            run_manager.on_llm_new_token(chunk.text, chunk=chunk)
        yield chunk

    monkeypatch.setattr(ChatOpenAI, "_generate", generate)
    monkeypatch.setattr(ChatOpenAI, "_stream", stream)
    document = Document(page_content="SECRETBODY", metadata={"chunk_id": "c1", "page": 1})
    monkeypatch.setattr(workflow, "get_query_cache", DisabledQueryCache)
    monkeypatch.setattr(workflow, "search_cache_key", lambda question, _settings: question)
    monkeypatch.setattr(
        workflow, "retrieve_pdf_documents_with_ensemble",
        lambda _q, _s: [RetrievedDocument(document=document, score=1.0)],
    )


HISTORY = [{"role": "user", "content": "SECRETHISTORY"}]


def test_trace_has_prompt_version_and_usage_but_no_content(server, fake_llm) -> None:
    settings = make_settings(langsmith_tracing=True, langsmith_api_key="ls-key", langsmith_project="my-project")
    assert configure_tracing(settings) is True

    assert run_chat_graph("SECRETQUESTION", history=HISTORY, settings=settings).answer == "SECRETANSWER"
    assert "".join(prepare_chat_stream("SECRETQUESTION", history=HISTORY, settings=settings).chunks) == "SECRETANSWER"

    payload = sent(server)
    assert [secret for secret in SECRETS if secret in payload] == []
    for name in ("intent_classifier", "query_planner", "evidence_grader", "policy_context"):
        assert name in payload
    assert '"prompt_version":"v1"' in payload
    assert "4321" in payload
    assert "my-project" in payload
    assert "test-chat-model" in payload
    assert "grade_evidence" in payload


def test_trace_of_failed_call_hides_error_text(server, fake_llm, monkeypatch) -> None:
    def broken(*_args, **_kwargs):
        raise RuntimeError("SECRETERROR")

    monkeypatch.setattr(ChatOpenAI, "_generate", broken)
    settings = make_settings(langsmith_tracing=True, langsmith_api_key="ls-key")
    configure_tracing(settings)

    with pytest.raises(LLMStageError):
        run_chat_graph("SECRETQUESTION", history=HISTORY, settings=settings)

    payload = sent(server)
    assert "evidence_grader" in payload
    assert [secret for secret in SECRETS if secret in payload] == []


def test_trace_of_failed_stream_hides_error_text(server, fake_llm, monkeypatch) -> None:
    def broken(*_args, **_kwargs):
        raise RuntimeError("SECRETERROR")
        yield

    monkeypatch.setattr(ChatOpenAI, "_stream", broken)
    settings = make_settings(langsmith_tracing=True, langsmith_api_key="ls-key")
    configure_tracing(settings)

    with pytest.raises(RuntimeError):
        "".join(prepare_chat_stream("SECRETQUESTION", history=HISTORY, settings=settings).chunks)

    payload = sent(server)
    assert "policy_context" in payload
    assert [secret for secret in SECRETS if secret in payload] == []


@pytest.mark.parametrize("fails", [True, False])
def test_trace_of_ontology_link_has_no_content(server, monkeypatch, fails) -> None:
    def generate(*_args, **_kwargs):
        if fails:
            raise RuntimeError("SECRETERROR")
        call = {"name": "OntologyLink", "args": {"action": "lookup_objects", "object_ids": ["SECRETANSWER"]}, "id": "1"}
        message = AIMessage(content="", tool_calls=[call])
        return ChatResult(generations=[ChatGeneration(message=message)])

    monkeypatch.setattr(ChatOpenAI, "_generate", generate)
    settings = make_settings(langsmith_tracing=True, langsmith_api_key="ls-key")
    configure_tracing(settings)

    link = service.create_answerer(settings).link
    if fails:
        with pytest.raises(RuntimeError):
            link("SECRETBODY", "SECRETQUESTION")
    else:
        assert link("SECRETBODY", "SECRETQUESTION").object_ids == ["SECRETANSWER"]

    payload = sent(server)
    assert "ontology_link" in payload
    assert [secret for secret in SECRETS if secret in payload] == []


def test_nothing_is_sent_without_tracing_settings(server, fake_llm, monkeypatch) -> None:
    # 셸에 이전 방식의 변수가 남아 있어도, 가림 없이 전송되지 않는다.
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    utils.get_env_var.cache_clear()
    settings = make_settings(langsmith_tracing=False)
    assert configure_tracing(settings) is False

    run_chat_graph("SECRETQUESTION", settings=settings)

    assert sent(server) == ""


def test_tracing_without_key_warns_once_and_stays_off(server, fake_llm, caplog) -> None:
    settings = make_settings(langsmith_tracing=True)
    with caplog.at_level(logging.WARNING):
        assert configure_tracing(settings) is False

    assert run_chat_graph("SECRETQUESTION", settings=settings).answer == "SECRETANSWER"
    assert len([r for r in caplog.records if "LANGSMITH_API_KEY" in r.getMessage()]) == 1
    assert sent(server) == ""


def test_server_startup_reads_tracing_settings_from_file(server, monkeypatch, tmp_path) -> None:
    file = tmp_path / "settings.txt"
    file.write_text("LANGSMITH_TRACING=true\nLANGSMITH_API_KEY=ls-key\n", encoding="utf-8")
    monkeypatch.delenv("LANGSMITH_TRACING")
    monkeypatch.setitem(Settings.model_config, "env_file", file)

    with TestClient(app):
        assert utils.tracing_is_enabled() is True

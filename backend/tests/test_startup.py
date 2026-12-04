"""서버 시작 시 온톨로지 DB 확인: 없으면 경고 로그(서버는 그대로 뜸)."""
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

LOGGER = "uvicorn.error"


def test_startup_warns_when_ontology_db_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                caplog: pytest.LogCaptureFixture) -> None:
    missing = tmp_path / "none" / "ontology.db"
    monkeypatch.setenv("ONTOLOGY_DB_PATH", str(missing))
    # with 블록에 예외 없이 들어가면 lifespan이 끝까지 돌아 서버가 뜬 것이다.
    # /health는 캐시되는 get_settings()를 불러 tmp 경로가 다른 테스트로 새므로 부르지 않는다.
    with caplog.at_level(logging.WARNING, logger=LOGGER), TestClient(app):
        pass
    warnings = [r for r in caplog.records if r.name == LOGGER and r.levelno == logging.WARNING]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert str(missing) in message
    assert "python -m app.ontology.build_db" in message


def test_startup_silent_when_ontology_db_exists(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                caplog: pytest.LogCaptureFixture) -> None:
    db = tmp_path / "ontology.db"
    db.write_bytes(b"")
    monkeypatch.setenv("ONTOLOGY_DB_PATH", str(db))
    with caplog.at_level(logging.WARNING, logger=LOGGER), TestClient(app):
        pass
    assert not [r for r in caplog.records if r.name == LOGGER]

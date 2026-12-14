import json
import socket
import sys
import tomllib
from collections.abc import Iterator
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from shutil import copyfile
from sqlite3 import connect
from threading import Thread
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from api import main
from scripts import dev
from terracotta.dataset import DATA_DIR, Dataset, load_dataset


def test_local_quickstart_lists_configured_interpreter_ranges() -> None:
    root = DATA_DIR.parent
    guide = (root / "ARCHITECTURE.md").read_text(encoding="utf-8")
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    web = json.loads((root / "web/package.json").read_text(encoding="utf-8"))

    assert f"`{project['project']['requires-python']}`" in guide
    assert f"`{web['engines']['node']}`" in guide


@pytest.fixture
def exports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    for filename in ("mailbox.json", "crm_export.json", "signals.json", "team.json"):
        copyfile(DATA_DIR / filename, tmp_path / filename)

    def load() -> Dataset:
        return load_dataset(tmp_path)

    monkeypatch.setattr(main, "load_dataset", load)
    main.get_dataset.cache_clear()
    yield tmp_path
    main.get_dataset.cache_clear()


@pytest.mark.parametrize(
    "broken_field", ["from", "subject", "receivedDateTime", "conversationId"]
)
def test_invalid_message_produces_sanitized_readiness_failure(
    exports: Path, broken_field: str
) -> None:
    mailbox = exports / "mailbox.json"
    payload = json.loads(mailbox.read_text())
    message = payload["mailboxes"][0]["value"][0]
    if broken_field == "conversationId":
        message[broken_field] = "  "
    else:
        del message[broken_field]
    mailbox.write_text(json.dumps(payload))

    with TestClient(main.app) as client:
        for route in ("/api/health", "/api/demo"):
            response = client.get(route)
            assert response.status_code == 503
            assert response.json() == {
                "detail": "Invalid data in required export mailbox.json"
            }


def test_readiness_requires_signals_even_for_demo_summary(exports: Path) -> None:
    (exports / "signals.json").unlink()
    with TestClient(main.app) as client:
        for route in ("/api/health", "/api/demo"):
            response = client.get(route)
            assert response.status_code == 503
            assert response.json() == {
                "detail": "Cannot read required export signals.json"
            }


def test_readiness_rejects_a_directory_as_the_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(tmp_path))
    with TestClient(main.app) as client:
        response = client.get("/api/health")
        assert response.status_code == 503
        assert response.json() == {
            "detail": "TERRACOTTA_DB_PATH must be a writable SQLite file"
        }
        assert client.get("/api/demo").status_code == 200

        db_path = tmp_path / "terracotta.sqlite3"
        monkeypatch.setenv("TERRACOTTA_DB_PATH", str(db_path))
        assert client.get("/api/health").json() == {"status": "ok"}
        assert db_path.is_file()


def test_readiness_rejects_read_only_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "terracotta.sqlite3"
    monkeypatch.setenv("TERRACOTTA_DB_PATH", str(db_path))
    with TestClient(main.app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        with closing(connect(db_path)) as db:
            assert db.execute("SELECT COUNT(*) FROM rules").fetchone() == (0,)
        monkeypatch.setattr(
            "api.repository.connect",
            lambda path: connect(f"{path.as_uri()}?mode=ro", uri=True),
        )
        response = client.get("/api/health")
        assert response.status_code == 503
        assert response.json() == {
            "detail": "TERRACOTTA_DB_PATH must be a writable SQLite file"
        }


def test_dev_refuses_an_occupied_port(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as listener:
        listener.bind((dev.API_HOST, 0))
        listener.listen()
        monkeypatch.setattr(dev, "API_PORT", listener.getsockname()[1])
        with pytest.raises(RuntimeError, match="Cannot bind API"):
            dev.run()


def test_dev_windows_launch_does_not_pass_posix_file_descriptors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    popen = Mock()
    monkeypatch.setattr(dev, "OS_NAME", "nt")
    monkeypatch.setattr("scripts.dev.subprocess.Popen", popen)
    with socket.socket() as listener:
        assert dev.start_api(listener) is popen.return_value
        assert listener.fileno() == -1
    popen.assert_called_once_with(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "api.main:app",
            "--host",
            dev.API_HOST,
            "--port",
            str(dev.API_PORT),
        ]
    )


def test_health_probe_ignores_configured_proxies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            assert self.path == "/api/health"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

    with HTTPServer((dev.API_HOST, 0), HealthHandler) as server:
        monkeypatch.setattr(
            dev, "API_URL", f"http://{dev.API_HOST}:{server.server_port}"
        )
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
        monkeypatch.setenv("no_proxy", "")
        api = Mock()
        api.poll.return_value = None
        listener = Thread(target=server.serve_forever)
        listener.start()
        try:
            dev.wait_for_api(api)
        finally:
            server.shutdown()
            listener.join()

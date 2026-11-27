import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import create_app


def pytest_addoption(parser):
    parser.addoption("--postgres", action="store_true", help="Use TEST_POSTGRES_URL for portability tests")
    parser.addoption("--eval-limit", type=int, help="Run only the first N labeled cases")
    parser.addoption("--eval-output", type=Path, help="New directory for redacted evaluation results")


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for field in config.Settings.model_fields:
        monkeypatch.delenv(field.upper(), raising=False)
        monkeypatch.delenv(field.lower(), raising=False)
    monkeypatch.setattr(config, "DOTENV_PATH", tmp_path / ".env")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    # Windows may use a loopback socket pair to wake the TestClient event loop.
    connect = socket.socket.connect

    def local_connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in (
            "127.0.0.1", "::1"
        ):
            pytest.fail("Outbound network access during startup or health check")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_connect)
    with TestClient(create_app()) as test_client:
        yield test_client

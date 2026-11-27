import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app


def test_health_offline(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_startup_rejects_missing_selected_key(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    with pytest.raises(ValidationError, match="DEEPSEEK_API_KEY"), TestClient(app):
        pass

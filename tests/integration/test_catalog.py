from secrets import token_urlsafe

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient

from alembic import command
from app.database import ALEMBIC_INI
from app.main import create_app

CARRIER = {
    "id": "C1",
    "name": "Demo Freight",
    "modes": ["road"],
    "lanes": [{"origin": "BLR", "destination": "DEL"}],
    "avg_transit_days": 2,
    "reliability_score": 0.95,
}
WAREHOUSE = {"id": "W1", "location": "DEL", "capacity": 4, "current_load": 1}


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    key = token_urlsafe()
    monkeypatch.setenv("REVIEWER_API_KEY", key)
    monkeypatch.setenv("REVIEWER_ID", "dispatcher")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path.as_posix()}/catalog.db")
    command.upgrade(Config(ALEMBIC_INI), "head")
    with TestClient(create_app()) as client:
        yield client, {"X-API-Key": key}


@pytest.mark.parametrize("path,payload", [("/carriers", CARRIER), ("/warehouses", WAREHOUSE)])
def test_catalog_writes_and_reads(catalog, path, payload):
    client, credentials = catalog
    for headers in [{}, {"X-API-Key": token_urlsafe()}]:
        assert client.post(path, json=payload, headers=headers).status_code == 401
        assert client.get(path).json() == []

    created = client.post(path, json=payload, headers=credentials)
    assert created.status_code == 201
    assert created.json() == payload
    assert client.post(path, json=payload, headers=credentials).status_code == 409
    assert client.get(path).json() == [payload]


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/carriers", {**CARRIER, "lanes": []}),
        ("/carriers", {**CARRIER, "lanes": [{"origin": "BLR"}]}),
        ("/carriers", {**CARRIER, "lanes": [{"origin": "  ", "destination": "DEL"}]}),
        ("/carriers", {**CARRIER, "reliability_score": 1.1}),
        ("/warehouses", {**WAREHOUSE, "current_load": -1}),
        ("/warehouses", {**WAREHOUSE, "current_load": 5}),
        ("/warehouses", {**WAREHOUSE, "reviewer_id": "someone-else"}),
    ],
)
def test_invalid_record_creates_no_rows(catalog, path, payload):
    client, credentials = catalog
    assert client.post(path, json=payload, headers=credentials).status_code == 422
    assert client.get(path).json() == []


def test_swagger_auth_contract():
    spec = create_app().openapi()
    assert spec["components"]["securitySchemes"]["DispatcherKey"] == {
        "type": "apiKey", "in": "header", "name": "X-API-Key"
    }
    for path in ("/carriers", "/warehouses"):
        assert spec["paths"][path]["post"]["security"] == [{"DispatcherKey": []}]
        assert "security" not in spec["paths"][path]["get"]

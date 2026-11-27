import json

import pytest
from pydantic import ValidationError

from app import config
from app.config import load_settings
from app.database import database_url


def test_fake_needs_no_credentials():
    assert load_settings().llm_provider == "fake"


@pytest.mark.parametrize("provider", ["deepseek", "openai"])
def test_live_provider_requires_its_own_key_and_model(monkeypatch, provider):
    monkeypatch.setenv("LLM_PROVIDER", provider)
    key_name = f"{provider.upper()}_API_KEY"
    monkeypatch.setenv(key_name, "  ")
    with pytest.raises(ValidationError, match=key_name):
        load_settings()
    monkeypatch.setenv(key_name, "test-only")
    with pytest.raises(ValidationError, match="LLM_MODEL") as error:
        load_settings()
    assert "test-only" not in str(error.value)
    monkeypatch.setenv("LLM_MODEL", "test-model")
    assert load_settings().llm_provider == provider


def test_process_environment_overrides_dotenv(monkeypatch):
    config.DOTENV_PATH.write_text("LLM_PROVIDER=deepseek\nAPP_ENV=test\n", encoding="utf-8")
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    settings = load_settings()
    assert (settings.app_env, settings.llm_provider) == ("test", "fake")


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setenv("APP_ENV", "cloud")
    monkeypatch.setenv("REVIEWER_API_KEY", "test-only")
    monkeypatch.setenv("REVIEWER_ID", "test-reviewer")


@pytest.mark.parametrize("field", ["REVIEWER_API_KEY", "REVIEWER_ID"])
def test_cloud_ignores_dotenv_for_required_settings(cloud, monkeypatch, field):
    config.DOTENV_PATH.write_text(f"{field}=from-file\n", encoding="utf-8")
    monkeypatch.delenv(field)
    with pytest.raises(ValidationError, match=field):
        load_settings()


@pytest.mark.parametrize("url", ["", "sqlite:///./shipments.db", "postgresql+psycopg://"])
def test_cloud_requires_postgres(cloud, monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        load_settings()


def test_cloud_database_configuration(cloud, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://db.example.test/shipments")
    assert load_settings().app_env == "cloud"
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setenv("VCAP_SERVICES", '{"unrelated-service": []}')
    with pytest.raises(ValidationError, match="VCAP_SERVICES"):
        load_settings()


def test_binding_url_preserves_tls_and_explicit_database_takes_precedence(cloud, monkeypatch):
    uri = "postgresql://user:p%40ss@db.example.test/bound?sslmode=verify-full&sslrootcert=/ca.pem"
    services = {"postgresql-db": [
        {"name": "other", "credentials": {}},
        {"name": "custom-db", "credentials": {"uri": uri}},
    ]}
    monkeypatch.setenv("POSTGRES_SERVICE_NAME", "custom-db")
    monkeypatch.setenv("VCAP_SERVICES", json.dumps(services))
    resolved = database_url(load_settings())
    assert resolved.drivername == "postgresql+psycopg"
    assert resolved.password == "p@ss"
    assert resolved.query["sslrootcert"] == "/ca.pem"
    assert resolved.database == "bound"
    assert resolved.query["sslmode"] == "verify-full"
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://db.example.test/explicit")
    assert database_url(load_settings()).database == "explicit"


def test_structured_binding(cloud, monkeypatch):
    credentials = {
        "hostname": "db.example.test", "port": "5432", "dbname": "shipments",
        "username": "operator", "password": "@/?#%:",
    }
    binding = {"name": "shipment-postgres", "credentials": credentials}
    monkeypatch.setenv("VCAP_SERVICES", json.dumps({"postgresql-db": [binding]}))
    resolved = database_url(load_settings())
    assert (resolved.host, resolved.port, resolved.database) == ("db.example.test", 5432, "shipments")
    assert (resolved.username, resolved.password) == ("operator", "@/?#%:")
    assert resolved.query == {"sslmode": "require"}


@pytest.mark.parametrize("payload", [
    "malformed",
    "[]",
    '{"postgresql-db":[{"name":"other","credentials":{}}]}',
    '{"postgresql-db":[{"name":"shipment-postgres"},{"name":"shipment-postgres"}]}',
    '{"postgresql-db":[{"name":"shipment-postgres","credentials":{"password":"test-secret"}}]}',
])
def test_invalid_binding_fails_during_settings_load(cloud, monkeypatch, payload):
    monkeypatch.setenv("VCAP_SERVICES", payload)
    with pytest.raises(ValidationError, match="VCAP_SERVICES") as error:
        load_settings()
    assert "test-secret" not in str(error.value)


@pytest.mark.parametrize("source", ["DATABASE_URL", "VCAP_SERVICES"])
def test_rejects_plaintext_postgres(cloud, monkeypatch, source):
    uri = "postgres://user:test-secret@db.example.test/db?sslmode=prefer"
    payload = {"postgresql-db": [{"name": "shipment-postgres", "credentials": {"uri": uri}}]}
    monkeypatch.setenv(source, uri if source == "DATABASE_URL" else json.dumps(payload))
    with pytest.raises(ValidationError, match=source) as error:
        load_settings()
    assert "test-secret" not in str(error.value)

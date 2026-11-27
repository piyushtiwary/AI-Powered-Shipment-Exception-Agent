import os
from datetime import UTC, datetime
from secrets import token_urlsafe
from uuid import uuid4

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import command
from app.cli import seed_demo
from app.config import load_settings
from app.database import ALEMBIC_INI, create_database_engine
from app.main import create_app


@pytest.fixture
def integration_database(request, tmp_path, monkeypatch):
    if not request.config.getoption("--postgres") or not request.node.get_closest_marker("portability"):
        monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path.as_posix()}/shipments.db")
        yield
        return

    if not os.environ.get("TEST_POSTGRES_URL"):
        pytest.fail("--postgres requires TEST_POSTGRES_URL")
    url = make_url(os.environ["TEST_POSTGRES_URL"])
    if url.drivername != "postgresql+psycopg":
        pytest.fail("TEST_POSTGRES_URL must use postgresql+psycopg")
    schema = f"test_{uuid4().hex}"
    admin = create_engine(url)
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        try:
            options = f"-c search_path={schema} -c timezone=Asia/Kolkata"
            scoped = url.update_query_dict({"options": options})
            monkeypatch.setenv("DATABASE_URL", scoped.render_as_string(hide_password=False))
            yield
        finally:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
    finally:
        admin.dispose()


@pytest.fixture
def migrated(integration_database):
    command.upgrade(Config(ALEMBIC_INI), "head")
    engine = create_database_engine(load_settings())
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def demo(migrated, monkeypatch):
    key = token_urlsafe()
    monkeypatch.setenv("REVIEWER_API_KEY", key)
    monkeypatch.setenv("REVIEWER_ID", "dispatcher")
    with TestClient(create_app()) as client:
        state = client.app.state
        state.clock = lambda: datetime(2026, 1, 10, 12, tzinfo=UTC)
        seed_demo(state.engine, state.clock)
        yield client, {"X-API-Key": key}

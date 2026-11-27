from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, create_engine, event, make_url
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.pool import StaticPool

from app.config import Settings, postgres_bindings
from app.models import Base

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def dialect_insert(engine: Engine, model: type[Base]) -> postgresql.Insert | sqlite.Insert:
    if engine.dialect.name == "postgresql":
        return postgresql.insert(model)
    if engine.dialect.name == "sqlite":
        return sqlite.insert(model)
    raise ValueError(f"Unsupported database dialect: {engine.dialect.name}")


def database_url(settings: Settings) -> URL:
    if settings.database_url and settings.database_url.get_secret_value().strip():
        try:
            return make_url(settings.database_url.get_secret_value())
        except (ArgumentError, ValueError):
            raise ValueError("Invalid DATABASE_URL") from None
    if settings.app_env != "cloud":
        return make_url("sqlite:///./data/shipments.db")

    bindings = postgres_bindings(settings.vcap_services)
    if len(bindings) != 1:
        raise ValueError("Set DATABASE_URL or supply exactly one PostgreSQL binding")
    credentials = bindings[0]
    try:
        if credentials.get("uri"):
            url = make_url(credentials["uri"])
            if url.drivername.split("+")[0] not in {"postgres", "postgresql"}:
                raise ValueError
            if not url.host or not url.database:
                raise ValueError
            return url.set(drivername="postgresql+psycopg")
        return URL.create(
            "postgresql+psycopg",
            username=credentials["username"],
            password=credentials["password"],
            host=credentials["hostname"],
            port=int(credentials["port"]),
            database=credentials["dbname"],
            query={"sslmode": credentials.get("sslmode", "require")},
        )
    except (ArgumentError, KeyError, ValueError, TypeError):
        raise ValueError("Invalid PostgreSQL credentials in VCAP_SERVICES") from None


def create_database_engine(settings: Settings) -> Engine:
    url = database_url(settings)
    if url.get_backend_name() != "sqlite":
        return create_engine(
            url, connect_args={"connect_timeout": 3}, hide_parameters=True
        )

    in_memory = (
        not url.database
        or url.database == ":memory:"
        or url.query.get("mode") == "memory"
    )
    engine = create_engine(
        url,
        connect_args={"autocommit": False, "check_same_thread": False},
        poolclass=StaticPool if in_memory else None,
        hide_parameters=True,
    )
    if not in_memory and url.database and not url.database.startswith("file:"):
        directory = Path(url.database).parent

        @event.listens_for(engine, "do_connect")
        def prepare_directory(dialect, connection_record, args, kwargs):
            directory.mkdir(parents=True, exist_ok=True)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, connection_record):
        # SQLite only changes foreign_keys outside a transaction.
        connection.autocommit = True
        try:
            connection.execute("PRAGMA foreign_keys=ON").close()
        finally:
            connection.autocommit = False

    return engine


def migration_heads() -> set[str]:
    return set(ScriptDirectory.from_config(Config(ALEMBIC_INI)).get_heads())


def database_is_ready(engine: Engine, expected_heads: set[str]) -> bool:
    try:
        with engine.connect() as connection:
            heads = MigrationContext.configure(connection).get_current_heads()
            return bool(expected_heads) and set(heads) == expected_heads
    except (SQLAlchemyError, OSError):
        return False

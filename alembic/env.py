from alembic import context
from app.config import load_settings
from app.database import create_database_engine, database_url
from app.models import Base
from app.models.types import DelayReasons, UTCDateTime


def render_type(kind, obj, autogen_context):
    # Freeze the storage types in each revision, independent of future ORM changes.
    if kind == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    if kind == "type" and isinstance(obj, DelayReasons):
        return "sa.String()"
    return False


settings = load_settings()
if context.is_offline_mode():
    context.configure(
        url=database_url(settings), target_metadata=Base.metadata, literal_binds=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_database_engine(settings)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=Base.metadata,
                render_item=render_type,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()

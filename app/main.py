from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response

from app.agent.loop import provider_for
from app.api.catalog import router as catalog_router
from app.api.exceptions import router as exceptions_router
from app.api.shipments import router as shipments_router
from app.config import load_settings
from app.database import create_database_engine, database_is_ready, migration_heads
from app.services.delays import utc_now


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.settings = load_settings()
    app.state.provider = provider_for(app.state.settings)
    app.state.clock = utc_now
    app.state.migration_heads = migration_heads()
    app.state.engine = create_database_engine(app.state.settings)
    try:
        yield
    finally:
        app.state.engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(title="Shipment Exception Agent", lifespan=lifespan)
    app.include_router(catalog_router)
    app.include_router(shipments_router)
    app.include_router(exceptions_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", responses={503: {"description": "Database unavailable or migration required"}})
    def ready(request: Request, response: Response) -> dict[str, str]:
        state = request.app.state
        if database_is_ready(state.engine, state.migration_heads):
            return {"status": "ready"}
        response.status_code = 503
        return {"status": "not_ready"}

    return app


app = create_app()

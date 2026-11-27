from collections.abc import Callable
from datetime import datetime
from time import monotonic

from pydantic import BaseModel, Field
from sqlalchemy import Engine, Select, literal, select
from sqlalchemy.orm import Session

from app.agent.loop import AgentResult, run_agent
from app.agent.providers import LLMClient
from app.agent.tools import ShipmentSnapshot
from app.database import dialect_insert
from app.models import Shipment, ShipmentException
from app.services.delays import classify_delay

MAX_PAGE_SIZE = 3
PAGE_TIMEOUT = 25.0


class StaleRevision(BaseModel):
    shipment_id: str
    shipment_revision: int


class ScanPage(BaseModel):
    observed_at: datetime
    scanned: int = 0
    flagged: int = 0
    created_exception_ids: list[str] = Field(default_factory=list)
    existing_exception_ids: list[str] = Field(default_factory=list)
    skipped_stale_revisions: list[StaleRevision] = Field(default_factory=list)
    next_cursor: str | None = None


def _exception_id(shipment: Shipment, reasons: tuple[str, ...]) -> Select[tuple[str]]:
    return select(ShipmentException.id).where(
        ShipmentException.shipment_id == shipment.id,
        ShipmentException.shipment_revision == shipment.revision,
        ShipmentException.reasons == reasons,
    )


def _persist(
    engine: Engine, shipment: Shipment, reasons: tuple[str, ...], result: AgentResult,
    page: ScanPage, created_at: datetime,
) -> None:
    table = ShipmentException.__table__
    values = {
        "reasons": reasons,
        "observed_at": page.observed_at,
        "recommendation": result.recommendation.model_dump(mode="json"),
        "evidence": {
            **result.evidence,
            "shipment": ShipmentSnapshot.model_validate(shipment).model_dump(mode="json"),
        },
        "provider": result.provider,
        "model": result.model,
        "source": result.source,
        "fallback_code": result.fallback_code,
        "created_at": created_at,
    }
    # SQLite serializes this write. PostgreSQL locks the matching shipment so
    # a concurrent PATCH cannot change its revision between the check and commit.
    stored_values = [literal(value, type_=table.c[name].type) for name, value in values.items()]
    current_revision = (
        select(Shipment.id, Shipment.revision, *stored_values)
        .where(Shipment.id == shipment.id, Shipment.revision == shipment.revision)
        .with_for_update()
    )
    statement = (
        dialect_insert(engine, ShipmentException)
        .from_select(["shipment_id", "shipment_revision", *values], current_revision)
        .on_conflict_do_nothing(index_elements=["shipment_id", "shipment_revision", "reasons"])
        .returning(table.c.id)
    )
    with engine.begin() as connection:
        created = connection.scalar(statement)
        if created is not None:
            page.created_exception_ids.append(created)
            return

        winner = connection.scalar(
            _exception_id(shipment, reasons).join(Shipment).where(Shipment.revision == shipment.revision)
        )
        if winner is None:
            page.skipped_stale_revisions.append(
                StaleRevision(shipment_id=shipment.id, shipment_revision=shipment.revision)
            )
        else:
            page.existing_exception_ids.append(winner)


def scan_page(
    engine: Engine, provider: LLMClient, clock: Callable[[], datetime],
    cursor: str | None, limit: int,
) -> ScanPage:
    deadline = monotonic() + PAGE_TIMEOUT
    page = ScanPage(observed_at=clock())
    query = select(Shipment).order_by(Shipment.id).limit(limit + 1)
    if cursor is not None:
        query = query.where(Shipment.id > cursor)
    with Session(engine) as session:
        shipments = session.scalars(query).all()

    for shipment in shipments[:limit]:
        if page.scanned and monotonic() >= deadline:
            break
        reasons = classify_delay(shipment, page.observed_at)
        if reasons:
            page.flagged += 1
            with engine.connect() as connection:
                existing = connection.scalar(_exception_id(shipment, reasons))
            if existing is None:
                result = run_agent(
                    engine, shipment, page.observed_at, provider, timeout=deadline - monotonic(),
                )
                _persist(engine, shipment, reasons, result, page, clock())
            else:
                page.existing_exception_ids.append(existing)
        page.scanned += 1

    if page.scanned < len(shipments):
        page.next_cursor = shipments[page.scanned - 1].id
    return page

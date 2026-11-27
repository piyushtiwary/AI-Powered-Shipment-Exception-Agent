"""Small catalog projections for the logistics tools."""

from itertools import islice
from typing import TypedDict

from sqlalchemy import Engine, select

from app.models import Carrier, Warehouse


class CarrierOption(TypedDict):
    id: str
    avg_transit_days: float
    reliability_score: float


class WarehouseOption(TypedDict):
    id: str
    remaining_capacity: int


MAX_OPTIONS = 5


def alternate_carriers(
    engine: Engine,
    origin: str,
    destination: str,
    mode: str,
    current_id: str,
    max_days: int,
) -> list[CarrierOption]:
    statement = (
        select(
            Carrier.id,
            Carrier.avg_transit_days,
            Carrier.reliability_score,
            Carrier.lanes,
            Carrier.modes,
        )
        .where(Carrier.id != current_id, Carrier.avg_transit_days <= max_days)
        .order_by(Carrier.reliability_score.desc(), Carrier.id)
    )
    lane = {"origin": origin, "destination": destination}
    with engine.connect() as connection:
        # Match structured JSON values identically on SQLite and PostgreSQL.
        matches = (
            CarrierOption(
                id=row.id,
                avg_transit_days=row.avg_transit_days,
                reliability_score=row.reliability_score,
            )
            for row in connection.execute(statement)
            if mode in row.modes and lane in row.lanes
        )
        return list(islice(matches, MAX_OPTIONS))


def available_warehouses(
    engine: Engine, destination: str, current_id: str | None
) -> list[WarehouseOption]:
    remaining = Warehouse.capacity - Warehouse.current_load
    statement = select(Warehouse.id, remaining).where(
        Warehouse.location == destination, remaining >= 1
    )
    if current_id is not None:
        statement = statement.where(Warehouse.id != current_id)
    with engine.connect() as connection:
        rows = connection.execute(statement.order_by(Warehouse.id).limit(MAX_OPTIONS))
        return [
            WarehouseOption(id=key, remaining_capacity=space) for key, space in rows
        ]

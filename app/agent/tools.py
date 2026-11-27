"""Provider-independent tool registry bound to one scanned shipment revision."""

from collections.abc import Callable
from datetime import UTC, datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import Engine

from app.agent.providers import ToolDefinition
from app.agent.recommendations import ObservedCandidates
from app.models import Shipment
from app.repositories.logistics import (
    CarrierOption,
    WarehouseOption,
    alternate_carriers,
    available_warehouses,
)

TRANSIT_BUDGET_DAYS = 2


class UnknownTool(ValueError):
    pass


class OutsideShipmentContext(ValueError):
    pass


class ShipmentSnapshot(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)
    id: str
    revision: int
    origin: str
    destination: str
    mode: str
    carrier_id: str
    warehouse_id: str | None
    status: str
    eta: AwareDatetime
    sla_deadline: AwareDatetime
    last_tracking_update: AwareDatetime


class ScopedArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    shipment_id: str | None = None


class CarrierArguments(ScopedArguments):
    max_days: int = TRANSIT_BUDGET_DAYS


class LogisticsTools:
    def __init__(self, engine: Engine, shipment: Shipment, observed_at: datetime):
        if observed_at.utcoffset() is None:
            raise ValueError("Observation time requires a UTC offset")
        self._engine = engine
        self._shipment = ShipmentSnapshot.model_validate(shipment)
        self._observed_at = observed_at.astimezone(UTC)
        self.candidates = ObservedCandidates()
        self._tools: dict[str, tuple[type[ScopedArguments], Callable[..., dict | list]]] = {
            "get_shipment_status": (ScopedArguments, self._status),
            "estimate_delay": (ScopedArguments, self._delay),
            "find_alternate_carrier": (CarrierArguments, self._carriers),
            "find_available_warehouse": (ScopedArguments, self._warehouses),
        }

    def definitions(self) -> list[ToolDefinition]:
        return [
            {
                "name": name,
                "description": handler.__doc__ or "",
                "parameters": args.model_json_schema(),
            }
            for name, (args, handler) in self._tools.items()
        ]

    def call(self, name: str, arguments: dict) -> dict | list:
        if name not in self._tools:
            raise UnknownTool("Unknown logistics tool")
        schema, handler = self._tools[name]
        args = schema.model_validate(arguments)
        if args.shipment_id is not None and args.shipment_id != self._shipment.id:
            raise OutsideShipmentContext("Shipment is outside the scan context")
        return handler(**args.model_dump(exclude={"shipment_id"}))

    def _status(self) -> dict:
        """Return tracking facts for the shipment revision under review."""
        return self._shipment.model_dump(mode="json")

    def _delay(self) -> dict[str, float]:
        """Return projected SLA overrun and tracking age at scan time, in minutes."""
        shipment = self._shipment
        breach = shipment.eta.astimezone(UTC) - shipment.sla_deadline.astimezone(UTC)
        age = self._observed_at - shipment.last_tracking_update.astimezone(UTC)
        return {
            "minutes_past_sla": max(0.0, breach.total_seconds() / 60),
            "tracking_age_minutes": max(0.0, age.total_seconds() / 60),
        }

    def _carriers(self, max_days: int) -> list[CarrierOption]:
        """Find alternate carriers serving this lane and mode within the transit budget."""
        shipment = self._shipment
        options = alternate_carriers(
            self._engine,
            shipment.origin,
            shipment.destination,
            shipment.mode,
            shipment.carrier_id,
            max(0, min(max_days, TRANSIT_BUDGET_DAYS)),
        )
        self.candidates = ObservedCandidates(
            carrier_ids=tuple(option["id"] for option in options),
            warehouse_ids=self.candidates.warehouse_ids,
        )
        return options

    def _warehouses(self) -> list[WarehouseOption]:
        """Find alternate destination warehouses with room for this shipment."""
        options = available_warehouses(
            self._engine, self._shipment.destination, self._shipment.warehouse_id
        )
        self.candidates = ObservedCandidates(
            carrier_ids=self.candidates.carrier_ids,
            warehouse_ids=tuple(option["id"] for option in options),
        )
        return options

from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from sqlalchemy import case, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, Session
from sqlalchemy.sql.elements import ColumnElement

from app.api.auth import require_reviewer
from app.api.dependencies import Database
from app.models import Carrier, Shipment, Warehouse
from app.services.scan import MAX_PAGE_SIZE, ScanPage, scan_page

router = APIRouter(prefix="/shipments", tags=["Shipments"])
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
write_auth = [Depends(require_reviewer)]


def parse_timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    raise ValueError("Expected an ISO 8601 timestamp with a UTC offset")


Timestamp = Annotated[AwareDatetime, BeforeValidator(parse_timestamp)]


class ShipmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: Text
    origin: Text
    destination: Text
    mode: Text
    carrier_id: Text
    warehouse_id: Text | None = None
    status: Text
    eta: Timestamp
    sla_deadline: Timestamp
    last_tracking_update: Timestamp


class ShipmentRecord(ShipmentCreate):
    revision: int


class ShipmentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1, le=2147483647, strict=True)
    origin: Text | None = None
    destination: Text | None = None
    mode: Text | None = None
    carrier_id: Text | None = None
    warehouse_id: Text | None = None
    status: Text | None = None
    eta: Timestamp | None = None
    sla_deadline: Timestamp | None = None
    last_tracking_update: Timestamp | None = None

    @model_validator(mode="after")
    def validate_fields(self) -> Self:
        for field in self.model_fields_set - {"warehouse_id"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


def check_references(session: Session, carrier_id: str | None, warehouse_id: str | None) -> None:
    for model, value, field in (
        (Carrier, carrier_id, "carrier_id"), (Warehouse, warehouse_id, "warehouse_id")
    ):
        if value is not None and session.get(model, value) is None:
            raise HTTPException(status_code=422, detail=f"Unknown {field}")


@router.post("", status_code=201, dependencies=write_auth)
def create_shipment(payload: ShipmentCreate, session: Database) -> ShipmentRecord:
    shipment = Shipment(**payload.model_dump())
    session.add(shipment)
    try:
        session.flush()
        session.refresh(shipment)
        result = ShipmentRecord.model_validate(shipment)
        session.commit()
    except IntegrityError:
        session.rollback()
        check_references(session, payload.carrier_id, payload.warehouse_id)
        raise HTTPException(status_code=409, detail="Shipment ID already exists") from None
    return result


@router.get("", response_model=list[ShipmentRecord])
def list_shipments(session: Database):
    return session.scalars(select(Shipment).order_by(Shipment.id)).all()


@router.post("/scan-delays", dependencies=write_auth)
def scan_delays(
    request: Request,
    cursor: Annotated[str | None, Query(min_length=1, description="Resume after this shipment ID")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 1,
) -> ScanPage:
    state = request.app.state
    return scan_page(state.engine, state.provider, state.clock, cursor, limit)


@router.get("/{id}", response_model=ShipmentRecord)
def get_shipment(id: str, session: Database):
    shipment = session.get(Shipment, id)
    if shipment is None:
        raise HTTPException(status_code=404, detail="Shipment not found")
    return shipment


@router.patch("/{id}", dependencies=write_auth)
def patch_shipment(id: str, payload: ShipmentPatch, session: Database) -> ShipmentRecord:
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_revision"})
    revision: InstrumentedAttribute[int] | ColumnElement[int] = Shipment.revision
    if changes:
        changed = or_(*(getattr(Shipment, key).is_distinct_from(value) for key, value in changes.items()))
        revision = case((changed, Shipment.revision + 1), else_=Shipment.revision)

    statement = (
        update(Shipment)
        .where(Shipment.id == id, Shipment.revision == payload.expected_revision)
        .values(**changes, revision=revision)
        .returning(Shipment)
    )
    try:
        shipment = session.scalars(statement).one_or_none()
        if shipment is None:
            get_shipment(id, session)
            raise HTTPException(status_code=409, detail="Shipment revision has changed")
        result = ShipmentRecord.model_validate(shipment)
        session.commit()
    except IntegrityError:
        session.rollback()
        check_references(session, payload.carrier_id, payload.warehouse_id)
        raise
    return result

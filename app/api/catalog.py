from typing import Annotated, Any, Self

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.auth import require_reviewer
from app.api.dependencies import Database
from app.models import Carrier, Warehouse

router = APIRouter(tags=["Catalog"])
CatalogText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True, allow_inf_nan=False)


class Lane(CatalogModel):
    origin: CatalogText
    destination: CatalogText


class CarrierRecord(CatalogModel):
    id: CatalogText
    name: CatalogText
    modes: list[CatalogText] = Field(min_length=1)
    lanes: list[Lane] = Field(min_length=1)
    avg_transit_days: float = Field(ge=0)
    reliability_score: float = Field(ge=0, le=1)


class WarehouseRecord(CatalogModel):
    id: CatalogText
    location: CatalogText
    capacity: int = Field(strict=True, ge=0, le=2147483647)
    current_load: int = Field(default=0, strict=True, ge=0)

    @model_validator(mode="after")
    def validate_load(self) -> Self:
        if self.current_load > self.capacity:
            raise ValueError("current_load exceeds capacity")
        return self


write_dependencies = [Depends(require_reviewer)]
write_responses: dict[int | str, dict[str, Any]] = {
    401: {"description": "Missing or invalid dispatcher credentials"},
    409: {"description": "Catalog ID already exists"},
}


def insert_record(session: Session, record: Carrier | Warehouse) -> None:
    session.add(record)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(status_code=409, detail="Catalog ID already exists") from None


@router.post("/carriers", status_code=201, dependencies=write_dependencies, responses=write_responses)
def create_carrier(payload: CarrierRecord, session: Database) -> CarrierRecord:
    insert_record(session, Carrier(**payload.model_dump()))
    return payload


@router.get("/carriers", response_model=list[CarrierRecord])
def list_carriers(session: Database):
    return session.scalars(select(Carrier).order_by(Carrier.id)).all()


@router.post("/warehouses", status_code=201, dependencies=write_dependencies, responses=write_responses)
def create_warehouse(payload: WarehouseRecord, session: Database) -> WarehouseRecord:
    insert_record(session, Warehouse(**payload.model_dump()))
    return payload


@router.get("/warehouses", response_model=list[WarehouseRecord])
def list_warehouses(session: Database):
    return session.scalars(select(Warehouse).order_by(Warehouse.id)).all()

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, CheckConstraint, ForeignKey, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.models.types import DelayReasons, UTCDateTime


class Base(DeclarativeBase):
    pass


class Carrier(Base):
    __tablename__ = "carriers"
    __table_args__ = (
        CheckConstraint("avg_transit_days >= 0", name="ck_carrier_transit_days"),
        CheckConstraint(
            "reliability_score BETWEEN 0 AND 1", name="ck_carrier_reliability"
        ),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    modes: Mapped[list[str]] = mapped_column(JSON(none_as_null=True))
    lanes: Mapped[list[dict[str, str]]] = mapped_column(JSON(none_as_null=True))
    avg_transit_days: Mapped[float]
    reliability_score: Mapped[float]


class Warehouse(Base):
    __tablename__ = "warehouses"
    __table_args__ = (
        CheckConstraint(
            "current_load BETWEEN 0 AND capacity", name="ck_warehouse_load"
        ),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    location: Mapped[str]
    capacity: Mapped[int]
    current_load: Mapped[int] = mapped_column(server_default=text("0"))


class Shipment(Base):
    __tablename__ = "shipments"
    __table_args__ = (CheckConstraint("revision >= 1", name="ck_shipment_revision"),)

    id: Mapped[str] = mapped_column(primary_key=True)
    origin: Mapped[str]
    destination: Mapped[str]
    mode: Mapped[str]
    carrier_id: Mapped[str] = mapped_column(ForeignKey("carriers.id"))
    warehouse_id: Mapped[str | None] = mapped_column(ForeignKey("warehouses.id"))
    status: Mapped[str]
    eta: Mapped[datetime] = mapped_column(UTCDateTime())
    sla_deadline: Mapped[datetime] = mapped_column(UTCDateTime())
    last_tracking_update: Mapped[datetime] = mapped_column(UTCDateTime())
    revision: Mapped[int] = mapped_column(server_default=text("1"))


class ShipmentException(Base):
    __tablename__ = "shipment_exceptions"
    __table_args__ = (
        UniqueConstraint(
            "shipment_id", "shipment_revision", "reasons", name="uq_exception_event"
        ),
        CheckConstraint("shipment_revision >= 1", name="ck_exception_revision"),
        CheckConstraint(
            "reasons IN ('ETA_BREACH', 'STALE_TRACKING', 'ETA_BREACH,STALE_TRACKING')",
            name="ck_exception_reasons",
        ),
        CheckConstraint(
            "(status = 'PENDING_REVIEW' AND reviewed_by IS NULL AND reviewed_at IS NULL) OR "
            "(status IN ('APPROVED', 'REJECTED') AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="ck_exception_review",
        ),
    )

    id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.id"))
    shipment_revision: Mapped[int]
    reasons: Mapped[tuple[str, ...]] = mapped_column(DelayReasons())
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime())
    recommendation: Mapped[dict[str, Any]] = mapped_column(JSON(none_as_null=True))
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON(none_as_null=True))
    provider: Mapped[str]
    model: Mapped[str]
    source: Mapped[str]
    fallback_code: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default="PENDING_REVIEW")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    reviewed_by: Mapped[str | None]
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

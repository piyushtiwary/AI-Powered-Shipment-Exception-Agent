from datetime import datetime
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import Shipment, ShipmentException

Decision = Literal["APPROVED", "REJECTED"]


def record_decision(
    session: Session, exception_id: str, decision: Decision, reviewer: str, reviewed_at: datetime,
) -> ShipmentException | None:
    """Apply a first decision and return the stored state, including on replay or conflict."""
    # PostgreSQL holds the matching shipment against tracking edits through commit.
    # On SQLite the conditional UPDATE itself holds the write lock.
    current_revision = (
        select(Shipment.id)
        .where(
            Shipment.id == ShipmentException.shipment_id,
            Shipment.revision == ShipmentException.shipment_revision,
        )
        .with_for_update(read=True, of=Shipment)
        .exists()
    )
    statement = (
        update(ShipmentException)
        .where(
            ShipmentException.id == exception_id,
            ShipmentException.status == "PENDING_REVIEW",
            current_revision,
        )
        .values(status=decision, reviewed_by=reviewer, reviewed_at=reviewed_at)
        .returning(ShipmentException)
    )
    reviewed = session.scalars(statement).one_or_none()
    if reviewed is not None:
        return reviewed
    return session.get(ShipmentException, exception_id)

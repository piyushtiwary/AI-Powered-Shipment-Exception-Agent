from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, case, select
from sqlalchemy.orm import Session

from app.agent.recommendations import Recommendation
from app.api.auth import require_reviewer
from app.api.dependencies import Database
from app.models import Shipment, ShipmentException
from app.services.reviews import Decision, record_decision

router = APIRouter(prefix="/exceptions", tags=["Exceptions"])
ReviewStatus = Literal["PENDING_REVIEW", "APPROVED", "REJECTED", "SUPERSEDED"]
Reviewer = Annotated[str, Depends(require_reviewer)]


class ExceptionRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    shipment_id: str
    shipment_revision: int
    reasons: tuple[str, ...]
    observed_at: datetime
    recommendation: Recommendation
    evidence: dict[str, Any]
    provider: str
    model: str
    source: str
    fallback_code: str | None
    status: ReviewStatus
    created_at: datetime
    reviewed_by: str | None
    reviewed_at: datetime | None


# The stored status records human decisions. Resolve pending work against the
# current shipment revision in the same query for both the queue and its detail.
effective_status = case(
    (
        and_(
            ShipmentException.status == "PENDING_REVIEW",
            ShipmentException.shipment_revision != Shipment.revision,
        ),
        "SUPERSEDED",
    ),
    else_=ShipmentException.status,
)
exception_records = (
    select(
        *(column for column in ShipmentException.__table__.columns if column.key != "status"),
        effective_status.label("status"),
    )
    .select_from(ShipmentException)
    .join(Shipment)
    .subquery()
)


@router.get("", response_model=list[ExceptionRecord])
def list_exceptions(session: Database, status: ReviewStatus | None = None):
    query = select(exception_records)
    if status is not None:
        query = query.where(exception_records.c.status == status)
    return session.execute(
        query.order_by(exception_records.c.created_at, exception_records.c.id)
    ).mappings().all()


@router.get("/{id}", response_model=ExceptionRecord)
def get_exception(id: str, session: Database):
    record = session.execute(
        select(exception_records).where(exception_records.c.id == id)
    ).mappings().one_or_none()
    if record is None:
        raise HTTPException(status_code=404, detail="Exception not found")
    return record


def _review(
    id: str, decision: Decision, session: Session, reviewer: str, reviewed_at: datetime,
) -> ExceptionRecord:
    with session.begin():
        record = record_decision(session, id, decision, reviewer, reviewed_at)
        if record is None:
            raise HTTPException(status_code=404, detail="Exception not found")
        if record.status == "PENDING_REVIEW":
            raise HTTPException(status_code=409, detail="Shipment revision has changed")
        if record.status != decision:
            raise HTTPException(status_code=409, detail=f"Exception already {record.status}")
        return ExceptionRecord.model_validate(record)


@router.post("/{id}/approve")
def approve_exception(
    id: str, session: Database, reviewer: Reviewer, request: Request,
) -> ExceptionRecord:
    return _review(id, "APPROVED", session, reviewer, request.app.state.clock())


@router.post("/{id}/reject")
def reject_exception(
    id: str, session: Database, reviewer: Reviewer, request: Request,
) -> ExceptionRecord:
    return _review(id, "REJECTED", session, reviewer, request.app.state.clock())

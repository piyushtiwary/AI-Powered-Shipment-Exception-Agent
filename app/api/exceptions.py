from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.recommendations import Recommendation
from app.api.auth import require_reviewer
from app.api.dependencies import Database
from app.models import ShipmentException
from app.services.reviews import Decision, record_decision

router = APIRouter(prefix="/exceptions", tags=["Exceptions"])
ReviewStatus = Literal["PENDING_REVIEW", "APPROVED", "REJECTED"]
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


@router.get("", response_model=list[ExceptionRecord])
def list_exceptions(session: Database, status: ReviewStatus | None = None):
    query = select(ShipmentException)
    if status is not None:
        query = query.where(ShipmentException.status == status)
    return session.scalars(query.order_by(ShipmentException.created_at, ShipmentException.id)).all()


@router.get("/{id}", response_model=ExceptionRecord)
def get_exception(id: str, session: Database):
    record = session.get(ShipmentException, id)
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

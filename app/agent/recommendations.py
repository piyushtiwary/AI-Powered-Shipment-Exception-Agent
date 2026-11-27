from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

TargetId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ObservedCandidates(BaseModel):
    """Eligible IDs observed by the application for this shipment snapshot."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    carrier_ids: tuple[TargetId, ...] = ()
    warehouse_ids: tuple[TargetId, ...] = ()


class _Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]
    confidence: float = Field(
        ge=0, le=1, allow_inf_nan=False, description="Model-reported confidence"
    )


class Reroute(_Proposal):
    action: Literal["REROUTE"]
    alternate_carrier_id: TargetId


class ReassignWarehouse(_Proposal):
    action: Literal["REASSIGN_WAREHOUSE"]
    alternate_warehouse_id: TargetId


class NotifyCustomer(_Proposal):
    action: Literal["NOTIFY_CUSTOMER"]


class NoAction(_Proposal):
    action: Literal["NO_ACTION"]


Recommendation = Annotated[
    Reroute | ReassignWarehouse | NotifyCustomer | NoAction,
    Field(discriminator="action"),
]
_adapter = TypeAdapter(Recommendation)


class UnobservedTarget(ValueError):
    pass


def validate_recommendation(
    payload: str | dict, candidates: ObservedCandidates
) -> Recommendation:
    """Validate model JSON or a stored proposal against application-owned evidence."""
    if isinstance(payload, str):
        proposal = _adapter.validate_json(payload)
    else:
        proposal = _adapter.validate_python(payload)

    if (
        isinstance(proposal, Reroute)
        and proposal.alternate_carrier_id not in candidates.carrier_ids
    ):
        raise UnobservedTarget(
            "Alternate carrier was not among the observed eligible carriers"
        )
    if (
        isinstance(proposal, ReassignWarehouse)
        and proposal.alternate_warehouse_id not in candidates.warehouse_ids
    ):
        raise UnobservedTarget(
            "Alternate warehouse was not among the observed eligible warehouses"
        )
    return proposal

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from app.models import Shipment


def utc_now() -> datetime:
    return datetime.now(UTC)


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("Timestamp requires a UTC offset")
    return value.astimezone(UTC)


def classify_delay(shipment: Shipment, observed_at: datetime) -> tuple[str, ...]:
    """Return canonical delay reasons at the supplied instant."""
    if shipment.status.casefold() == "delivered":
        return ()

    now = _utc(observed_at)
    reasons = []
    if _utc(shipment.eta) > _utc(shipment.sla_deadline):
        reasons.append("ETA_BREACH")
    if now - _utc(shipment.last_tracking_update) > timedelta(hours=24):
        reasons.append("STALE_TRACKING")
    return tuple(reasons)


def classify_page(
    shipments: Iterable[Shipment], observed_at: datetime
) -> dict[str, tuple[str, ...]]:
    """Evaluate every shipment against the same observation time."""
    return {shipment.id: classify_delay(shipment, observed_at) for shipment in shipments}

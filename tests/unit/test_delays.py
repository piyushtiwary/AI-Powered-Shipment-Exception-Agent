from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.models import Shipment
from app.services.delays import classify_delay

NOW = datetime(2026, 1, 10, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    "eta_delta, age_delta, status, expected",
    [
        (0, 0, "IN_TRANSIT", ()),
        (-1, -1, "IN_TRANSIT", ()),
        (1, 0, "IN_TRANSIT", ("ETA_BREACH",)),
        (0, 1, "IN_TRANSIT", ("STALE_TRACKING",)),
        (1, 1, "IN_TRANSIT", ("ETA_BREACH", "STALE_TRACKING")),
        (1, 1, "DELIVERED", ()),
        (1, 1, "delivered", ()),
    ],
)
def test_delay_boundaries(eta_delta, age_delta, status, expected):
    offset = timezone(timedelta(hours=5, minutes=30))
    shipment = Shipment(
        status=status,
        sla_deadline=NOW,
        eta=(NOW + timedelta(seconds=eta_delta)).astimezone(offset),
        last_tracking_update=NOW - timedelta(days=1, seconds=age_delta),
    )
    assert classify_delay(shipment, NOW.astimezone(offset)) == expected


def test_naive_observation_time_is_rejected():
    shipment = Shipment(status="IN_TRANSIT")
    with pytest.raises(ValueError, match="UTC offset"):
        classify_delay(shipment, NOW.replace(tzinfo=None))

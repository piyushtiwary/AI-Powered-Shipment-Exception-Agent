import json

import pytest

from app.agent.recommendations import ObservedCandidates, validate_recommendation

CANDIDATES = ObservedCandidates(carrier_ids=("C1",), warehouse_ids=("W1",))
BASE = {"reason": "Tracking is stale.", "confidence": 0.5}


@pytest.mark.parametrize(
    "action_fields",
    [
        {"action": "REROUTE", "alternate_carrier_id": "C1", "confidence": 1},
        {"action": "REASSIGN_WAREHOUSE", "alternate_warehouse_id": "W1"},
        {"action": "NOTIFY_CUSTOMER"},
        {"action": "NO_ACTION", "confidence": 0},
    ],
)
def test_accepts_supported_action(action_fields):
    payload = BASE | action_fields
    assert (
        validate_recommendation(json.dumps(payload), CANDIDATES).model_dump() == payload
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"action": "BOOK"},
        {"action": "REROUTE"},
        {"action": "REASSIGN_WAREHOUSE"},
        {"action": "REROUTE", "alternate_carrier_id": "invented"},
        {"action": "REASSIGN_WAREHOUSE", "alternate_warehouse_id": "C1"},
        {"action": "NOTIFY_CUSTOMER", "alternate_carrier_id": None},
        {
            "action": "REROUTE",
            "alternate_carrier_id": "C1",
            "alternate_warehouse_id": "W1",
        },
        {"confidence": -0.01},
        {"confidence": 1.01},
        {"confidence": True},
        {"reason": "   "},
        {"reason": "x" * 501},
        {"source": "fallback"},
        {"fallback_code": "TIMEOUT"},
        {"carrier_ids": ["invented"]},
    ],
)
def test_rejects_invalid_proposal(fields):
    payload = BASE | {"action": "NO_ACTION"} | fields
    with pytest.raises(ValueError):
        validate_recommendation(json.dumps(payload), CANDIDATES)


def test_rejects_malformed_json():
    with pytest.raises(ValueError):
        validate_recommendation('{"action":', CANDIDATES)

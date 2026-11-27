"""Shared by production scans and the labeled evaluation suite."""

PROMPT_VERSION = "shipment-review-v1"
PROMPT_TEXT = (
    "Review the scoped shipment using the available tools. Omit shipment_id. "
    "Check eligible alternatives for a delayed shipment. Return only a JSON object "
    "with exactly these fields: action, reason (1-500 characters), confidence (a number "
    "from 0 to 1), and the applicable target field. No markdown or other keys. "
    "For REROUTE include alternate_carrier_id, "
    "for REASSIGN_WAREHOUSE include alternate_warehouse_id. Only use observed targets. "
    "NOTIFY_CUSTOMER and NO_ACTION require no target."
)

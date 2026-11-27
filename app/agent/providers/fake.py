"""Offline demo policy. Each reply depends only on the current conversation."""

import json

from app.agent.providers import AssistantReply, Message, ToolCall, ToolDefinition, ToolResult


class DemoProvider:
    source = "fake"
    model = "deterministic-demo"

    async def reply(
        self, messages: tuple[Message, ...], tools: list[ToolDefinition], *, timeout: float, max_retries: int
    ) -> AssistantReply:
        facts = {
            msg.name: json.loads(msg.content)
            for msg in messages
            if isinstance(msg, ToolResult)
        }
        if "estimate_delay" not in facts:
            return AssistantReply(
                tool_calls=(
                    ToolCall("status", "get_shipment_status", {}),
                    ToolCall("delay", "estimate_delay", {}),
                )
            )

        delay = facts["estimate_delay"]
        proposal = {
            "action": "NO_ACTION",
            "reason": "No active delay requires intervention.",
        }
        active = facts["get_shipment_status"]["status"].casefold() != "delivered"
        if active and delay["minutes_past_sla"] > 0:
            if "find_alternate_carrier" not in facts:
                return AssistantReply(
                    tool_calls=(
                        ToolCall("carriers", "find_alternate_carrier", {}),
                        ToolCall("warehouses", "find_available_warehouse", {}),
                    )
                )
            if carriers := facts["find_alternate_carrier"]:
                proposal = {
                    "action": "REROUTE",
                    "alternate_carrier_id": carriers[0]["id"],
                    "reason": "ETA exceeds SLA and this carrier meets the recovery budget.",
                }
            elif warehouses := facts["find_available_warehouse"]:
                proposal = {
                    "action": "REASSIGN_WAREHOUSE",
                    "alternate_warehouse_id": warehouses[0]["id"],
                    "reason": "No eligible carrier was found. This destination warehouse has space.",
                }
            else:
                proposal = {
                    "action": "NOTIFY_CUSTOMER",
                    "reason": "ETA exceeds SLA and no eligible alternate was found.",
                }
        elif active and delay["tracking_age_minutes"] > 24 * 60:
            proposal = {
                "action": "NOTIFY_CUSTOMER",
                "reason": "The last tracking update is over 24 hours old.",
            }
        return AssistantReply(content=json.dumps({**proposal, "confidence": 1.0}))

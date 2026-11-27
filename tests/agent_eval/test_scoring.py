from app.agent.providers import AssistantReply
from app.agent.providers.fake import DemoProvider

from .evaluation import evaluate_case, load_suite, summarize


def test_frozen_labels_match_scan_rules_and_available_targets():
    suite, _ = load_suite()
    assert 25 <= len(suite.cases) <= 30
    assert len({case.id for case in suite.cases}) == len(suite.cases)
    assert {action for case in suite.cases for action in case.expected} == {
        "NO_ACTION", "NOTIFY_CUSTOMER", "REROUTE", "REASSIGN_WAREHOUSE",
    }
    for case in suite.cases:
        row = evaluate_case(suite, case, DemoProvider())
        assert row["flagged"] == bool(case.expected), case.id
        if not case.expected:
            assert row["outcome"] == "healthy_skip" and row["usage_by_call"] == []
        for action, targets in case.expected.items():
            if action in {"REROUTE", "REASSIGN_WAREHOUSE"}:
                key = "carrier_ids" if action == "REROUTE" else "warehouse_ids"
                assert targets and set(targets) <= set(row["observed_candidates"][key]), case.id
            else:
                assert targets == []


def test_scorer_on_real_scans_with_scripted_replies():
    class Malformed(DemoProvider):
        async def reply(self, *args, **kwargs):
            return AssistantReply(content="invalid JSON")

    suite, _ = load_suite()
    cases = {case.id: case for case in suite.cases}
    rows = [
        evaluate_case(suite, cases["S01"], DemoProvider()),
        evaluate_case(suite, cases["S20"], DemoProvider()),
        evaluate_case(suite, cases["S05"], Malformed()),
        evaluate_case(suite, cases["S02"], Malformed()),
    ]
    assert [row["outcome"] for row in rows] == ["acceptable", "wrong_target", "fallback", "healthy_skip"]
    assert rows[1]["target"] == "C2"
    assert rows[2]["action"] == "NO_ACTION" and rows[2]["fallback"] == "malformed_output"
    assert rows[3]["usage_by_call"] == []
    stats = summarize(rows)
    assert (stats["acceptable"], stats["expected_flagged"], stats["healthy_skips"]) == (1, 3, 1)
    assert stats["fallbacks"] == {"malformed_output": 1}

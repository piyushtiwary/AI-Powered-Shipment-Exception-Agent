import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest

from app.agent.loop import provider_for
from app.agent.prompt import PROMPT_TEXT, PROMPT_VERSION
from app.config import load_settings

from .evaluation import evaluate_case, load_suite, summarize


@pytest.fixture(scope="session")
def live_provider(pytestconfig):
    # Resolve credentials before the ordinary tests' per-function dotenv isolation.
    if pytestconfig.getoption("markexpr").strip() != "eval":
        pytest.skip("Select the paid run explicitly with -m eval")
    settings = load_settings()
    if settings.llm_provider == "fake":
        pytest.fail("Select LLM_PROVIDER=deepseek or openai and set LLM_MODEL for a live evaluation")
    return provider_for(settings)


@pytest.mark.eval
def test_live_scan_quality(live_provider, pytestconfig):
    suite, dataset_hash = load_suite()
    limit = pytestconfig.getoption("--eval-limit")
    if limit is not None and limit < 1:
        raise pytest.UsageError("--eval-limit must be positive")
    selected = suite.cases[:limit]
    start = datetime.now(UTC)
    output = pytestconfig.getoption("--eval-output") or (
        Path("data/evaluations") / start.strftime("%Y%m%dT%H%M%S%fZ")
    )
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    with (output / "cases.jsonl").open("x", encoding="utf-8") as stream:
        for case in selected:
            row = evaluate_case(suite, case, live_provider)
            rows.append(row)
            stream.write(json.dumps(row) + "\n")
            stream.flush()
            print(f"{case.id} {row['outcome']} ({row['latency_ms']} ms)", flush=True)
    summary = {
        "started_at": start.isoformat(), "finished_at": datetime.now(UTC).isoformat(),
        "observation_clock": suite.observed_at.isoformat(), "provider": live_provider.source,
        "model": live_provider.model, "prompt_version": PROMPT_VERSION,
        "prompt_sha256": sha256(PROMPT_TEXT.encode()).hexdigest(), "dataset_sha256": dataset_hash,
        "dataset_cases": len(suite.cases), "complete": len(rows) == len(suite.cases),
        **summarize(rows),
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Redacted evaluation: {output}")
    if summary["expected_flagged"]:
        assert any(r["reported_models"] for r in rows), "No live completion received; see case outcomes"

# DeepSeek shipment evaluation · 27 November 2026

DeepSeek returned an acceptable action and target on **18 of 21 flagged shipments (85.7%)**. All **5 of 5 healthy controls** completed the scan with zero provider calls. The dataset contains 26 synthetic cases, each evaluated once. [Frozen scenarios and implementation](https://github.com/piyushtiwary/AI-Powered-Shipment-Exception-Agent/tree/4102f0c0daac260547baaa7f6164473127b80ae5/tests/agent_eval)

| Measure | Result |
| --- | ---: |
| Flagged cases with an acceptable recommendation | 18 / 21 |
| Flagged cases with a valid but unacceptable action | 1 / 21 |
| Flagged cases ending in fallback | 2 / 21 |
| Healthy controls skipped | 5 / 5 |
| Flagged scan latency, median / 95th percentile | 2.395 s / 3.107 s |
| Provider calls with reported usage | 59 / 59 |
| Input / output tokens | 52,146 / 4,250 |
| Estimated cost, total / per flagged shipment | US$0.009341 / US$0.000445 |

## How cases were scored

The rubric was committed before the run. Each flagged case specifies acceptable actions and the carrier or warehouse IDs allowed for each targeted action. For example, S20 contains two carriers that pass the tool's two-day filter. Only C1's one-day transit fits the shipment's remaining 30 hours. An observed but unsuitable target earns zero credit. A fallback also earns zero, including on cases labeled `NO_ACTION`. The five healthy controls have a separate denominator. [Scenario labels](../../../tests/agent_eval/scenarios.yaml) · [Scorer](../../../tests/agent_eval/evaluation.py)

Every case used the API's scan service with an empty SQLite database, one synthetic shipment and an observation clock fixed at 10 January 2026, 12:00 UTC. The model received the production prompt and could read shipment and catalog facts through the production tools. Labels and scenario descriptions were available only to the evaluator. Latency covers the scan from rule evaluation through persistence, excluding database setup. The 95th percentile uses nearest rank. This single run measures this fixture set and prompt. Repeat-run variation and accuracy on dispatcher traffic were outside the measurement.

## The three misses

| Case | Expected | Observed |
| --- | --- | --- |
| S07 | Reroute to C1 or C2 for an 18-hour ETA breach | A tool request referenced a shipment outside the scan context. The agent recorded an `outside_shipment_context` fallback before observing any candidates. |
| S21 | Notify the customer after 72 hours without a tracking update | The model checked status, delay and both catalogs, then returned a valid `NO_ACTION`. The ETA was still eight hours inside SLA, but the tracking gap independently warranted notification under the case label. |
| S24 | Reassign to W2, the only eligible warehouse | The agent observed W2 and recorded a `malformed_output` fallback. |

The per-case records contain the expected labels, stored action and target, delay reasons, observed candidates, completed tools, fallback code, elapsed time and usage by call. [Redacted case records](cases.jsonl)

## Run and cost

The live run used the DeepSeek Chat Completions endpoint, model identifier `deepseek-flash`, thinking disabled and prompt `shipment-review-v1`. It ran from 06:37:30 to 06:38:19 UTC on 27 November 2026. The summary includes the prompt and dataset SHA-256 hashes. [Machine-readable summary](summary.json)

DeepSeek reported 38,784 cache-hit input tokens, 13,362 cache-miss input tokens and 4,250 output tokens. The published weekday peak prices during the run were US$0.006, US$0.30 and US$1.20 per million tokens respectively. Multiplying each count by its rate gives an estimated US$0.009341304 for the run. [DeepSeek pricing, checked 27 November 2026](https://api-docs.deepseek.com/quick_start/pricing/)

# AI-Powered Shipment Exception Agent

This project will help a dispatcher investigate late freight and record a decision on a proposed action. The native FastAPI service provides health and database readiness checks. Its initial migration creates the carrier, warehouse, shipment and shipment exception tables. The [architecture and API contracts](docs/architecture.md) describe the planned service.

## Native setup

Run these commands from the repository root with Git and 64-bit Python 3.12 installed. The project records its Python minor version in `.python-version`. Use the same minor for CI and the SAP buildpack when those targets are added.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

If the Windows launcher lists a provider-qualified Python 3.12 under `py -0p`, use that interpreter's full path to run `-m venv .venv`.

**macOS or Linux**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
test -e .env || cp .env.example .env
```

The template selects the deterministic fake provider and local SQLite. Both AI keys can stay blank. For authenticated HTTP operations, generate a token with the venv's Python and copy it into the private `.env` as `REVIEWER_API_KEY`.

```sh
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

## Start and test the service

From the repository root, activate the virtual environment with `.\.venv\Scripts\Activate.ps1` on Windows or `source .venv/bin/activate` on macOS/Linux. Then run

```sh
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [GET /health](http://127.0.0.1:8000/health) to see `{"status":"ok"}` (HTTP 200). Startup and liveness work offline with the template defaults. Stop the server with Ctrl+C.

On a fresh database, [GET /ready](http://127.0.0.1:8000/ready) returns HTTP 503. In another terminal, activate the same environment and apply the schema from the repository root.

```sh
python -m alembic upgrade head
python -m alembic current
```

Refresh `/ready` to see `{"status":"ready"}` (HTTP 200). Alembic and the service use the same database settings. The local default creates `data/shipments.db` and its parent directory on first connection. Restarting the service preserves the data and revision. To use PostgreSQL, set `DATABASE_URL` to the database's `postgresql+psycopg` URL before running either command.

### Dispatcher catalog

After applying the migration, open [Swagger UI](http://127.0.0.1:8000/docs), choose **Authorize** and enter the value of `REVIEWER_API_KEY`. Set both that key and `REVIEWER_ID` before starting the service. The server maps the key to that dispatcher identity.

Use `POST /carriers` or `POST /warehouses` to create a record with a stable ID. Success returns 201. A duplicate ID returns 409 and missing or invalid credentials return 401. The corresponding GET routes list records publicly in ID order. Use only synthetic catalog data in the public demo.

### Shipment tracking and demo data

After migrating the database, run `python -m app.cli seed-demo`. It adds two carriers, two Delhi warehouses and three BLR–DEL shipments. `DEMO-LATE` is past SLA and assigned to the full warehouse. `DEMO-EXPRESS` serves the same lane by road and `DEMO-DEL-EAST` has spare capacity. `DEMO-STALE` starts with a 30-hour-old tracking update, and `DEMO-HEALTHY` starts on time with recent tracking. Rerunning the command fills missing IDs and preserves existing timestamps, edits and reviews.

Use `GET /shipments` to list shipments and `GET /shipments/{id}` to read the current revision. Authenticated `POST /shipments` creates a shipment at revision 1. Supply an existing carrier ID and an optional existing warehouse ID. Supply timestamps with a UTC offset.

For example, send the following JSON to `PATCH /shipments/DEMO-LATE` using the dispatcher key and the revision from the latest GET.

```json
{"expected_revision": 1, "eta": "2026-12-01T17:30:00+05:30"}
```

A change increments the revision once. An equivalent timestamp leaves the revision unchanged. A stale revision returns 409. Omitted fields retain their values. Set `warehouse_id` to `null` to clear the assignment.

### Scan for delays

In Swagger UI, authorize with the dispatcher key and run `POST /shipments/scan-delays`. The default page contains one shipment. To scan all three freshly seeded shipments in one request, set `limit=3`. Follow any `next_cursor` by passing its value as `cursor` on the next request. A fresh demo scan creates pending exceptions for `DEMO-LATE` and `DEMO-STALE`. Repeating it returns their existing IDs.

Open `GET /exceptions?status=PENDING_REVIEW` for the queue or `GET /exceptions/{id}` for a recommendation, its supporting facts and review history. The [scan decision record](docs/decisions/idempotent-scans.md) describes the deadline and concurrent request behavior.

After inspecting the evidence, use `POST /exceptions/{id}/approve` or `POST /exceptions/{id}/reject` with the dispatcher key. The response records the authenticated reviewer and UTC decision time. Repeating the same decision returns the original record. An opposite decision or a pending recommendation for an older shipment revision returns 409. Reviewed items remain available through the detail route and the `APPROVED` or `REJECTED` queue filters. Shipment tracking and catalog edits use their own routes.

### Live provider smoke run

With the virtual environment active, set `LLM_PROVIDER` to `deepseek` or `openai`, set `LLM_MODEL` to a tool-capable Chat Completions model, and supply the matching API key. Run `python -m app.cli smoke-provider` to investigate `DEMO-LATE` in a fresh in-memory SQLite database. The command sends synthetic shipment facts to the selected provider and prints the tool names, validated target and token usage by turn. Ordinary tests use fixture HTTP responses for both providers.

The DeepSeek adapter sends `thinking.type=disabled`. Both adapters pass tool results back with the model's original call IDs and apply the same local recommendation validator. [DeepSeek thinking mode](https://api-docs.deepseek.com/guides/thinking_mode/) and [OpenAI function calling](https://platform.openai.com/docs/guides/function-calling).

**Recorded live DeepSeek run.** `deepseek-flash` called `get_shipment_status`, `estimate_delay`, `find_alternate_carrier` and `find_available_warehouse`. The validator accepted `REROUTE` to the observed carrier `DEMO-EXPRESS`.

| Turn | Prompt tokens | Completion tokens | Total |
| --- | ---: | ---: | ---: |
| 1 | 713 | 48 | 761 |
| 2 | 944 | 69 | 1,013 |
| 3 | 1,085 | 96 | 1,181 |

## Live model evaluation

On 27 November 2026, `deepseek-flash` returned an acceptable action and target on **18 of 21 flagged shipments (85.7%)**. All **5 healthy controls** skipped the model. Two flagged scans ended in fallback, and one returned a valid action outside the case label. Median flagged scan latency was 2.395 seconds. [Measured results and per-case evidence](docs/evaluation/deepseek-2026-11-27/report.md)

The evaluation runs each labeled shipment through the same scan service used by the API. A flagged case earns credit when the model returns an acceptable action and, for a reroute or reassignment, an allowed target ID. A fallback earns zero credit. [Scenario labels](tests/agent_eval/scenarios.yaml)

Install the development dependencies, set `LLM_PROVIDER=deepseek`, `LLM_MODEL=deepseek-flash` and the matching key in your process environment or private `.env`. To evaluate OpenAI, select `openai` and a tool-capable model available to your account. The default pytest run stays offline.

```sh
pytest -m eval -s --eval-limit 3
```

The limit selects the first three YAML cases. Omit it for the complete set. Each run writes redacted per-case results and a summary to a new directory under `data/evaluations/`. Use `--eval-output PATH` to choose a new destination.

## Deterministic CI

With the Python 3.12 virtual environment active, run the same quality gate as GitHub Actions.

```sh
python -m pip install -r requirements-dev.txt -c requirements-ci.txt
ruff check .
mypy app
pytest -m "not eval" --cov=app --cov-report=term-missing --cov-report=xml --cov-fail-under=80
```

Coverage includes the entire `app` package. Each push and pull request also runs a native Windows/SQLite smoke test from migration through review and restart, and a PostgreSQL job that checks migration alignment, UTC round trips, simultaneous scans and conflicting decisions. The quality job publishes `coverage.xml` as a run artifact. [CI workflow](.github/workflows/ci.yml)

Run `pre-commit install` once to enable the Ruff and mypy hooks in the active environment. Use `pre-commit run --all-files` to check the current tree. When dependencies change, regenerate the CI constraints with the command at the top of `requirements-ci.txt`.

SQLite tests run locally without Docker or provider credentials. To repeat the PostgreSQL job, set `TEST_POSTGRES_URL` to a disposable `postgresql+psycopg` database where the test role can create schemas, then run `pytest --postgres -m "portability and not eval"`. Each test migrates its own schema and removes it afterward.

## Settings and credentials

Process variables override the repository-root `.env`. Set `APP_ENV=cloud` in the platform environment to skip that file entirely.

| Setting | Purpose |
| --- | --- |
| `APP_ENV` | Use `local` on a laptop, `test` in tests and `cloud` on SAP BTP. |
| `LLM_PROVIDER`, `LLM_MODEL` | Use `fake` locally and in ordinary CI. For a live run, select `deepseek` or `openai` and enter the exact tool-capable model available in that account. |
| `DEEPSEEK_API_KEY`, `OPENAI_API_KEY` | Set the selected provider's key for live runs. Obtain it from [DeepSeek Platform](https://platform.deepseek.com/) or [OpenAI API keys](https://platform.openai.com/api-keys). |
| `REVIEWER_API_KEY`, `REVIEWER_ID` | Private operator token and the identity recorded on review. Use temporary credentials for CI and a separate token for SAP. |
| `DATABASE_URL` | The template uses `sqlite:///./data/shipments.db`. An external PostgreSQL service supplies a private `postgresql+psycopg` URL with the service's required TLS settings. |
| `VCAP_SERVICES` | In cloud mode, the service and Alembic can use a single PostgreSQL binding when `DATABASE_URL` is absent. With multiple bindings, set `DATABASE_URL` to identify the intended database. |

SAP deployment requires a Cloud Foundry endpoint, org, space, deployment role, app quota and a PostgreSQL service plan or reachable managed database. Supply provider and operator secrets through protected platform settings. Keep private values out of prompts, fixtures, manifests and logs.

## Verify Step 0

Using the venv interpreter (`.\.venv\Scripts\python.exe` or `.venv/bin/python`) in place of `python`, run the following from the repo root.

```sh
python -c "import platform, struct; print(platform.python_version(), struct.calcsize('P') * 8)"
python -c "from app.config import load_settings; s = load_settings(); print(s.app_env, s.llm_provider)"
git check-ignore .env
git check-ignore --no-index .env.example
```

Expect Python 3.12.x and 64 bits, then `local fake` with the template defaults. The first Git check prints `.env`. The second exits with status 1 and no output, so Git can track the template.

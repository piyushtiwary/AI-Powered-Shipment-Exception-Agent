# AI-Powered Shipment Exception Agent

A cloud-ready logistics backend that combines deterministic shipment exception detection with LLM-based tool calling to generate evidence-backed corrective recommendations.

The system implements human-in-the-loop approval, business-rule validation, optimistic concurrency control, idempotent persistence, and auditable decision workflows. It supports native offline execution, live DeepSeek and OpenAI providers, SQLite and PostgreSQL databases, and containerized deployment with automated CI quality gates.

For example, when a shipment’s ETA exceeds its delivery deadline, the agent can look up carriers that serve the same lane and recommend a reroute. The dispatcher sees which carriers qualified and why the agent proposed one. Approving the proposal records the decision, reviewer and time. The carrier booking is a separate operational step. [Architecture and API contracts](docs/architecture.md)

## Run the demo locally

From the repository root, run the first two commands in one terminal. Leave the service running and run the third command in a second terminal at the same location. Use 64-bit Python 3.12. The first dependency installation requires internet access. The installed fake-provider walkthrough runs offline with SQLite.

| Task | Windows PowerShell | macOS or Linux |
| --- | --- | --- |
| Prepare | `py -3.12 scripts/bootstrap.py` | `python3.12 scripts/bootstrap.py` |
| Serve | `py -3.12 scripts/serve.py` | `python3.12 scripts/serve.py` |
| Walk through | `.\.venv\Scripts\python.exe -m app.cli demo` | `.venv/bin/python -m app.cli demo` |

If the Windows launcher only lists a provider-qualified 3.12 under `py -0p`, substitute that interpreter's full path for `py -3.12`. Bootstrap creates or reuses the venv, fills missing local settings, generates a private dispatcher key, migrates the database and seeds missing IDs. It preserves existing reviews and provider selections. The service listens at `127.0.0.1:8000`. [Readiness check](http://127.0.0.1:8000/ready)

With freshly seeded data and the default offline provider, the scan skips `DEMO-HEALTHY`, flags `DEMO-STALE` for a tracking gap and proposes rerouting `DEMO-LATE` to `DEMO-EXPRESS`. Inspect the eligible targets and type `y` to approve the reroute proposal, or press Enter to leave it pending. For a non-interactive run, append `--approve` to the walkthrough command. After approval, restart the service and reopen the exception to see the original decision, dispatcher and review time.

To run the walkthrough with DeepSeek, stop the service and set `LLM_PROVIDER=deepseek`, `LLM_MODEL=deepseek-flash`, and your `DEEPSEEK_API_KEY` in the private `.env`. Select a fresh database such as `DATABASE_URL=sqlite:///./data/live-demo.db`, then repeat the three commands. A fresh database gives the live model new cases to investigate. Scanning the same shipment revision with the same delay reasons reuses the stored proposal. Tracking age is measured from the timestamps written when each shipment was first seeded.

For the developer commands below, activate the venv with `.\.venv\Scripts\Activate.ps1` on Windows or `source .venv/bin/activate` on macOS/Linux.

### Dispatcher catalog

After applying the migration, open [Swagger UI](http://127.0.0.1:8000/docs), choose **Authorize** and enter the value of `REVIEWER_API_KEY`. Set both that key and `REVIEWER_ID` before starting the service. The server maps the key to that dispatcher identity.

Use `POST /carriers` or `POST /warehouses` to create a record with a stable ID. Success returns 201. A duplicate ID returns 409 and missing or invalid credentials return 401. The corresponding GET routes list records in ID order without authentication. The demo fixtures contain synthetic catalog data.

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

Open `GET /exceptions?status=PENDING_REVIEW` for the queue or `GET /exceptions/{id}` for a recommendation, its supporting facts and any recorded decision. Each scan page has a 25-second investigation budget. Concurrent scans of the same shipment revision and delay reasons can both call the provider, but the database stores one exception for that event. [Scan design and concurrency guarantees](docs/decisions/idempotent-scans.md)

When a tracking edit increments the shipment revision, its older pending proposals immediately leave the queue. Use `GET /exceptions?status=SUPERSEDED` to inspect their original evidence. The API derives this status from the shipment revision, including for existing records. A fresh scan can create a reviewable proposal if the updated shipment still qualifies.

After inspecting the evidence, use `POST /exceptions/{id}/approve` or `POST /exceptions/{id}/reject` with the dispatcher key. The service stores the authenticated reviewer and UTC decision time. Repeating the same decision returns the original record. An opposite decision or an attempt to review a pending recommendation for an older shipment revision returns 409. Reviewed items remain available through the detail route and the `APPROVED` or `REJECTED` queue filters.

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

On 27 November 2026, a single evaluation run covered 26 synthetic shipments. The recommendations from `deepseek-flash` matched the labeled criteria for **18 of 21 flagged shipments (85.7%)**. The scan skipped all **5 healthy controls** without calling the model. Two flagged scans ended in fallback, and one returned a valid action outside the case label. Median flagged scan latency was 2.395 seconds. [Measured results and per-case evidence](docs/evaluation/deepseek-2026-11-27/report.md)

The evaluation runs each labeled shipment through the same scan service used by the API. A flagged case earns credit when the model returns an acceptable action and, for a reroute or reassignment, an allowed target ID. A fallback earns zero credit. [Scenario labels](tests/agent_eval/scenarios.yaml)

Install the development dependencies, set `LLM_PROVIDER=deepseek`, `LLM_MODEL=deepseek-flash` and the matching key in your process environment or private `.env`. To evaluate OpenAI, select `openai` and a tool-capable model available to your account. The default pytest run stays offline.

```sh
pytest -m eval -s --eval-limit 3
```

The limit selects the first three YAML cases. Omit it for the complete set. Each run writes redacted per-case results and a summary to a new directory under `data/evaluations/`. Use `--eval-output PATH` to choose a new destination.

## Optional Docker smoke test

From the repository root with a Linux-container Docker engine running, build the image and run the smoke test. Use your Python 3.12 interpreter for the second command (`py -3.12` on Windows).

```sh
docker build -t shipment-agent:smoke .
python3.12 scripts/docker_smoke.py shipment-agent:smoke
```

The test inspects the packaged application files and runtime UID, then runs `python -m alembic upgrade head` and `python -m app.cli seed-demo` as explicit one-off commands from that image. Both commands and the service share a new Docker volume mounted at `/app/data`. The test publishes port 8000 on a temporary loopback port, checks health and readiness, and runs the authenticated fake-provider walkthrough. It verifies the stored approval and removes its container and volume afterward.

To keep a demo database between runs, use a named volume and run the same commands yourself. Set `REVIEWER_API_KEY` in your terminal environment before starting the service.

```sh
docker volume create shipment-demo
docker run --rm -v shipment-demo:/app/data shipment-agent:smoke python -m alembic upgrade head
docker run --rm -v shipment-demo:/app/data shipment-agent:smoke python -m app.cli seed-demo
docker run --rm --name shipment-demo -p 127.0.0.1:8000:8000 -v shipment-demo:/app/data -e REVIEWER_API_KEY -e REVIEWER_ID=demo-dispatcher -e LLM_PROVIDER=fake shipment-agent:smoke
```

In another terminal, run `docker exec -it shipment-demo python -m app.cli demo` to review the proposal. CI builds and smoke-tests the image after the quality, native Windows and PostgreSQL jobs succeed.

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
| `APP_ENV` | Use `local` on a laptop, `test` in tests and `cloud` for environment-only configuration. |
| `LLM_PROVIDER`, `LLM_MODEL` | Use `fake` locally and in ordinary CI. For a live run, select `deepseek` or `openai` and enter the exact tool-capable model available in that account. |
| `DEEPSEEK_API_KEY`, `OPENAI_API_KEY` | Set the selected provider's key for live runs. Obtain it from [DeepSeek Platform](https://platform.deepseek.com/) or [OpenAI API keys](https://platform.openai.com/api-keys). |
| `REVIEWER_API_KEY`, `REVIEWER_ID` | Private operator token and the identity recorded on review. Use temporary credentials for CI. |
| `DATABASE_URL` | The template uses `sqlite:///./data/shipments.db`. An external PostgreSQL service supplies a private `postgresql+psycopg` URL with the service's required TLS settings. |

## Verify persistence across a restart

Run the release check from the repository root with the development environment active.

```sh
python -m pytest -q -s tests/integration/test_local_release.py
```

The check uses a temporary SQLite database, a private loopback port and a generated dispatcher key. It runs the migration twice, compares the database contents, then seeds the catalog. Once the API is ready, it creates a late shipment, scans it, inspects the recommendation and approves it. The check starts a second server process on the same database and compares the complete approval record across the restart.

The transcript records the base commit and working tree status, migration revision, provider, decision and restart result. [Archived local release verification](docs/releases/local-2026-11-27.md)

## Check the local environment

Using the venv interpreter (`.\.venv\Scripts\python.exe` or `.venv/bin/python`) in place of `python`, run the following from the repo root.

```sh
python -c "import platform, struct; print(platform.python_version(), struct.calcsize('P') * 8)"
python -c "from app.config import load_settings; s = load_settings(); print(s.app_env, s.llm_provider)"
git check-ignore .env
git check-ignore --no-index .env.example
```

Expect Python 3.12.x and 64 bits, then `local fake` with the template defaults. The first Git check prints `.env`. The second exits with status 1 and no output, so Git can track the template.

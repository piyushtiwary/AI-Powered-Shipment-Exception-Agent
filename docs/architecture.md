# Architecture and scope

Build one Python service for a dispatcher investigating late freight. Its unit of work is a **reviewable recommendation**. An approval records the operator's decision. Carrier bookings, warehouse inventory movements and customer messages belong to downstream systems and are outside this release. SAP BTP hosts the service. Shipment and carrier data for the portfolio come from reproducible synthetic fixtures.

```mermaid
flowchart TD
    U[Dispatcher using Swagger UI or native demo CLI] --> R[FastAPI routes and operator authentication]
    R --> S[Shipment, scan and review services]
    S --> D[Pure Python delay rules]
    S -->|flagged shipment snapshot| A[Bounded recommendation agent]
    A <--> L[Provider adapter: DeepSeek, OpenAI or fake]
    A --> T[Read-only logistics tools]
    T --> Q[SQLAlchemy repositories]
    S --> Q
    A --> V[Pydantic and domain validation]
    V -->|recommendation or fallback| S
    Q --> DB[(SQLite on laptop or PostgreSQL on BTP)]
```

**A request from start to finish.** A scan fixes one UTC observation time, reads a bounded page of shipments and evaluates both delay rules. Healthy shipments finish here. For a new exception, the service gathers the shipment revision and reasons. The agent requests facts through tools. The service checks the proposed action against those facts, stores the proposal and returns its ID. A dispatcher can reopen the queue later and record a decision. Short database transactions keep provider latency outside database locks.

| Component | Responsibility and contract |
|---|---|
| `app/main.py`, `config.py`, `api/` | Wire dependencies, load settings, authenticate writes and expose Pydantic v2 HTTP contracts. FastAPI's OpenAPI page is the dispatcher UI. |
| `models/`, `repositories/`, `alembic/` | Define SQLAlchemy 2.x tables, projections, uniqueness and migrations. Use a session per unit of work. |
| `services/` | Own UTC rules, scanning, duplicate handling, audit fields and review transitions. Inject the observation clock and LLM client. |
| `agent/` | Keep prompt, tool schemas, read-only handlers, recommendation schema and bounded loop together. Provider-specific translation lives in `agent/providers/`. |
| `app/cli.py`, `scripts/` | Seed synthetic records, bootstrap the native environment and run a demo through the public HTTP API. Use the same settings and migrations as the server. |
| `tests/unit/`, `tests/integration/`, `tests/agent_eval/` | Test rules and failure handling, HTTP-to-database behavior, and model quality on labeled cases. |
| `docs/`, `.github/workflows/`, root deployment files | Record architecture decisions, measured evaluation reports and AI-assisted defects. Define CI, the optional Docker image and SAP deployment. |

### Data and API contracts

| Record | Fields and invariants to build |
|---|---|
| Carrier | Stable ID, name, modes, supported origin/destination lanes, average transit days and reliability in [0,1]. Retain enough lane detail to test eligibility and tie-breaking. |
| Warehouse | ID, location, capacity and current load. Enforce `0 <= current_load <= capacity`. The demo assumes one capacity unit per shipment. |
| Shipment | ID, origin, destination, mode, carrier, optional assigned warehouse, status, ETA, SLA deadline, last tracking update and integer revision. Require time zones on input. Store UTC and restore UTC awareness when reading SQLite. |
| ShipmentException | ID, shipment ID/revision, canonical set of delay reasons, observation time, recommendation JSON, provider/model, fallback code if applicable, review status, creation time, reviewer and review time. Unique on shipment ID, revision and canonical reason set. Carry a small snapshot of the facts supporting the recommendation for later review. |

| API surface | Observable contract |
|---|---|
| `GET /health`, `GET /ready` | Liveness works without a provider call. Readiness checks database connectivity and expected migration revision, returning 503 until ready. |
| `GET/POST /carriers`, `GET/POST /warehouses` | Create and inspect the reference data used by tools. |
| `GET/POST /shipments`, `GET/PATCH /shipments/{id}` | List, create, inspect or update operational fields. Increment revision on an actual change. Conflicting stale updates return 409. |
| `POST /shipments/scan-delays` | Scan a bounded page ordered by stable ID. Return observation time, scanned/flagged counts, created/existing exception IDs, skipped stale revisions and a continuation cursor. |
| `GET /exceptions?status=PENDING_REVIEW`, `GET /exceptions/{id}` | Show evidence, action, reason, source and review history fields. |
| `POST /exceptions/{id}/approve`, `POST /exceptions/{id}/reject` | Record the authenticated reviewer's decision and timestamp. Repeat of that decision returns the stored result. Opposite or stale pending decision returns 409. |

### BLR–DEL recovery scenario

The dispatcher allows up to two days of average carrier transit for a recovery move. The carrier tool defaults to that budget and clamps a requested whole-day limit to 0–2 inclusive. It returns up to five eligible carriers by descending reliability, breaking ties by ID. Each shipment needs one warehouse capacity unit. The warehouse tool returns up to five eligible sites in ID order. Delay minutes measure projected lateness (ETA minus SLA deadline), and tracking age uses the fixed scan time. Both values have a floor of zero.

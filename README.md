# Shipment Exception Agent on Event Streams (ch10)

Shipment events come in, every raw event is archived for replay, and a classifier agent labels delay, damage
and loss exceptions and proposes a resolution. A coordinator must approve each proposal before anything is
executed. Failed events are retried, then moved to a dead-letter queue (DLQ) that can be replayed.
All data is synthetic.

This is a teaching exercise for chapter 10. The code runs locally with no AWS credentials. It is not production code.

## Architecture and flow diagrams

Short forms. Full diagrams with notes are in [docs/architecture.md](docs/architecture.md), [docs/request-flow.md](docs/request-flow.md), [docs/agentic-flow.md](docs/agentic-flow.md) and [docs/mcp-agent-invocations.md](docs/mcp-agent-invocations.md).

Components:

```mermaid
flowchart LR
    Source["Event source (POST /v1/events)"] --> API["app/main.py FastAPI"]
    API --> Pipeline["app/agent.py ExceptionPipeline"]
    Pipeline --> Agent["app/agent.py ExceptionAgent"]
    Pipeline --> Store["app/store.py Store"]
    Agent --> Tools["app/tools.py"]
    Tools --> Store
```

Request flow:

```mermaid
sequenceDiagram
    participant Client as Event source
    participant API as app/main.py
    participant Agent as ExceptionAgent
    participant Store as Store
    Client->>API: POST /v1/events
    API->>Agent: archive, queue, handle_event
    Agent->>Store: history, classification, proposal
    API-->>Client: 202 QueueOut
```

Agentic flow:

```mermaid
stateDiagram-v2
    [*] --> Pending
    Pending --> Classified: attempt classifies event
    Pending --> DLQ: failures reach max_attempts
    Classified --> Proposed: exception at or above minimum
    Classified --> Done: no exception or left for coordinator
    Proposed --> Approved: coordinator approves
    Approved --> Executed: execute
    DLQ --> Pending: replay
```

MCP and agent tool invocations:

```mermaid
sequenceDiagram
    participant Agent as ExceptionAgent
    participant MCP as app/mcp_server.py (FastMCP)
    participant Tools as app/tools.py
    Agent->>Tools: get_shipment_history, propose_resolution
    MCP->>Tools: shipment.history, proposal.list
    MCP->>Tools: dlq.replay through ExceptionPipeline
```

## Architecture

```
event (POST /v1/events)                       EventBridge rule + SQS consumer in AWS (not exercised)
   │
   ▼
ExceptionPipeline (app/agent.py)
   1. archive_event   ──► "event" records (S3 stand-in, masked, idempotent by event id)
   2. enqueue         ──► "queue" records (SQS stand-in: pending | done | dlq)
   3. process with retries (max_attempts); failures recorded, then status dlq
   │
   ▼
ExceptionAgent (plain loop, app/agent.py)
   get_shipment_history ──► "shipment" + "carrier" records (DynamoDB stand-in)
   classify (delay | damage | lost | none)  ──► "classification" record (feeds the daily report)
   propose_resolution   ──► "proposal" record, status = proposed
   │
   ▼
Coordinator: approve | reject (X-Coordinator-Id)  ──► execute only if approved (409 otherwise)
```

| File | Role |
|------|------|
| `app/agent.py` | `ExceptionAgent` (classify and propose only, no execute method) and `ExceptionPipeline` (archive, queue, retries, DLQ, replay) |
| `app/tools.py` | Side effects: archive, queue state, shipment history, proposals, approval, execution, daily report, masking |
| `app/llm.py` | Classifier: deterministic `OfflineModel` and Bedrock Converse adapter (not exercised) |
| `app/mcp_server.py` | FastMCP server: read tools and DLQ replay; no approve or execute |
| `app/main.py` | REST API with Swagger at `/docs` and OpenAPI at `/openapi.json` |
| `app/store.py`, `app/seed.py`, `app/config.py` | Store protocol, synthetic carriers/shipments/coordinators, settings (`SHIPMENT_` prefix) |

Key rules:

- Proposals are never executed without approval. `execute_proposal` raises unless the status is `approved` and a known coordinator decided it. The agent has no execute or approve method.
- Only known coordinators can decide, and a proposal can be decided once.
- Replay only re-runs the agent. It proposes, never approves or executes.
- A retried event does not create a second proposal. Archiving the same event id twice keeps the first copy.
- Contact details and card numbers are masked before archive, proposal text and reply.
- Reliability: a failed attempt is recorded in `last_error` and retried; an event is never dropped. An event that still fails goes to the DLQ.
- No LangGraph: the approval gate is a status change on a record, which a plain loop handles. Adding a graph would not change behaviour.

## Endpoints

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| GET | `/health/live`, `/health/ready` | none | Probes |
| POST | `/v1/events` | none (service path) | Ingest an event: archive, queue, process. Returns 202 |
| GET | `/v1/events/{event_id}` | none | Archived raw event (masked) |
| GET | `/v1/queue/dlq` | none | Dead-lettered events |
| POST | `/v1/queue/dlq/{event_id}/replay` | none | Replay a dead-lettered event (409 if it is not dead-lettered) |
| GET | `/v1/shipments/{shipment_id}/history` | none | Shipment history used by the agent |
| GET | `/v1/proposals`, `/v1/proposals/{id}` | none | Proposals and their status |
| POST | `/v1/proposals/{id}/approve` | `X-Coordinator-Id` | Human approval gate |
| POST | `/v1/proposals/{id}/reject` | `X-Coordinator-Id` | Reject a proposal |
| POST | `/v1/proposals/{id}/execute` | `X-Coordinator-Id` | Apply an approved resolution (409 `not_approved` otherwise) |
| GET | `/v1/reports/exceptions?day=YYYY-MM-DD` | none | Exception counts by day, carrier and type |

Errors use `{"code", "message"}`. Ingest and the read routes have no auth in this demo; in AWS the ingest path
would be IAM-controlled (EventBridge target) and the coordinator routes would sit behind the workflow's identity.

## MCP tools

Run over stdio with `python -m app.mcp_server`.

| Tool | Arguments | Returns |
|------|-----------|---------|
| `shipment.history` | `shipment_id` | Carrier, lane, status, recent events |
| `proposal.list` | none | Proposals and their approval status |
| `dlq.replay` | `event_id` | Queue item after replay (replay only proposes) |

## Run with Docker Compose

```
docker compose up --build
curl -X POST -H "Content-Type: application/json" \
     -d '{"event_id":"EVT-DEMO-1","shipment_id":"SHP-70001","text":"Held at DEMO-HUB-2 sorting, delayed one day","occurred_at":"2026-12-28T10:00:00Z"}' \
     http://localhost:19010/v1/events
docker compose down
```

Ports: API `19010`, PostgreSQL `25010`.

### Verified results (Docker Compose, this machine)

- `GET /health/live` returned `{"status":"ok"}`.
- `POST /v1/events` (delay event for SHP-70001) returned HTTP 202, status `done`, one attempt. It produced one proposal with status `proposed`.
- `POST /v1/proposals/{id}/execute` before approval returned HTTP 409 `not_approved`.
- `POST /v1/proposals/{id}/approve` as `COORD-01` returned HTTP 200 with status `approved`.
- `GET /v1/reports/exceptions?day=2026-12-28` returned one row: Demo Freight A, delay, count 1.

## Tests

```
python -m pytest -q tests/unit --cov=app --cov-report=term
```

Measured: **39 passed**, line coverage **91%** of `app/`. The uncovered lines are the Bedrock adapter and the
PostgresStore (exercised by the Compose check above).

Tests named after the acceptance criteria:

- `test_no_event_is_lost_with_injected_failures`: 200 events, transient and permanent failures injected; all 200 archived, every event `done` or in the DLQ.
- `test_a_dlq_message_can_be_replayed_successfully`
- `test_classification_matches_labelled_exceptions_for_at_least_85_percent_of_200_events`: see the caveat below.
- `test_proposals_are_never_executed_without_approval`

Safety-rule tests include `test_execute_refuses_proposals_that_are_not_approved`,
`test_only_a_known_coordinator_can_decide`, `test_agent_has_no_way_to_execute_a_proposal`,
`test_retried_event_does_not_create_a_second_proposal`, and the masking tests.

**Caveat on the 85% test.** The 200 labelled events are generated from 16 phrasings written for this project.
The rule-based classifier was written from the same vocabulary, so this test checks the pipeline and the
rules together. It is not a measured accuracy on real carrier events.

## Not exercised

- **Amazon EventBridge**: ingest is a direct HTTP call, not an event bus rule.
- **Amazon SQS** with a real dead-letter queue: the queue and DLQ are records in the Store. The replay path is the same logic, but no SQS redrive is used.
- **Amazon S3** raw archive and replay from S3: archive is a Store record.
- **AWS Glue** batch analytics: the daily report is computed in-app by `exception_report`.
- **Amazon DynamoDB** shipment state: the Store is PostgreSQL (or memory).
- **Amazon Bedrock** classifier (`BedrockModel`, `SHIPMENT_MODEL_PROVIDER=bedrock`): not called by any test.
- **1-hour zero-loss test** with real failures: the test in the suite injects failures for 200 events in-process. No 1-hour soak was run.
- **Classifier accuracy on real events**: see the caveat above.
- **Carrier API write-back**: out of scope for this project; `execute` only changes the shipment record.
- Bounded timeouts with real retries and backoff: retries are immediate, in-process.
- Production readiness is not claimed from local tests.

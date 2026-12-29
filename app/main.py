"""HTTP API for the shipment exception pipeline and agent. Swagger UI at /docs, OpenAPI at /openapi.json.

In AWS the ingest route is fed by an EventBridge rule and an SQS consumer; here the same code is called directly.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import mcp_server
from app.agent import ExceptionAgent, ExceptionPipeline
from app.config import Settings, get_settings
from app.llm import build_model
from app.seed import seed
from app.store import Store, build_store
from app.tools import (
    decide_proposal, execute_proposal, exception_report, get_proposal, get_queue_item, get_shipment_history,
    list_dlq,
)

app = FastAPI(
    title="Shipment Exception Agent on Event Streams (ch10)",
    version="0.1.0",
    description="Archives and queues shipment events, classifies delay, damage and loss exceptions with an agent, "
                "proposes resolutions for coordinator approval, dead-letters failures and replays them. "
                "PRD: PRD-CH10-SHIPMENT-EXCEPTION-AGENT.",
)


class EventIn(BaseModel):
    event_id: str = Field(min_length=3, max_length=64, examples=["EVT-0001"])
    shipment_id: str = Field(min_length=3, max_length=32, examples=["SHP-70001"])
    text: str = Field(min_length=1, max_length=500, examples=["Held at DEMO-HUB-2 sorting, delayed one day"])
    occurred_at: str = Field(min_length=10, max_length=32, examples=["2026-12-28T10:00:00Z"])


class QueueOut(BaseModel):
    event_id: str
    status: str = Field(description="pending, done or dlq")
    attempts: int
    last_error: str | None


class EventOut(BaseModel):
    event_id: str
    shipment_id: str
    text: str
    occurred_at: str


class HistoryOut(BaseModel):
    shipment_id: str
    carrier: str
    lane: str
    status: str
    events: list[str]


class ProposalOut(BaseModel):
    id: str
    event_id: str
    shipment_id: str
    exception_type: str
    resolution: str
    reason: str
    data_used: list[str]
    status: str = Field(description="proposed, approved, rejected or executed")
    decided_by: str | None


class ReportRowOut(BaseModel):
    day: str
    carrier: str
    type: str
    count: int


class ErrorOut(BaseModel):
    code: str
    message: str


_state: dict[str, Any] = {}


def get_store() -> Store:
    return _state["store"]


def get_pipeline() -> ExceptionPipeline:
    return _state["pipeline"]


def get_coordinator_id(request: Request) -> str:
    """The approver comes from the X-Coordinator-Id header (set by the workflow's identity), never from the body."""
    coordinator_id = request.headers.get("X-Coordinator-Id")
    if not coordinator_id:
        raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "X-Coordinator-Id header is required"})
    if get_store().get("coordinator", coordinator_id) is None:
        raise HTTPException(status_code=401, detail={"code": "unauthenticated", "message": "unknown coordinator"})
    return coordinator_id


@app.on_event("startup")
def startup() -> None:
    settings: Settings = get_settings()
    store = build_store(settings.database_url)
    seed(store)
    agent = ExceptionAgent(store, build_model(settings), settings)
    _state["store"] = store
    _state["pipeline"] = ExceptionPipeline(store, agent, settings.max_attempts)
    mcp_server.bind(store, _state["pipeline"])


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content=detail)


@app.get("/health/live", tags=["health"], summary="Liveness probe")
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"], summary="Readiness probe")
def ready() -> dict[str, Any]:
    settings = get_settings()
    return {"status": "ok", "model": settings.model_provider, "store": "postgres" if settings.database_url else "memory"}


@app.post("/v1/events", response_model=QueueOut, status_code=202, tags=["events"],
          summary="Ingest a shipment event: archive it, queue it, and process it with retries",
          responses={422: {"model": ErrorOut}})
def ingest(body: EventIn) -> QueueOut:
    item = get_pipeline().ingest(body.model_dump())
    return QueueOut(event_id=item["id"], status=item["status"], attempts=item["attempts"], last_error=item["last_error"])


@app.get("/v1/events/{event_id}", response_model=EventOut, tags=["events"],
         summary="The archived raw event (masked)", responses={404: {"model": ErrorOut}})
def event(event_id: str, store: Store = Depends(get_store)) -> EventOut:
    rec = store.get("event", event_id)
    if rec is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "event not archived"})
    return EventOut(event_id=rec["id"], shipment_id=rec["shipment_id"], text=rec["text"], occurred_at=rec["occurred_at"])


@app.get("/v1/queue/dlq", response_model=list[QueueOut], tags=["queue"],
         summary="Events in the dead-letter queue")
def dead_letters(store: Store = Depends(get_store)) -> list[QueueOut]:
    return [QueueOut(event_id=q["id"], status=q["status"], attempts=q["attempts"], last_error=q["last_error"])
            for q in list_dlq(store)]


@app.post("/v1/queue/dlq/{event_id}/replay", response_model=QueueOut, tags=["queue"],
          summary="Replay a dead-lettered event through the agent",
          responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}})
def replay(event_id: str) -> QueueOut:
    try:
        item = get_pipeline().replay(event_id)
    except KeyError:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "event not found"})
    except ValueError:
        raise HTTPException(status_code=409, detail={"code": "not_dead_lettered", "message": "only dead-lettered events can be replayed"})
    return QueueOut(event_id=item["id"], status=item["status"], attempts=item["attempts"], last_error=item["last_error"])


@app.get("/v1/shipments/{shipment_id}/history", response_model=HistoryOut, tags=["shipments"],
         summary="Shipment history used by the agent", responses={404: {"model": ErrorOut}})
def shipment(shipment_id: str, store: Store = Depends(get_store)) -> HistoryOut:
    found = get_shipment_history(store, shipment_id)
    if found is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "shipment not found"})
    return HistoryOut(**found)


@app.get("/v1/proposals", response_model=list[ProposalOut], tags=["proposals"], summary="List resolution proposals")
def proposals(store: Store = Depends(get_store)) -> list[ProposalOut]:
    return [ProposalOut(**p) for p in store.list("proposal")]


@app.get("/v1/proposals/{proposal_id}", response_model=ProposalOut, tags=["proposals"],
         summary="One resolution proposal", responses={404: {"model": ErrorOut}})
def proposal(proposal_id: str, store: Store = Depends(get_store)) -> ProposalOut:
    found = get_proposal(store, proposal_id)
    if found is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "proposal not found"})
    return ProposalOut(**found)


def _decide(proposal_id: str, coordinator_id: str, approve: bool) -> ProposalOut:
    try:
        return ProposalOut(**decide_proposal(get_store(), proposal_id, coordinator_id, approve))
    except KeyError:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "proposal not found"})
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"code": "already_decided", "message": str(exc)})


@app.post("/v1/proposals/{proposal_id}/approve", response_model=ProposalOut, tags=["proposals"],
          summary="Coordinator approves a proposal (human approval gate)",
          responses={401: {"model": ErrorOut}, 404: {"model": ErrorOut}, 409: {"model": ErrorOut}})
def approve(proposal_id: str, coordinator_id: str = Depends(get_coordinator_id)) -> ProposalOut:
    return _decide(proposal_id, coordinator_id, True)


@app.post("/v1/proposals/{proposal_id}/reject", response_model=ProposalOut, tags=["proposals"],
          summary="Coordinator rejects a proposal",
          responses={401: {"model": ErrorOut}, 404: {"model": ErrorOut}, 409: {"model": ErrorOut}})
def reject(proposal_id: str, coordinator_id: str = Depends(get_coordinator_id)) -> ProposalOut:
    return _decide(proposal_id, coordinator_id, False)


@app.post("/v1/proposals/{proposal_id}/execute", response_model=ProposalOut, tags=["proposals"],
          summary="Apply an approved resolution to shipment state (refused unless approved)",
          responses={401: {"model": ErrorOut}, 404: {"model": ErrorOut}, 409: {"model": ErrorOut}})
def execute(proposal_id: str, coordinator_id: str = Depends(get_coordinator_id)) -> ProposalOut:
    try:
        return ProposalOut(**execute_proposal(get_store(), proposal_id))
    except KeyError:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "proposal not found"})
    except PermissionError:
        raise HTTPException(status_code=409, detail={"code": "not_approved", "message": "proposal has not been approved"})


@app.get("/v1/reports/exceptions", response_model=list[ReportRowOut], tags=["reports"],
         summary="Exception counts by day, carrier and type")
def report(day: str | None = None, store: Store = Depends(get_store)) -> list[ReportRowOut]:
    return [ReportRowOut(**row) for row in exception_report(store, day)]

"""Shipment exception agent and the event pipeline around it.

The agent is a classifier loop run once per exception event:
  get_shipment_history -> classify (delay / damage / lost / none) -> propose_resolution.
It only proposes. Nothing is executed without a coordinator's approval, and the agent has no
execute method. The pipeline (archive -> queue -> agent) retries each event, then moves it to a
dead-letter queue, where `replay` can process it again. No LangGraph: the approval gate is a plain
state change in the proposal record, not a graph.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from app.config import Settings
from app.llm import ChatModel
from app.store import Store
from app.tools import (
    archive_event, enqueue, get_queue_item, get_shipment_history, propose_resolution,
    record_classification, set_queue_state,
)

RESOLUTIONS = {
    "delay": "Rebook on the next departure and notify the consignee of the new ETA.",
    "damage": "Open a damage claim with the carrier and arrange a replacement shipment.",
    "lost": "Start a carrier trace search and open a loss claim if the parcel is not located in 48 hours.",
}


@dataclass
class Result:
    event_id: str
    status: str                      # proposed | no_exception | left_for_coordinator | unknown_shipment
    exception_type: str
    confidence: float
    proposal_id: str | None = None
    trace: list[str] = field(default_factory=list)


class ExceptionAgent:
    def __init__(self, store: Store, model: ChatModel, settings: Settings) -> None:
        self._store = store
        self._model = model
        self._settings = settings

    def handle_event(self, event: dict[str, Any]) -> Result:
        trace: list[str] = []
        history = get_shipment_history(self._store, event["shipment_id"])
        if history is None:
            trace.append("shipment:unknown")
            return Result(event["event_id"], "unknown_shipment", "none", 0.0, trace=trace)
        trace.append(f"history:{len(history['events'])}")

        kind, confidence = self._model.classify(event["text"], history["events"])
        trace.append(f"classified:{kind}:{confidence:.2f}")
        record_classification(self._store, event, kind, confidence)

        if kind == "none":
            return Result(event["event_id"], "no_exception", kind, confidence, trace=trace)
        if confidence < self._settings.min_confidence:
            trace.append("low_confidence:coordinator")
            return Result(event["event_id"], "left_for_coordinator", kind, confidence, trace=trace)

        existing = next((p for p in self._store.list("proposal") if p["event_id"] == event["event_id"]), None)
        if existing is not None:  # a retried event must not create a second proposal
            return Result(event["event_id"], "proposed", kind, confidence, existing["id"], trace)
        proposal = propose_resolution(
            self._store, event["event_id"], event["shipment_id"], kind, RESOLUTIONS[kind],
            reason=f"{kind} found in the event text; {len(history['events'])} earlier events on this shipment were used.",
            data_used=[f"shipment {event['shipment_id']} history", f"carrier {history['carrier']}", "event text"],
        )
        trace.append("proposed")
        return Result(event["event_id"], "proposed", kind, confidence, proposal["id"], trace)


class ExceptionPipeline:
    """Archive every event, queue it, process it with retries, and dead-letter what still fails."""

    def __init__(self, store: Store, agent: ExceptionAgent, max_attempts: int,
                 failure_hook: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._store = store
        self._agent = agent
        self._max_attempts = max_attempts
        self._failure_hook = failure_hook  # tests inject failures here; None in production

    def ingest(self, event: dict[str, Any]) -> dict[str, Any]:
        archive_event(self._store, event)
        enqueue(self._store, event["event_id"])
        return self._process(event["event_id"])

    def replay(self, event_id: str) -> dict[str, Any]:
        item = get_queue_item(self._store, event_id)
        if item is None:
            raise KeyError("event not found")
        if item["status"] != "dlq":
            raise ValueError("only dead-lettered events can be replayed")
        set_queue_state(self._store, event_id, "pending", 0, None)
        return self._process(event_id)

    def _process(self, event_id: str) -> dict[str, Any]:
        raw = self._store.get("event", event_id)
        event = {"event_id": raw["id"], "shipment_id": raw["shipment_id"], "text": raw["text"],
                 "occurred_at": raw["occurred_at"]}
        attempts = (get_queue_item(self._store, event_id) or {}).get("attempts", 0)
        last_error: str | None = None
        while attempts < self._max_attempts:
            attempts += 1
            try:
                if self._failure_hook is not None:
                    self._failure_hook(event)
                self._agent.handle_event(event)
                return set_queue_state(self._store, event_id, "done", attempts, None)
            except Exception as exc:  # a failure is recorded and retried, never dropped
                last_error = f"{type(exc).__name__}: {exc}"[:200]
                set_queue_state(self._store, event_id, "pending", attempts, last_error)
        return set_queue_state(self._store, event_id, "dlq", attempts, last_error)

"""Tools for the shipment exception pipeline. Plain Python; the agent, REST API and MCP server all use them.

Side effects live here only: archive (S3 stand-in), queue state (SQS stand-in with a DLQ),
shipment state (DynamoDB stand-in), proposals and reports. Approval is a separate step:
`execute_proposal` refuses anything that a coordinator has not approved.
"""

from __future__ import annotations

import re
from typing import Any

from app.store import Store

CARD_RE = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
PHONE_RE = re.compile(r"\+?\d[\d \-()]{7,}\d")


def mask_sensitive(text: str) -> str:
    """Mask card numbers, emails and phone numbers before any stored text, reply or trace."""
    text = CARD_RE.sub(lambda m: "**** **** **** " + re.sub(r"\D", "", m.group(0))[-4:], text)
    text = EMAIL_RE.sub("[email masked]", text)
    return PHONE_RE.sub(lambda m: "[phone masked]" if len(re.sub(r"\D", "", m.group(0))) >= 10 else m.group(0), text)


# --- event pipeline: archive, queue, dead-letter queue ---

def archive_event(store: Store, event: dict[str, Any]) -> dict[str, Any]:
    """Keep every raw event for replay. Archiving the same event id twice keeps the first copy (idempotent)."""
    existing = store.get("event", event["event_id"])
    if existing is not None:
        return existing
    return store.put("event", {"id": event["event_id"], "shipment_id": event["shipment_id"],
                               "text": mask_sensitive(event["text"]), "occurred_at": event["occurred_at"]})


def get_queue_item(store: Store, event_id: str) -> dict[str, Any] | None:
    return store.get("queue", event_id)


def enqueue(store: Store, event_id: str) -> dict[str, Any]:
    existing = store.get("queue", event_id)
    if existing is not None:
        return existing
    return store.put("queue", {"id": event_id, "status": "pending", "attempts": 0, "last_error": None})


def set_queue_state(store: Store, event_id: str, status: str, attempts: int, error: str | None) -> dict[str, Any]:
    item = store.get("queue", event_id) or {"id": event_id}
    item.update({"status": status, "attempts": attempts, "last_error": error})
    return store.put("queue", item)


def list_dlq(store: Store) -> list[dict[str, Any]]:
    return [q for q in store.list("queue") if q["status"] == "dlq"]


# --- shipment state and history ---

def get_shipment_history(store: Store, shipment_id: str) -> dict[str, Any] | None:
    shipment = store.get("shipment", shipment_id)
    if shipment is None:
        return None
    carrier = store.get("carrier", shipment["carrier"]) or {"name": "unknown carrier"}
    return {"shipment_id": shipment_id, "carrier": carrier["name"], "lane": shipment["lane"],
            "status": shipment["status"], "events": shipment["events"]}


def record_classification(store: Store, event: dict[str, Any], kind: str, confidence: float) -> dict[str, Any]:
    shipment = store.get("shipment", event["shipment_id"]) or {"carrier": "unknown"}
    carrier = store.get("carrier", shipment["carrier"]) or {"name": "unknown carrier"}
    return store.put("classification", {"id": event["event_id"], "carrier": carrier["name"],
                                        "day": event["occurred_at"][:10], "type": kind,
                                        "confidence": round(confidence, 3)})


# --- proposals: proposed by the agent, decided and executed only by people ---

def propose_resolution(store: Store, event_id: str, shipment_id: str, kind: str, resolution: str,
                       reason: str, data_used: list[str]) -> dict[str, Any]:
    return store.put("proposal", {"event_id": event_id, "shipment_id": shipment_id, "exception_type": kind,
                                  "resolution": resolution, "reason": mask_sensitive(reason),
                                  "data_used": data_used, "status": "proposed", "decided_by": None})


def get_proposal(store: Store, proposal_id: str) -> dict[str, Any] | None:
    return store.get("proposal", proposal_id)


def decide_proposal(store: Store, proposal_id: str, coordinator_id: str, approve: bool) -> dict[str, Any]:
    """A coordinator approves or rejects. Only known coordinators can decide, and only once."""
    if store.get("coordinator", coordinator_id) is None:
        raise PermissionError("unknown coordinator")
    proposal = store.get("proposal", proposal_id)
    if proposal is None:
        raise KeyError("proposal not found")
    if proposal["status"] != "proposed":
        raise ValueError(f"proposal is already {proposal['status']}")
    proposal.update({"status": "approved" if approve else "rejected", "decided_by": coordinator_id})
    return store.put("proposal", proposal)


def execute_proposal(store: Store, proposal_id: str) -> dict[str, Any]:
    """Apply an approved resolution to shipment state. Refuses anything not approved (deny by default)."""
    proposal = store.get("proposal", proposal_id)
    if proposal is None:
        raise KeyError("proposal not found")
    if proposal["status"] != "approved" or not proposal["decided_by"]:
        raise PermissionError("proposal has not been approved by a coordinator")
    shipment = store.get("shipment", proposal["shipment_id"])
    if shipment is not None:
        shipment["last_action"] = proposal["resolution"]
        store.put("shipment", shipment)
    proposal["status"] = "executed"
    return store.put("proposal", proposal)


# --- daily report ---

def exception_report(store: Store, day: str | None = None) -> list[dict[str, Any]]:
    """Exception counts by day, carrier and type (the 'none' type is not an exception)."""
    counts: dict[tuple[str, str, str], int] = {}
    for c in store.list("classification"):
        if c["type"] == "none" or (day and c["day"] != day):
            continue
        key = (c["day"], c["carrier"], c["type"])
        counts[key] = counts.get(key, 0) + 1
    return [{"day": d, "carrier": carrier, "type": kind, "count": n}
            for (d, carrier, kind), n in sorted(counts.items())]

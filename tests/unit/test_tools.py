import pytest

from app.tools import (
    archive_event, decide_proposal, enqueue, exception_report, execute_proposal, get_shipment_history,
    list_dlq, mask_sensitive, propose_resolution, record_classification, set_queue_state,
)
from tests.unit.conftest import make_event


def test_contact_details_are_masked_before_storage():
    masked = mask_sensitive("contact jane.doe@example.test or +44 7700 900123, card 4111 1111 1111 1111")
    assert "jane.doe" not in masked and "900123" not in masked and "4111 1111" not in masked
    assert "**** **** **** 1111" in masked


def test_archive_keeps_the_first_copy_of_an_event(store):
    first = archive_event(store, make_event("EVT-1", "Held at hub, delayed"))
    second = archive_event(store, make_event("EVT-1", "a different text"))
    assert second["text"] == first["text"] and len(store.list("event")) == 1


def test_archived_event_is_masked(store):
    rec = archive_event(store, make_event("EVT-2", "driver email jane@example.test"))
    assert "jane@example.test" not in rec["text"]


def test_enqueue_is_idempotent_and_state_changes_are_recorded(store):
    enqueue(store, "EVT-3")
    assert enqueue(store, "EVT-3")["status"] == "pending"
    set_queue_state(store, "EVT-3", "dlq", 3, "Timeout: boom")
    assert [q["id"] for q in list_dlq(store)] == ["EVT-3"]


def test_shipment_history_and_unknown_shipment(store):
    history = get_shipment_history(store, "SHP-70001")
    assert history["carrier"] == "Demo Freight A" and len(history["events"]) == 2
    assert get_shipment_history(store, "SHP-99999") is None


def test_only_a_known_coordinator_can_decide(store):
    proposal = propose_resolution(store, "EVT-4", "SHP-70001", "delay", "Rebook", "why", ["history"])
    with pytest.raises(PermissionError):
        decide_proposal(store, proposal["id"], "COORD-99", approve=True)


def test_a_proposal_can_be_decided_only_once(store):
    proposal = propose_resolution(store, "EVT-5", "SHP-70001", "delay", "Rebook", "why", ["history"])
    decide_proposal(store, proposal["id"], "COORD-01", approve=False)
    with pytest.raises(ValueError):
        decide_proposal(store, proposal["id"], "COORD-01", approve=True)


def test_execute_refuses_proposals_that_are_not_approved(store):
    proposal = propose_resolution(store, "EVT-6", "SHP-70001", "damage", "Claim", "why", ["history"])
    with pytest.raises(PermissionError):
        execute_proposal(store, proposal["id"])
    decide_proposal(store, proposal["id"], "COORD-01", approve=False)
    with pytest.raises(PermissionError):
        execute_proposal(store, proposal["id"])


def test_approved_proposal_is_executed_and_recorded_on_the_shipment(store):
    proposal = propose_resolution(store, "EVT-7", "SHP-70001", "lost", "Trace search", "why", ["history"])
    decide_proposal(store, proposal["id"], "COORD-01", approve=True)
    done = execute_proposal(store, proposal["id"])
    assert done["status"] == "executed" and get_shipment_history(store, "SHP-70001") is not None
    assert store.get("shipment", "SHP-70001")["last_action"] == "Trace search"


def test_daily_report_counts_exceptions_by_carrier_and_type(store):
    for eid, kind in [("A", "delay"), ("B", "delay"), ("C", "damage"), ("D", "none")]:
        record_classification(store, make_event(eid, "x", day="2026-12-28"), kind, 0.9)
    rows = exception_report(store, day="2026-12-28")
    assert {(r["type"], r["count"]) for r in rows} == {("delay", 2), ("damage", 1)}
    assert exception_report(store, day="2026-01-01") == []

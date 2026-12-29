import pytest
from fastapi.testclient import TestClient

from app import main
from app.agent import ExceptionAgent, ExceptionPipeline
from app.config import Settings
from app.llm import OfflineModel
from app.seed import seed
from app.store import MemoryStore

COORD = {"X-Coordinator-Id": "COORD-01"}


@pytest.fixture
def client():
    store = MemoryStore()
    seed(store)
    settings = Settings(model_provider="offline", max_attempts=2)
    agent = ExceptionAgent(store, OfflineModel(), settings)
    main._state.update(store=store, pipeline=ExceptionPipeline(store, agent, settings.max_attempts))
    return TestClient(main.app)


def event(event_id="EVT-A1", text="Held at DEMO-HUB-2 sorting, delayed one day", shipment="SHP-70001"):
    return {"event_id": event_id, "shipment_id": shipment, "text": text, "occurred_at": "2026-12-28T10:00:00Z"}


def test_health(client):
    assert client.get("/health/live").json() == {"status": "ok"}


def test_ingest_returns_accepted_and_creates_a_proposal(client):
    r = client.post("/v1/events", json=event())
    assert r.status_code == 202 and r.json()["status"] == "done"
    proposals = client.get("/v1/proposals").json()
    assert len(proposals) == 1 and proposals[0]["status"] == "proposed"


def test_ingest_validates_the_body(client):
    r = client.post("/v1/events", json={"event_id": "x"})
    assert r.status_code == 422


def test_archived_event_is_readable_and_masked(client):
    client.post("/v1/events", json=event("EVT-A2", "contact jane@example.test, delayed"))
    body = client.get("/v1/events/EVT-A2").json()
    assert "jane@example.test" not in body["text"]
    assert client.get("/v1/events/EVT-NOPE").status_code == 404


def test_shipment_history_and_not_found(client):
    assert client.get("/v1/shipments/SHP-70002/history").json()["carrier"] == "Demo Freight B"
    assert client.get("/v1/shipments/SHP-99999/history").status_code == 404


def test_approval_requires_a_known_coordinator(client):
    client.post("/v1/events", json=event("EVT-A3"))
    pid = client.get("/v1/proposals").json()[0]["id"]
    assert client.post(f"/v1/proposals/{pid}/approve").status_code == 401
    assert client.post(f"/v1/proposals/{pid}/approve", headers={"X-Coordinator-Id": "COORD-99"}).status_code == 401


def test_execute_is_refused_until_approved(client):
    client.post("/v1/events", json=event("EVT-A4"))
    pid = client.get("/v1/proposals").json()[0]["id"]
    r = client.post(f"/v1/proposals/{pid}/execute", headers=COORD)
    assert r.status_code == 409 and r.json()["code"] == "not_approved"


def test_approve_then_execute_succeeds(client):
    client.post("/v1/events", json=event("EVT-A5"))
    pid = client.get("/v1/proposals").json()[0]["id"]
    approved = client.post(f"/v1/proposals/{pid}/approve", headers=COORD).json()
    assert approved["status"] == "approved" and approved["decided_by"] == "COORD-01"
    assert client.post(f"/v1/proposals/{pid}/execute", headers=COORD).json()["status"] == "executed"


def test_decision_twice_is_a_conflict(client):
    client.post("/v1/events", json=event("EVT-A6"))
    pid = client.get("/v1/proposals").json()[0]["id"]
    client.post(f"/v1/proposals/{pid}/reject", headers=COORD)
    r = client.post(f"/v1/proposals/{pid}/approve", headers=COORD)
    assert r.status_code == 409 and r.json()["code"] == "already_decided"


def test_proposal_lookup(client):
    client.post("/v1/events", json=event("EVT-A7"))
    pid = client.get("/v1/proposals").json()[0]["id"]
    assert client.get(f"/v1/proposals/{pid}").json()["id"] == pid
    assert client.get("/v1/proposals/nope").status_code == 404
    assert client.post("/v1/proposals/nope/approve", headers=COORD).status_code == 404


def test_dlq_lists_and_replay_rules(client):
    assert client.get("/v1/queue/dlq").json() == []
    assert client.post("/v1/queue/dlq/EVT-NOPE/replay").status_code == 404
    client.post("/v1/events", json=event("EVT-A8", "Departed origin hub on time"))
    assert client.post("/v1/queue/dlq/EVT-A8/replay").status_code == 409


def test_report_by_day(client):
    client.post("/v1/events", json=event("EVT-A9"))
    rows = client.get("/v1/reports/exceptions", params={"day": "2026-12-28"}).json()
    assert rows == [{"day": "2026-12-28", "carrier": "Demo Freight A", "type": "delay", "count": 1}]


def test_openapi_documents_every_route(client):
    spec = client.get("/openapi.json").json()
    for path in ("/v1/events", "/v1/queue/dlq", "/v1/queue/dlq/{event_id}/replay", "/v1/proposals",
                 "/v1/proposals/{proposal_id}/approve", "/v1/proposals/{proposal_id}/execute", "/v1/reports/exceptions"):
        assert path in spec["paths"]
        assert "summary" in next(iter(spec["paths"][path].values()))

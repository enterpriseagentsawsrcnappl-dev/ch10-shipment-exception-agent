from app.agent import ExceptionAgent
from app.config import Settings
from app.llm import OfflineModel
from app.tools import get_proposal
from tests.unit.conftest import make_event


def test_delay_event_produces_a_proposal_with_reason_and_data(agent, store):
    result = agent.handle_event(make_event("EVT-10", "Held at DEMO-HUB-2 sorting, delayed one day"))
    assert result.status == "proposed" and result.exception_type == "delay"
    proposal = get_proposal(store, result.proposal_id)
    assert proposal["status"] == "proposed" and "delay found" in proposal["reason"]
    assert proposal["data_used"] and "event text" in proposal["data_used"]


def test_damage_and_loss_get_their_own_resolution(agent, store):
    damage = agent.handle_event(make_event("EVT-11", "Carton arrived crushed"))
    lost = agent.handle_event(make_event("EVT-12", "No scan for five days, parcel not located"))
    assert "damage claim" in get_proposal(store, damage.proposal_id)["resolution"]
    assert "trace search" in get_proposal(store, lost.proposal_id)["resolution"]


def test_routine_event_is_classified_as_no_exception_without_a_proposal(agent, store):
    result = agent.handle_event(make_event("EVT-13", "Departed origin hub on time"))
    assert result.status == "no_exception" and result.proposal_id is None
    assert store.list("proposal") == []


def test_low_confidence_is_left_for_a_coordinator(store, settings):
    class Unsure(OfflineModel):
        def classify(self, text, history):
            return "damage", 0.4

    result = ExceptionAgent(store, Unsure(), Settings(min_confidence=0.6)).handle_event(make_event("EVT-14", "x"))
    assert result.status == "left_for_coordinator" and store.list("proposal") == []


def test_unknown_shipment_is_reported_not_guessed(agent, store):
    result = agent.handle_event(make_event("EVT-15", "Crushed box", shipment_id="SHP-99999"))
    assert result.status == "unknown_shipment" and store.list("proposal") == []


def test_retried_event_does_not_create_a_second_proposal(agent, store):
    event = make_event("EVT-16", "Container crushed on arrival")
    first = agent.handle_event(event)
    second = agent.handle_event(event)
    assert first.proposal_id == second.proposal_id and len(store.list("proposal")) == 1


def test_agent_has_no_way_to_execute_a_proposal(agent):
    assert not hasattr(agent, "execute") and not hasattr(agent, "approve")


def test_agent_never_leaves_a_proposal_executed(agent, store):
    agent.handle_event(make_event("EVT-17", "Water damage on pallet"))
    assert {p["status"] for p in store.list("proposal")} == {"proposed"}

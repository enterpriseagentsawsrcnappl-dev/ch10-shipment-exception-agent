import pytest

from app.agent import ExceptionAgent, ExceptionPipeline
from app.config import Settings
from app.llm import OfflineModel
from app.seed import seed
from app.store import MemoryStore


@pytest.fixture
def store():
    s = MemoryStore()
    seed(s)
    return s


@pytest.fixture
def settings():
    return Settings(model_provider="offline", max_attempts=3, min_confidence=0.6)


@pytest.fixture
def agent(store, settings):
    return ExceptionAgent(store, OfflineModel(), settings)


@pytest.fixture
def pipeline(store, agent, settings):
    return ExceptionPipeline(store, agent, settings.max_attempts)


def make_event(event_id: str, text: str, shipment_id: str = "SHP-70001", day: str = "2026-12-28") -> dict:
    return {"event_id": event_id, "shipment_id": shipment_id, "text": text, "occurred_at": f"{day}T10:00:00Z"}

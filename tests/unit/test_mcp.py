import asyncio

from app import mcp_server
from app.agent import ExceptionAgent, ExceptionPipeline
from app.config import Settings
from app.llm import OfflineModel
from app.seed import seed
from app.store import MemoryStore
from tests.unit.conftest import make_event


def _tool_names():
    return {t.name for t in asyncio.run(mcp_server.mcp.list_tools())}


def test_mcp_server_exposes_read_and_replay_tools_only():
    names = _tool_names()
    assert names == {"shipment.history", "proposal.list", "dlq.replay"}
    assert not any("approve" in n or "execute" in n for n in names)


def test_mcp_tools_use_the_bound_store_and_pipeline():
    store = MemoryStore()
    seed(store)
    pipeline = ExceptionPipeline(store, ExceptionAgent(store, OfflineModel(), Settings()), 3)
    mcp_server.bind(store, pipeline)
    pipeline.ingest(make_event("EVT-M1", "Container crushed on arrival"))
    listed = str(asyncio.run(mcp_server.mcp.call_tool("proposal.list", {})))
    assert "damage" in listed and "proposed" in listed
    history = str(asyncio.run(mcp_server.mcp.call_tool("shipment.history", {"shipment_id": "SHP-70001"})))
    assert "Demo Freight A" in history

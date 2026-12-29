"""MCP server exposing the shipment exception tools (Model Context Protocol, official Python SDK / FastMCP).

Run over stdio for an MCP client:  python -m app.mcp_server
Proposals can be listed and replayed here, but nothing can be approved or executed through MCP:
approval stays with a coordinator on the REST API.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP

from app import tools as shipment_tools
from app.agent import ExceptionPipeline
from app.config import get_settings
from app.store import Store, build_store

mcp = FastMCP("shipment-exception")
_store: Store | None = None
_pipeline: ExceptionPipeline | None = None


def bind(store: Store, pipeline: ExceptionPipeline) -> None:
    global _store, _pipeline
    _store, _pipeline = store, pipeline


def _s() -> Store:
    global _store
    if _store is None:
        bind(build_store(get_settings().database_url), None)  # type: ignore[arg-type]
    assert _store is not None
    return _store


@mcp.tool(name="shipment.history")
def shipment_history(shipment_id: str) -> dict[str, Any] | None:
    """Carrier, lane, status and recent events for one shipment."""
    return shipment_tools.get_shipment_history(_s(), shipment_id)


@mcp.tool(name="proposal.list")
def proposal_list() -> list[dict[str, Any]]:
    """Resolution proposals and their approval status (read only)."""
    return _s().list("proposal")


@mcp.tool(name="dlq.replay")
def dlq_replay(event_id: str) -> dict[str, Any]:
    """Replay a dead-lettered event through the agent. Replay only proposes; it never approves or executes."""
    assert _pipeline is not None, "pipeline not bound"
    return _pipeline.replay(event_id)


if __name__ == "__main__":
    mcp.run()

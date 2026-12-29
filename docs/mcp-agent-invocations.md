# MCP and Agent Tool Invocations (ch10)

This sequence shows how the classifier agent calls the local tool functions, and how an MCP client reaches the same tools through the FastMCP server. The agent has no execute method, and the MCP server exposes history, proposal listing and dead-letter replay only. Applying a resolution is reachable only through the REST execute route, which refuses any proposal that a coordinator has not approved.

```mermaid
sequenceDiagram
    participant Agent as ExceptionAgent
    participant Tools as app/tools.py
    participant MCPClient as MCP client (stdio)
    participant MCP as app/mcp_server.py
    participant Coord as Coordinator (REST)
    participant Store as Store
    Agent->>Tools: get_shipment_history(shipment_id)
    Agent->>Tools: propose_resolution (proposed only)
    Tools->>Store: write proposal
    MCPClient->>MCP: shipment.history (shipment_id)
    MCP->>Tools: get_shipment_history
    MCPClient->>MCP: proposal.list
    MCPClient->>MCP: dlq.replay (event_id)
    MCP->>Tools: replay through ExceptionPipeline, same path as REST
    Coord->>Tools: approve or reject (known coordinator only)
    Coord->>Tools: execute_proposal (refused unless approved)
    Tools->>Store: update shipment last_action, mark executed
```

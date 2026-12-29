# Architecture: Shipment Exception Agent (ch10)

This diagram shows how the FastAPI routes, the event pipeline, the classifier agent, the coordinator approval gate and the store fit together. Archive and queue are local stand-ins for S3 and SQS, and the EventBridge consumer is not exercised. The agent only proposes; the execute route is the single place that changes shipment state.

```mermaid
flowchart LR
    Source["Event source (POST /v1/events)"] --> API["app/main.py FastAPI routes"]
    API --> Pipeline["app/agent.py ExceptionPipeline"]
    Pipeline --> Archive["app/tools.py archive_event (S3 stand-in)"]
    Pipeline --> Queue["app/tools.py enqueue (SQS stand-in)"]
    Pipeline --> Agent["app/agent.py ExceptionAgent"]
    Agent --> Model["app/llm.py ChatModel (OfflineModel or Bedrock)"]
    Agent --> Tools["app/tools.py history, classification, proposal"]
    Coordinator["Coordinator (X-Coordinator-Id)"] --> API
    API --> Tools
    Tools --> Store["app/store.py Store (PostgreSQL or in-memory)"]
    Archive --> Store
    Queue --> Store
    MCP["app/mcp_server.py FastMCP tools"] --> Tools
    MCP --> Pipeline
```

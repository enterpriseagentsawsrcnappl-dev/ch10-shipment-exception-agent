# Request Flow: One Shipment Event (ch10)

This sequence follows one event posted to `POST /v1/events` from the route through archive, queue, the classifier agent and the store, and back as a 202 response. Failures inside the agent are recorded on the queue item and retried before the event is dead-lettered. The proposal it may create waits for a coordinator.

```mermaid
sequenceDiagram
    participant Client as Event source
    participant API as app/main.py
    participant Pipe as ExceptionPipeline
    participant Agent as ExceptionAgent
    participant Model as ChatModel
    participant Tools as app/tools.py
    participant Store as Store
    Client->>API: POST /v1/events
    API->>Pipe: ingest(event)
    Pipe->>Tools: archive_event, enqueue (pending)
    Tools->>Store: write event and queue records
    Pipe->>Agent: handle_event(event), attempt n
    Agent->>Tools: get_shipment_history
    Agent->>Model: classify(text, history)
    Model-->>Agent: kind, confidence
    Agent->>Tools: record_classification
    alt exception at or above min_confidence
        Agent->>Tools: propose_resolution (status proposed)
    end
    Agent-->>Pipe: Result
    Pipe->>Tools: set_queue_state (done, or pending and retry, or dlq)
    API-->>Client: 202 QueueOut (event_id, status, attempts)
```

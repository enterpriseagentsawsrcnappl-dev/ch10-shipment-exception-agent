# Agentic Flow: Event Queue and Proposal Lifecycle (ch10)

This state diagram covers the classifier's path through the queue and the proposal's approval states, taken from `ExceptionPipeline` and `ExceptionAgent` in `app/agent.py` and the decision functions in `app/tools.py`. Each attempt either finishes the event or sends it back to pending, and after `max_attempts` it is dead-lettered. The agent can only reach Proposed; Approved and Executed need a coordinator.

```mermaid
stateDiagram-v2
    [*] --> Pending
    Pending --> Processing: attempt
    Processing --> Done: unknown shipment
    Processing --> Classified: classify event
    Processing --> Pending: failure, attempts below max
    Processing --> DLQ: failure, attempts at max
    DLQ --> Pending: replay resets attempts
    Classified --> NoException: kind none
    Classified --> LeftForCoordinator: confidence below minimum
    Classified --> Proposed: exception at or above minimum
    NoException --> Done
    LeftForCoordinator --> Done
    Proposed --> Done: queue marked done
    Proposed --> Approved: coordinator approves
    Proposed --> Rejected: coordinator rejects
    Approved --> Executed: execute applies resolution
    Done --> [*]
    Executed --> [*]
    Rejected --> [*]
```

from app.tools import get_queue_item, list_dlq
from tests.unit.conftest import make_event

LABELS = {
    "delay": ["Held at {hub} sorting, delayed one day", "Missed connection at {hub}, now late",
              "Running behind schedule after weather", "Trailer stuck, delay at {hub}"],
    "damage": ["Carton arrived crushed at {hub}", "Water damage noted on pallet at {hub}",
               "Seal broken, contents damaged", "Corner dented during handling at {hub}"],
    "lost": ["No scan for five days, parcel not located", "Item missing from manifest at {hub}",
             "Pallet cannot be found after {hub}", "No scan since {hub}, shipment lost"],
    "none": ["Departed origin hub on time", "Out for delivery", "Delivered to front desk at {hub}",
             "Picked up from shipper"],
}


def labelled_events(total: int = 200):
    kinds = list(LABELS)
    events = []
    for i in range(total):
        kind = kinds[i % len(kinds)]
        template = LABELS[kind][(i // len(kinds)) % len(LABELS[kind])]
        text = template.format(hub=f"DEMO-HUB-{i % 5 + 1}")
        events.append((make_event(f"EVT-L{i:03d}", text), kind))
    return events


def test_no_event_is_lost_with_injected_failures(pipeline, store):
    failing_once = set()
    always_failing = set()
    events = [make_event(f"EVT-F{i:03d}", "Held at hub, delayed") for i in range(200)]
    for i, event in enumerate(events):
        if i % 7 == 0:
            failing_once.add(event["event_id"])
        if i % 40 == 3:
            always_failing.add(event["event_id"])
    seen = {}

    def flaky(event):
        seen[event["event_id"]] = seen.get(event["event_id"], 0) + 1
        if event["event_id"] in always_failing:
            raise TimeoutError("injected: carrier API timeout")
        if event["event_id"] in failing_once and seen[event["event_id"]] == 1:
            raise ConnectionError("injected: transient queue error")

    pipeline._failure_hook = flaky
    for event in events:
        pipeline.ingest(event)
    assert len(store.list("event")) == 200  # zero loss at the archive
    states = [get_queue_item(store, e["event_id"])["status"] for e in events]
    assert states.count("done") + states.count("dlq") == 200
    assert {q["id"] for q in list_dlq(store)} == always_failing


def test_a_dlq_message_can_be_replayed_successfully(pipeline, store):
    event = make_event("EVT-R01", "Held at hub, delayed")
    def down(_event):
        raise TimeoutError("down")

    pipeline._failure_hook = down
    assert pipeline.ingest(event)["status"] == "dlq"
    pipeline._failure_hook = None
    assert pipeline.replay("EVT-R01")["status"] == "done"
    assert list_dlq(store) == []


def test_only_dead_lettered_events_can_be_replayed(pipeline):
    pipeline.ingest(make_event("EVT-R02", "Departed origin hub on time"))
    try:
        pipeline.replay("EVT-R02")
        raised = False
    except ValueError:
        raised = True
    assert raised


def test_replay_of_unknown_event_is_a_key_error(pipeline):
    try:
        pipeline.replay("EVT-NOPE")
        raised = False
    except KeyError:
        raised = True
    assert raised


def test_classification_matches_labelled_exceptions_for_at_least_85_percent_of_200_events(pipeline, store):
    labelled = labelled_events(200)
    for event, _ in labelled:
        pipeline.ingest(event)
    records = {c["id"]: c["type"] for c in store.list("classification")}
    correct = sum(1 for event, label in labelled if records.get(event["event_id"]) == label)
    assert correct / len(labelled) >= 0.85


def test_proposals_are_never_executed_without_approval(pipeline, store):
    for event, label in labelled_events(40):
        pipeline.ingest(event)
    statuses = {p["status"] for p in store.list("proposal")}
    assert statuses and statuses == {"proposed"}

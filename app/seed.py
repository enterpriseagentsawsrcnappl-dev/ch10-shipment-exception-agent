"""Demo data: synthetic shipments, carriers and coordinators. No real customer or carrier data."""

from __future__ import annotations

from app.store import Store

CARRIERS = [
    {"id": "CAR-DEMO-A", "name": "Demo Freight A"},
    {"id": "CAR-DEMO-B", "name": "Demo Freight B"},
]

COORDINATORS = [
    {"id": "COORD-01", "name": "Test Coordinator One"},
]

SHIPMENTS = [
    {"id": "SHP-70001", "carrier": "CAR-DEMO-A", "lane": "DEMO-HUB-1 to DEMO-HUB-2", "status": "in_transit",
     "events": ["Departed origin hub on time", "Held at DEMO-HUB-2 sorting, delayed one day"]},
    {"id": "SHP-70002", "carrier": "CAR-DEMO-B", "lane": "DEMO-HUB-3 to DEMO-HUB-4", "status": "in_transit",
     "events": ["Picked up from shipper", "Container seal intact at departure"]},
]


def seed(store: Store) -> None:
    if store.list("shipment"):
        return
    for carrier in CARRIERS:
        store.put("carrier", carrier)
    for coordinator in COORDINATORS:
        store.put("coordinator", coordinator)
    for shipment in SHIPMENTS:
        store.put("shipment", shipment)

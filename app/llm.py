"""Classifier adapter. The agent only needs `classify`, so the tests run offline.

OfflineModel is deterministic (keyword rules), used for tests and the local demo.
BedrockModel calls a Bedrock model through the Converse API when SHIPMENT_MODEL_PROVIDER=bedrock.
It needs AWS credentials and is not used in tests.
"""

from __future__ import annotations

from typing import Protocol

from app.config import Settings

EXCEPTION_TYPES = ("delay", "damage", "lost", "none")
RULES = {
    "delay": ("delay", "late", "behind schedule", "missed connection", "held at"),
    "damage": ("damage", "broken", "crushed", "dented", "water", "torn"),
    "lost": ("lost", "missing", "not located", "no scan", "cannot be found"),
}


class ChatModel(Protocol):
    name: str

    def classify(self, text: str, history: list[str]) -> tuple[str, float]: ...


class OfflineModel:
    name = "offline-rules-v1"

    def classify(self, text: str, history: list[str]) -> tuple[str, float]:
        lowered = text.lower()
        scores = {kind: sum(word in lowered for word in words) for kind, words in RULES.items()}
        best, hits = max(scores.items(), key=lambda kv: kv[1])
        if hits == 0:
            return "none", 0.9
        return best, min(0.95, 0.7 + 0.1 * hits)


class BedrockModel:
    """Classifies with a Bedrock model via Converse. Needs AWS credentials; not used in tests."""

    name = "bedrock"

    def __init__(self, settings: Settings) -> None:
        import boto3

        self._client = boto3.client("bedrock-runtime", region_name=settings.aws_region)
        self._model_id = settings.bedrock_model_id

    def classify(self, text: str, history: list[str]) -> tuple[str, float]:
        resp = self._client.converse(
            modelId=self._model_id,
            messages=[{"role": "user", "content": [{"text":
                f"Classify this shipment event as one of {', '.join(EXCEPTION_TYPES)}. "
                f"Reply with the label only.\n\n{text}"}]}],
            inferenceConfig={"maxTokens": 10, "temperature": 0},
        )
        answer = resp["output"]["message"]["content"][0]["text"].strip().lower()
        kind = answer if answer in EXCEPTION_TYPES else "none"
        return kind, 0.8 if kind != "none" else 0.5


def build_model(settings: Settings) -> ChatModel:
    if settings.model_provider == "bedrock":
        return BedrockModel(settings)
    return OfflineModel()

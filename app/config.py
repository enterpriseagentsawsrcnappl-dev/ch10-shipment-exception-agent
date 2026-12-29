"""Runtime settings, read from environment variables (12-factor)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SHIPMENT_", extra="ignore")

    database_url: str | None = None          # None: in-memory store (tests, local demo)
    model_provider: str = "offline"          # "offline" or "bedrock" (classifier model)
    bedrock_model_id: str = "anthropic.claude-3-5-haiku-20241022-v1:0"
    aws_region: str = "us-east-1"
    max_attempts: int = 3                    # attempts per event before it goes to the dead-letter queue
    min_confidence: float = 0.6              # below this the event is left for a coordinator, no proposal


@lru_cache
def get_settings() -> Settings:
    return Settings()

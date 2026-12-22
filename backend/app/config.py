from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: str = "sqlite+aiosqlite:///./replay_harness.db"

    # Decision engine (gemini | jev | mock)
    decision_provider: Literal["gemini", "jev", "mock"] = "gemini"
    decision_model: str = "gemini-decision-2"
    guardrail_risk_threshold: float = 0.70

    # Strict mode (default True): fail fast if required live API keys are missing or live calls error.
    # Set REQUIRE_LIVE_APIS=false to enable the local calibrated evaluator & deterministic simulator fallbacks.
    require_live_apis: bool = True

    # API keys
    gemini_api_key: str = ""
    typesafe_api_key: str = ""
    jev_endpoint: str = "https://api.typesafe.ai/v1/decision"
    openai_api_key: str = ""
    anthropic_api_key: str = ""

    # Routing models
    fast_model: str = "gemini-2.5-flash"
    reasoning_model: str = "gemini-2.5-pro"

    # Execution tuning
    max_steps_per_run: int = 16
    stream_step_delay_ms: int = 180  # Smooth visual cadence for live demo SSE

    # Server
    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    log_level: str = "INFO"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

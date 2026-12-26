"""Application settings, loaded from the environment."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore"
    )

    # --- database -------------------------------------------------------
    # Local dev uses the Homebrew Postgres; production points at Supabase.
    database_url: str = "postgresql+asyncpg://localhost/twiggy"

    # --- server ---------------------------------------------------------
    public_base_url: str = "http://localhost:8000"
    cors_origins: str = "http://localhost:5173,http://localhost:3000"

    # --- agent ----------------------------------------------------------
    anthropic_api_key: str = ""
    genie_model: str = "claude-opus-5"
    genie_max_steps: int = 12

    # --- policy knobs ---------------------------------------------------
    # M5: "asks again above Rs 2,000"
    high_value_threshold_rupees: int = 2000
    # M3: confirmation ids must expire
    confirmation_ttl_seconds: int = 300
    # M2: ETA = prep time + distance-based travel
    delivery_speed_kmph: float = 25.0
    dispatch_overhead_minutes: int = 5

    # --- commerce -------------------------------------------------------
    # Both default to zero on purpose. The dataset carries no fee or tax
    # data, and every sample intent states its budget in dish-price terms
    # ("under 300"). Inventing a fee would silently push a compliant order over
    # a budget the user explicitly named. The columns and the arithmetic exist,
    # so switching these on is a config change, not a code change.
    delivery_fee_rupees: int = 0
    tax_rate: float = 0.0
    # Order simulator: real minutes per lifecycle step (compressed for demos).
    simulator_speedup: float = 60.0

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

"""Runtime configuration, read from the environment (and .env in dev).

The API key is read here and passed explicitly to the extractor, never hardcoded
and never sent to the browser. In the deployed container the key comes from a
real environment variable (the host's secret store); .env is a dev convenience.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    anthropic_api_key: str | None = None
    daily_budget_usd: float = Field(5.0, ge=0, allow_inf_nan=False)
    haiku_model: str = "claude-haiku-4-5-20251001"
    # Threads for one OCR inference. 0 means the CPUs the process can use,
    # container quota included (see extract/ocr.py).
    ocr_threads: int = Field(0, ge=0)
    # Replay mode (the public demo): a folder written by tools/build_replay_pack.py.
    # When set, the reader's output is replayed from the pack for its sample
    # labels, uploads are refused, and no reader client is ever built, so no
    # key is used and nothing is spent. OCR and the rules still run.
    replay_dir: str | None = None
    # Keep a copy of every real reader answer here, keyed for a replay pack.
    record_dir: str | None = None


def get_settings() -> Settings:
    return Settings()

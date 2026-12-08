"""Runtime configuration, read from the environment (and .env in dev).

The API key is read here and passed explicitly to the extractor, never hardcoded
and never sent to the browser. In the deployed container the key comes from a
real environment variable (the host's secret store); .env is a dev convenience.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    anthropic_api_key: str | None = None
    daily_budget_usd: float = Field(5.0, ge=0, allow_inf_nan=False)
    haiku_model: str = "claude-haiku-4-5-20251001"
    # Which vision provider reads labels. "haiku" is Anthropic's Claude Haiku;
    # "openai" is OpenAI's Responses API. Switching back is this one setting.
    reader: Literal["haiku", "openai"] = "haiku"
    # Read from the process environment, which the credential store's
    # `secret.py run --secret OPENAI_API_KEY` sets for this one process.
    openai_api_key: str | None = None
    openai_model: str = "gpt-6.2-sol"
    openai_effort: str = "medium"
    # Every OpenAI request carries this output limit (reasoning included); the
    # reply stops there. The input allowance only sizes each call's reservation
    # against the cap: a call is reserved at both limits at full price.
    openai_max_output_tokens: int = Field(8000, gt=0)
    openai_max_input_tokens: int = Field(8000, gt=0)
    # A hard cap on what the paid reader may spend in this process, counted
    # from the usage each reply reports (extract/spend.py). Unset means no cap
    # beyond the daily budget's estimate.
    spend_cap_usd: float | None = Field(None, gt=0, allow_inf_nan=False)
    # One JSON line per paid call: tokens, reasoning tokens, cost, running total.
    # Works with or without a cap.
    usage_log: str | None = None
    # One reader call at startup so the first user does not pay the cold start.
    # It is a paid call; a scoring run turns it off so every call is a label.
    warm_reader: bool = True

    def reader_key(self) -> str | None:
        """The key the configured reader uses."""
        return self.openai_api_key if self.reader == "openai" else self.anthropic_api_key

    def reader_model(self) -> str:
        return self.openai_model if self.reader == "openai" else self.haiku_model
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

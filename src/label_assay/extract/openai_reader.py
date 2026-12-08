"""OpenAI vision adapter (Responses API), behind the same port as Claude Haiku.

Blind the same way: ``extract`` takes only the image, and the prompt and schema
are the shared constants in ``extract/prompt.py``. The reply is constrained by
a strict JSON schema and validated against the Pydantic ``Extraction`` model.
``store`` is off, so the label is not kept for later retrieval by this call.

Cost is computed from the usage each reply reports, at the per-token prices
below, and can be held under a hard cap (``extract/spend.py``). Reasoning
tokens are billed as output.
"""

from __future__ import annotations

import base64
import json

import httpx
from pydantic import ValidationError

from label_assay.extract.base import Extraction
from label_assay.extract.prompt import READER_PROMPT, conformance_error, extraction_schema, media_type
from label_assay.extract.spend import SpendCap

# USD per million tokens, Standard tier, requests under 272K input tokens.
# Source: developers.openai.com/api/docs/models/gpt-6.2-sol, read 2026-12-08.
_PRICES = {
    "gpt-6.2-sol": {"input": 2.00, "cached_input": 0.10, "output": 10.00},
}


def cost_usd(model: str, usage: dict) -> float:
    price = _PRICES[model]
    cached = (usage.get("input_tokens_details") or {}).get("cached_tokens", 0) or 0
    fresh = (usage.get("input_tokens") or 0) - cached
    output = usage.get("output_tokens") or 0
    return (fresh * price["input"] + cached * price["cached_input"] + output * price["output"]) / 1_000_000


class OpenAIExtractor:
    def __init__(self, api_key: str, model: str = "gpt-6.2-sol", effort: str = "medium", *,
                 timeout: float = 600.0, spend: SpendCap | None = None, client: httpx.Client | None = None,
                 max_output_tokens: int = 8000, max_input_tokens: int = 8000) -> None:
        if model not in _PRICES:
            raise ValueError(f"no price recorded for {model!r}; add it to _PRICES from the provider's page first")
        if max_output_tokens <= 0 or max_input_tokens <= 0:
            raise ValueError("token limits must be positive")
        self._client = client or httpx.Client(base_url="https://api.openai.com/v1", timeout=timeout)
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._model = model
        self._effort = effort
        self._spend = spend
        # Reasoning tokens count toward max_output_tokens, so the provider stops
        # the reply there; the input allowance sizes the reservation only.
        self._max_output_tokens = max_output_tokens
        self._ceiling = cost_usd(model, {"input_tokens": max_input_tokens, "output_tokens": max_output_tokens})

    def extract(self, image: bytes) -> Extraction:
        reserved = self._spend.reserve(self._ceiling) if self._spend else 0.0
        usage = None
        try:
            data = base64.b64encode(image).decode("ascii")
            response = self._client.post("/responses", headers=self._headers, json={
                "model": self._model,
                "store": False,
                "reasoning": {"effort": self._effort},
                "max_output_tokens": self._max_output_tokens,
                "input": [{"role": "user", "content": [
                    {"type": "input_image", "image_url": f"data:{media_type(image)};base64,{data}"},
                    {"type": "input_text", "text": READER_PROMPT},
                ]}],
                "text": {"format": {"type": "json_schema", "name": "label_fields",
                                    "schema": extraction_schema(strict=True), "strict": True}},
            })
            response.raise_for_status()
            body = response.json()
            usage = body.get("usage")
        finally:
            if self._spend:
                # Without reported usage the provider may still have billed the
                # call, so it is charged its whole reservation.
                cost = cost_usd(self._model, usage) if usage else reserved
                self._spend.settle(reserved, cost, usage, self._model)
        status = body.get("status")
        if status != "completed":
            reason = (body.get("incomplete_details") or {}).get("reason")
            raise RuntimeError(f"model stopped before finishing the extraction ({status}{': ' + reason if reason else ''})")
        texts = [part.get("text", "") for item in body.get("output", []) if item.get("type") == "message"
                 for part in item.get("content", []) if part.get("type") == "output_text"]
        if not texts:
            raise RuntimeError("model returned no text output")
        try:
            return Extraction.model_validate(json.loads("".join(texts)))
        except json.JSONDecodeError:
            raise RuntimeError("model returned output that is not JSON") from None
        except ValidationError as exc:
            raise conformance_error(exc) from None

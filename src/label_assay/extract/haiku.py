"""Claude Haiku vision adapter.

Blind by construction: ``extract`` takes only the image, and the prompt is a
constant — no application data and no OCR text is ever interpolated into it, so
the model cannot "find" an expected answer. The schema forces the model to quote
the printed text (``verbatim``) before it commits to a value. Extended thinking
is off and the output schema is terse: output tokens dominate latency and this
must clear five seconds per label.

The tool schema is written out by hand (no ``$ref``/``$defs``) so it maps cleanly
onto the tool-use input_schema; the returned object is validated against the
Pydantic ``Extraction`` model, which stays the single definition of the shape.
"""

from __future__ import annotations

import base64

import anthropic
from pydantic import ValidationError

from label_assay.extract.base import Extraction
from label_assay.extract.prompt import READER_PROMPT, conformance_error, extraction_schema, media_type

# The prompt and field schema are shared with every provider (extract/prompt.py).
_PROMPT = READER_PROMPT
_TOOL = {
    "name": "record_label_fields",
    "description": "Record the mandatory fields visible on the alcohol beverage label.",
    "input_schema": extraction_schema(),
}
_media_type = media_type


class HaikuExtractor:
    def __init__(self, api_key: str, model: str = "claude-haiku-4-5-20251001", timeout: float = 15.0) -> None:
        # A short timeout, because the SDK default is 10 minutes — fatal against a
        # 5-second budget. One retry on 429/5xx: the SDK default of two can hold
        # a single check for three consecutive timeouts.
        self._client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=1)
        self._model = model

    def extract(self, image: bytes) -> Extraction:
        data = base64.standard_b64encode(image).decode("ascii")
        response = self._client.messages.create(
            model=self._model,
            max_tokens=1024,
            tools=[_TOOL],
            tool_choice={"type": "tool", "name": _TOOL["name"]},
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": _media_type(image), "data": data},
                        },
                        {"type": "text", "text": _PROMPT},
                    ],
                }
            ],
        )
        # A reply cut off at the token limit, or declined, can still carry a
        # tool call with half its fields; say what happened instead of
        # reporting a schema error or validating a truncated transcript.
        stop_reason = getattr(response, "stop_reason", None)
        if stop_reason in ("max_tokens", "refusal"):
            raise RuntimeError(f"model stopped before finishing the extraction ({stop_reason})")
        for block in response.content:
            if block.type == "tool_use":
                try:
                    return Extraction.model_validate(block.input)
                except ValidationError as exc:
                    # Field locations and error types only: the error's repr
                    # carries the transcribed label text (extract/prompt.py).
                    raise conformance_error(exc) from None
        raise RuntimeError("model did not return the expected tool call")

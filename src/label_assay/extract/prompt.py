"""The reader's instructions and output shape, shared by every vision provider.

One owner, so switching providers changes how the image is sent and nothing
about what is asked: the same constant prompt (no application data and no OCR
text is ever interpolated, so a reader cannot "find" an expected answer) and the
same fields, each quoted before it is valued.
"""

from __future__ import annotations

from label_assay.extract.base import Extraction

READER_PROMPT = (
    "You are assisting a TTB label examiner. Read this U.S. alcohol beverage "
    "label and extract only what is VISIBLE in the image. For each field: first "
    "quote the exact text as printed, then say whether it is present, then give "
    "the value. If a field is not visible, set found to false and verbatim to "
    "null. Do NOT guess and do NOT recite what such a label usually says. Report "
    "the government warning exactly as printed, including any deviation from the "
    "standard wording or capitalization. For the name and address, quote the "
    "whole statement with its leading words (such as \"Bottled by\" or "
    "\"Imported by\"), the name and the city and State."
)

# What each field is, given to the model beside its slot. The first five were
# understood from their names alone; the two added later are spelled out.
FIELD_HINTS = {
    "brand_name": "The brand name.",
    "class_type": "The class and type designation, such as \"Kentucky Straight Bourbon Whisky\" or \"Red Table Wine\".",
    "alcohol_content": "The whole alcohol content statement, including any proof.",
    "net_contents": "The net contents statement, every unit printed.",
    "government_warning": "The government health warning statement.",
    "name_address": "The name and address statement of the bottler, producer or importer, with its leading phrase.",
    "country_of_origin": "A country of origin statement, such as \"Product of France\". Null if none is printed.",
}

FIELD_SCHEMA = {
    "type": "object",
    "properties": {
        "verbatim": {"type": ["string", "null"], "description": "Exact text as printed, or null if not visible."},
        "found": {"type": "boolean", "description": "True only if the field is visible on the label."},
        "value": {"type": ["string", "null"], "description": "The value, lightly cleaned; null if not found."},
    },
    "required": ["verbatim", "found", "value"],
}
# The warning is judged on its quote alone (verify/engine.py), and the quote is
# the longest thing the model writes. Asked for a value too, it usually wrote
# the statement out a second time: measured on the 11 registry labels, 372
# output tokens at the median against 345 without, and the reply's time is
# almost all generation. So this one field's value slot is told to stay null.
WARNING_SCHEMA = {
    **FIELD_SCHEMA,
    "properties": {
        **FIELD_SCHEMA["properties"],
        "value": {
            "type": ["string", "null"],
            "description": "Always null for this field: the verbatim quote is the value. Do not repeat it.",
        },
    },
}
FIELDS = tuple(Extraction.model_fields)


def extraction_schema(*, strict: bool = False) -> dict:
    """The whole reply's JSON schema. ``strict`` adds what a strict structured-
    output mode requires: no properties beyond the declared ones."""

    def closed(schema: dict) -> dict:
        return {**schema, "additionalProperties": False} if strict else schema

    return closed({
        "type": "object",
        "properties": {name: closed({**(WARNING_SCHEMA if name == "government_warning" else FIELD_SCHEMA),
                                     "description": FIELD_HINTS[name]})
                       for name in FIELDS},
        "required": list(FIELDS),
    })


def media_type(image: bytes) -> str:
    if image[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if image[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if image[:4] == b"RIFF" and image[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("unsupported image type (expected PNG, JPEG, or WEBP)")


def conformance_error(exc) -> RuntimeError:
    """A schema failure named by field location and error type only. A
    ValidationError's repr embeds the offending values, here the transcribed
    label text, which must not reach the log."""
    where = "; ".join(".".join(str(part) for part in err["loc"]) + f" ({err['type']})" for err in exc.errors())
    return RuntimeError(f"model returned a non-conforming extraction: {where}")

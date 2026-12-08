"""What every matcher is handed."""

from __future__ import annotations

from dataclasses import dataclass

from label_assay.domain.models import Application, Finding, Verdict
from label_assay.extract.base import Extraction
from label_assay.extract.ocr import OcrLine
from label_assay.rulebook.loader import Rule


@dataclass(frozen=True)
class VerifyContext:
    extraction: Extraction
    application: Application
    ocr_lines: list[OcrLine] | None = None
    image: bytes | None = None
    beverage_class: str = "spirits"


def finding(rule: Rule, verdict: Verdict, detail: str, diff: tuple = (), beverage_class: str = "") -> Finding:
    return Finding(
        rule_id=rule.id,
        title=rule.title,
        citation=rule.citation_for(beverage_class),
        verdict=verdict,
        detail=detail,
        diff=list(diff),
    )

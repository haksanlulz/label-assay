"""Stateless review forms: no model calls, stored uploads or replaced verdicts.

A review opens three ways: from a result page, which posts its own report
here (no save and re-upload); from a saved full-report JSON; or from a saved
review record, reopened with its decisions so pending ones can be finished.
"""
import json
from pathlib import Path

from fastapi import APIRouter, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates

from label_assay import __version__
from label_assay.config import get_settings
from label_assay.domain.review import (
    CHOICES, MAX_REVIEW_RECORD_BYTES, MAX_REVIEW_SOURCE_BYTES, ReviewSource, dump_review, load_review,
    make_review,
)
from label_assay.web.comparison import read_saved_report

router = APIRouter()
_TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
_TEMPLATES.env.globals["replay_mode"] = lambda: bool(get_settings().replay_dir)
_MAX_BYTES = MAX_REVIEW_SOURCE_BYTES
# URL-encoded form fields count percent escapes and the field name before decoding.
_MAX_FORM_PART_BYTES = 3 * _MAX_BYTES + len("source_json")


_REVIEW_KIND = "label-assay-human-review"


def page(request, *, source=None, values=None, error=None, status=200, reopened=None):
    return _TEMPLATES.TemplateResponse(request, "review.html", {
        "version": __version__, "source": source, "choices": CHOICES,
        "source_json": source.model_dump_json() if source else "",
        "values": values or {}, "error": error, "reopened": reopened, "review_kind": _REVIEW_KIND,
    }, status_code=status, headers={"Cache-Control": "no-store"})


def _source_from_report(content: bytes, index: int) -> ReviewSource:
    selected = read_saved_report(content, index)
    selected["report"] = selected["report"].model_dump(mode="json")
    return ReviewSource.model_validate(selected)


def _reopen(content: bytes):
    """A saved review record back as the form it was exported from. The record
    is validated whole first, digest included, so a record whose report was
    edited after export is refused rather than reopened."""
    record = load_review(content)
    source = ReviewSource.model_validate(record.source_report.model_dump(mode="json"))
    by_rule = {decision.rule_id: decision for decision in record.decisions}
    values = {"reviewer": record.reviewer, "notes": record.notes}
    for index, finding in enumerate(source.report.findings):
        decision = by_rule[finding.rule_id]
        values[f"decision_{index}"] = decision.choice
        values[f"note_{index}"] = decision.note
    pending = sum(decision.choice == "pending" for decision in record.decisions)
    reopened = {"reviewer": record.reviewer, "reviewed_at": record.reviewed_at.isoformat(timespec="seconds"),
                "pending": pending, "total": len(record.decisions)}
    return source, values, reopened


def _is_review_record(content: bytes) -> bool:
    try:
        data = json.loads(content)
    except (ValueError, RecursionError):
        return False
    return isinstance(data, dict) and data.get("kind") == _REVIEW_KIND


@router.get("/review", response_class=HTMLResponse)
def review_form(request: Request):
    return page(request)


@router.post("/review/load", response_class=HTMLResponse)
async def review_load(request: Request, report_file: UploadFile, report_index: int = Form(0)):
    try:
        content = await report_file.read(MAX_REVIEW_RECORD_BYTES + 1)
        if len(content) > MAX_REVIEW_RECORD_BYTES:
            return page(request, error="Choose a file no larger than 32 MB.", status=413)
        if _is_review_record(content):
            try:
                source, values, reopened = _reopen(content)
            except (ValueError, RecursionError):
                return page(request, status=422, error="This review record does not match its own report "
                            "digest or is incomplete, so it cannot be reopened. Start again from the report.")
            return page(request, source=source, values=values, reopened=reopened)
        if len(content) > _MAX_BYTES:
            return page(request, error="Choose a report no larger than 5 MB.", status=413)
        return page(request, source=_source_from_report(content, report_index))
    except (ValueError, RecursionError):
        return page(request, error="Choose a completed label row in a valid full-report JSON export, "
                    "or a saved review record.", status=422)
    finally:
        await report_file.close()


@router.post("/review/start", response_class=HTMLResponse)
async def review_start(request: Request):
    """The result page's own report, posted from its "Review this label" form."""
    try:
        async with request.form(max_files=0, max_fields=1,
                                max_part_size=_MAX_FORM_PART_BYTES) as form:
            raw = form.get("report_json")
            if not isinstance(raw, str) or len(form.multi_items()) != 1:
                raise ValueError("Missing report.")
            content = raw.encode("utf-8")
            if len(content) > _MAX_BYTES:
                return page(request, error="This report is larger than 5 MB.", status=413)
            return page(request, source=_source_from_report(content, 0))
    except (ValueError, RecursionError):
        return page(request, status=422, error="This report could not be opened for review. "
                    "Run the check again, or save the report and open it below.")


@router.post("/review/export")
async def review_export(request: Request):
    source, values = None, {}
    try:
        async with request.form(max_files=0, max_fields=1003,
                                max_part_size=_MAX_FORM_PART_BYTES) as form:
            values = dict(form)
            if len(form.multi_items()) != len(values) or any(not isinstance(v, str) for v in values.values()):
                raise ValueError("Duplicate or invalid form fields.")
            raw = values.get("source_json", "")
            if len(raw.encode("utf-8")) > _MAX_BYTES:
                raise ValueError("Report too large.")
            source = ReviewSource.model_validate_json(raw)
            expected = {"source_json", "reviewer", "notes"}
            decisions = []
            for index, finding in enumerate(source.report.findings):
                expected.update({f"decision_{index}", f"note_{index}"})
                decisions.append({"rule_id": finding.rule_id,
                                  "choice": values.get(f"decision_{index}"),
                                  "note": values.get(f"note_{index}", "")})
            if set(values) != expected:
                raise ValueError("Missing or unexpected form fields.")
            record = make_review(source.model_dump(mode="json"), values["reviewer"],
                                 decisions, values["notes"])
        return Response(dump_review(record), media_type="application/json", headers={
            "Content-Disposition": 'attachment; filename="label-assay-review.json"',
            "Cache-Control": "no-store",
        })
    except (ValueError, RecursionError):
        return page(request, source=source, values=values, status=422,
                    error="Check the reviewer reference, decisions and note lengths. "
                    "Use the listed choices; reload the saved report if its contents changed.")

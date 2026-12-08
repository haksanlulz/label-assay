"""A reviewer goes from a result to a review record without saving and
re-uploading the report, and can reopen a saved record to finish it."""
import html
import json
import re

import pytest
from fastapi.testclient import TestClient

from label_assay.domain.review import dump_review, load_review, make_review
from label_assay.web.app import app


@pytest.fixture
def client():
    return TestClient(app)  # no lifespan/model warmup


@pytest.fixture
def source():
    return {"filename": "sample.png", "checked_at": "2026-12-07T10:00:00+00:00", "app_version": "0.3.0",
            "report": {"verdict": "needs_review", "rulebook_version": "fixture-v1", "findings": [
                {"rule_id": "warning", "title": "Warning", "citation": "27 CFR 16.21",
                 "verdict": "needs_review", "detail": "Scan did not confirm.", "diff": []},
                {"rule_id": "brand", "title": "Brand", "citation": "27 CFR 5.64",
                 "verdict": "pass", "detail": "Matches.", "diff": []},
            ]}}


def export_of(source):
    return {"schema_version": 1, "app_version": source["app_version"],
            "items": [{"status": "done", "filename": source["filename"],
                       "checked_at": source["checked_at"], "report": source["report"]}]}


def _hidden(page: str, name: str) -> str:
    match = re.search(rf'name="{name}" value="([^"]*)"', page)
    assert match, f"no hidden {name} field"
    return html.unescape(match.group(1))


# --- start a review straight from a result -------------------------------------


def test_a_saved_report_opens_for_review_without_a_file_upload(client, source):
    page = client.post("/review/start", data={"report_json": json.dumps(export_of(source))})
    assert page.status_code == 200
    assert "Download review record" in page.text
    carried = json.loads(_hidden(page.text, "source_json"))
    assert carried["filename"] == "sample.png"
    assert carried["app_version"] == "0.3.0"
    assert [f["rule_id"] for f in carried["report"]["findings"]] == ["warning", "brand"]


@pytest.mark.parametrize("body", [{"report_json": "not json"}, {"report_json": "{}"}, {}])
def test_a_bad_start_request_explains_itself(client, body):
    page = client.post("/review/start", data=body)
    assert page.status_code == 422
    assert 'role="alert"' in page.text


def test_an_oversized_start_request_is_refused(client):
    page = client.post("/review/start", data={"report_json": "x" * (5 * 1024 * 1024 + 10)})
    assert page.status_code in (413, 422)


def test_the_result_page_review_button_opens_its_own_report(client):
    """The page's hidden field must survive HTML attribute parsing: the form
    posts what a browser reads out of the attribute, not the template source."""
    from label_assay.domain.models import Finding, LabelReport, Verdict
    from label_assay.web import batch

    job = batch.create_job(["one.png"])
    try:
        item = job.items[0]
        item.status, item.verdict, item.detail = "done", "fail", "Differs."
        item.checked_at = "2026-12-07T00:00:00+00:00"
        item.report = LabelReport(verdict="fail", rulebook_version="fixture-v1", findings=[
            Finding(rule_id="sample", title='Quote " and <tag>', citation="27 CFR 16.21",
                    verdict=Verdict.FAIL, detail="Differs.")])
        result = client.get(f"/batch/{job.id}/items/0")
        assert result.status_code == 200
        assert 'action="/review/start"' in result.text
        posted = _hidden(result.text, "report_json")
        page = client.post("/review/start", data={"report_json": posted})
        assert page.status_code == 200, page.text[:500]
        assert "Download review record" in page.text
        assert json.loads(_hidden(page.text, "source_json"))["report"]["findings"][0]["title"] == 'Quote " and <tag>'
    finally:
        batch._JOBS.pop(job.id, None)


# --- reopen a saved record ------------------------------------------------------


def test_a_saved_record_reopens_with_its_decisions(client, source):
    record = make_review(source, "R. Reviewer",
                         [{"rule_id": "warning", "choice": "pending", "note": "check artwork"},
                          {"rule_id": "brand", "choice": "agree", "note": ""}], "half done")
    page = client.post("/review/load", files={"report_file": ("review.json", dump_review(record))},
                       data={"report_index": "0"})
    assert page.status_code == 200
    assert 'value="R. Reviewer"' in page.text
    assert "half done" in page.text and "check artwork" in page.text
    assert re.search(r'<option value="agree" selected>', page.text)
    assert "1 of 2 findings still pending" in page.text
    # Finishing it exports a complete record over the same report.
    form = {"source_json": _hidden(page.text, "source_json"), "reviewer": "R. Reviewer", "notes": "done",
            "decision_0": "request_correction", "note_0": "check artwork", "decision_1": "agree", "note_1": ""}
    finished = load_review(client.post("/review/export", data=form).content)
    assert finished.complete
    assert finished.report_sha256 == record.report_sha256


def test_the_file_picker_accepts_the_review_record_kind_it_will_be_given(client, source):
    # The picker's script validates the chosen file before the form is sent. It
    # must accept the "kind" an exported review record carries, or the browser
    # refuses to submit a record the server would reopen.
    from pathlib import Path

    record = json.loads(dump_review(make_review(
        source, "R. Reviewer", [{"rule_id": "warning", "choice": "pending", "note": ""},
                                {"rule_id": "brand", "choice": "agree", "note": ""}], "")))
    page = client.get("/review")
    accepted = re.search(r'data-accept-review="([^"]+)"', page.text)
    assert accepted and accepted.group(1) == record["kind"]
    script = (Path(__file__).parents[1] / "src/label_assay/web/static/reports.js").read_text(encoding="utf-8")
    assert f'REVIEW_KIND = "{record["kind"]}"' in script


def test_a_tampered_record_is_not_reopened(client, source):
    data = make_review(source, "Reviewer", [{"rule_id": "warning", "choice": "agree", "note": ""},
                                            {"rule_id": "brand", "choice": "agree", "note": ""}],
                       "").model_dump(mode="json")
    data["source_report"]["report"]["findings"][0]["verdict"] = "pass"
    page = client.post("/review/load", files={"report_file": ("review.json", json.dumps(data))},
                       data={"report_index": "0"})
    assert page.status_code == 422
    assert 'role="alert"' in page.text

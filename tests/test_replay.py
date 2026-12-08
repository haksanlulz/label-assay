"""Replay mode: a public demo that runs OCR and the rules for real, replays the
reader's recorded output for a fixed set of sample labels, takes no uploads,
and never builds a client for the paid reader."""
import json

import pytest
from fastapi.testclient import TestClient

from fixture_corpus import application_for, corpus_specs, fixture_path, perfect_extraction
from label_assay.extract.base import Extraction
from label_assay.extract.images import downscale_for_vision
from label_assay.extract.replay import (
    RecordingExtractor, ReplayPackError, Sample, load_pack, replay_key, write_pack,
)


def _specs():
    wanted, out = {"compliant", "warning_title_case", "brand_mismatch"}, []
    for spec in corpus_specs():
        if spec.defect in wanted:
            out.append(spec)
            wanted.discard(spec.defect)
    assert not wanted
    return out


@pytest.fixture
def pack(tmp_path):
    samples = []
    for number, spec in enumerate(_specs()):
        image = fixture_path(spec).read_bytes()
        samples.append(Sample(
            id=f"sample-{number}", title=f"{spec.defect} label", note="", image=image,
            application=application_for(spec), extraction=perfect_extraction(spec)))
    out = tmp_path / "pack"
    write_pack(out, samples, source="the generator's ground truth")
    return out


@pytest.fixture
def replay_client(pack, monkeypatch):
    monkeypatch.setenv("REPLAY_DIR", str(pack))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-key")

    def refuse(*_args, **_kwargs):
        raise AssertionError("replay mode built a reader client")

    monkeypatch.setattr("label_assay.web.service.HaikuExtractor", refuse)
    from label_assay.web.app import app

    return TestClient(app)


# --- the pack ------------------------------------------------------------------


def test_a_pack_round_trips(pack):
    loaded = load_pack(pack)
    assert [s.id for s in loaded.samples] == ["sample-0", "sample-1", "sample-2"]
    assert loaded.source == "the generator's ground truth"
    first = loaded.samples[0]
    replayed = loaded.extractor().extract(downscale_for_vision(first.image))
    assert replayed == first.extraction


def test_a_pack_missing_an_extraction_is_refused(pack):
    manifest = json.loads((pack / "samples.json").read_text(encoding="utf-8"))
    key = manifest["samples"][0]["key"]
    (pack / "extractions" / f"{key}.json").unlink()
    with pytest.raises(ReplayPackError):
        load_pack(pack)


def test_an_image_whose_pixels_changed_is_refused(pack):
    manifest = json.loads((pack / "samples.json").read_text(encoding="utf-8"))
    other = (pack / manifest["samples"][1]["image"]).read_bytes()
    (pack / manifest["samples"][0]["image"]).write_bytes(other)
    with pytest.raises(ReplayPackError):
        load_pack(pack)


def test_recording_and_replay_use_the_same_key(tmp_path):
    spec = _specs()[0]
    image = fixture_path(spec).read_bytes()
    vision = downscale_for_vision(image)

    class Inner:
        def extract(self, _image: bytes) -> Extraction:
            return perfect_extraction(spec)

    RecordingExtractor(Inner(), tmp_path).extract(vision)
    stored = tmp_path / f"{replay_key(image)}.json"
    assert stored.exists()
    assert Extraction.model_validate_json(stored.read_text(encoding="utf-8")) == perfect_extraction(spec)


# --- the app in replay mode ------------------------------------------------------


def test_the_front_page_is_a_gallery_without_an_upload(replay_client):
    page = replay_client.get("/")
    assert page.status_code == 200
    assert 'type="file"' not in page.text
    assert "compliant label" in page.text and "brand_mismatch label" in page.text
    assert 'action="/check/sample"' in page.text
    assert "the generator&#39;s ground truth" in page.text or "the generator's ground truth" in page.text


@pytest.mark.parametrize("method,path", [
    ("post", "/check"), ("get", "/batch"), ("post", "/batch"), ("post", "/compare"), ("post", "/review/load"),
])
def test_uploads_are_refused(replay_client, method, path):
    upload = {"files": {"image": ("x.png", b"\x89PNG")}} if method == "post" else {}
    response = getattr(replay_client, method)(path, **upload)
    assert response.status_code == 403
    assert "demo" in response.text.lower()


def test_a_sample_is_checked_with_live_ocr_and_the_replayed_reader(replay_client):
    page = replay_client.post("/check/sample", data={"sample_id": "sample-0"})
    assert page.status_code == 200, page.text[:400]
    assert "replayed" in page.text.lower()
    assert "Findings" in page.text


def test_a_sample_whose_reading_is_unavailable_gets_the_clean_503_page(replay_client, monkeypatch):
    from label_assay.web.service import ExtractionUnavailable

    def unavailable(*_args, **_kwargs):
        raise ExtractionUnavailable("The label reader is unavailable right now.")

    monkeypatch.setattr("label_assay.web.app.check_label", unavailable)
    page = replay_client.post("/check/sample", data={"sample_id": "sample-0"})
    assert page.status_code == 503
    assert "The label reader is unavailable right now." in page.text


def test_an_unknown_sample_is_not_found(replay_client):
    assert replay_client.post("/check/sample", data={"sample_id": "../samples.json"}).status_code == 404


def test_sample_images_are_served_by_id_only(replay_client):
    assert replay_client.get("/replay/samples/sample-0").status_code == 200
    assert replay_client.get("/replay/samples/sample-0").headers["content-type"] == "image/png"
    assert replay_client.get("/replay/samples/..%2Fsamples.json").status_code == 404


def test_health_says_replay(replay_client):
    body = replay_client.get("/health").json()
    assert body["mode"] == "replay"
    assert body["ai_reader"] == "replayed"
    assert body["status"] == "ok"


def test_outside_replay_mode_the_sample_routes_do_not_exist(monkeypatch):
    monkeypatch.delenv("REPLAY_DIR", raising=False)
    from label_assay.web.app import app

    client = TestClient(app)
    assert client.post("/check/sample", data={"sample_id": "sample-0"}).status_code == 404
    assert client.get("/replay/samples/sample-0").status_code == 404
    assert client.get("/health").json()["mode"] == "live"


def test_the_demo_does_not_link_to_upload_pages(replay_client):
    for page in (replay_client.get("/"), replay_client.post("/check/sample", data={"sample_id": "sample-0"})):
        assert 'href="/compare"' not in page.text
        assert 'href="/review"' not in page.text
    assert "you uploaded" not in replay_client.post("/check/sample", data={"sample_id": "sample-0"}).text


def test_the_verdict_is_the_only_alert_on_a_sample_result(replay_client):
    """verify_deploy.py reads the verdict from the first alert block."""
    page = replay_client.post("/check/sample", data={"sample_id": "sample-0"}).text
    assert page.count('class="alert alert--') == 1

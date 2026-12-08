"""The OpenAI reader sits behind the same port as Claude Haiku, is blind the
same way, and counts what it spends from the usage the API reports."""
import base64
import json
import threading

import httpx
import pytest

from label_assay.extract.base import Extraction
from label_assay.extract.openai_reader import OpenAIExtractor, cost_usd
from label_assay.extract.prompt import READER_PROMPT
from label_assay.extract.spend import SpendCap, SpendCapReached

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _field(text):
    return {"verbatim": text, "found": text is not None, "value": text}


ANSWER = {"brand_name": _field("Old Tom"), "class_type": _field("Gin"), "alcohol_content": _field("40% ALC/VOL"),
          "net_contents": _field("750 mL"),
          "government_warning": {"verbatim": "GOVERNMENT WARNING: ...", "found": True, "value": None}}
USAGE = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 200},
         "output_tokens": 3000, "output_tokens_details": {"reasoning_tokens": 2500}, "total_tokens": 4000}


def _response(status="completed", text=None, usage=USAGE, **extra):
    body = {"id": "resp_1", "status": status, "usage": usage, "output": [
        {"type": "reasoning", "summary": []},
        {"type": "message", "content": [{"type": "output_text", "text": json.dumps(ANSWER) if text is None else text}]},
    ], **extra}
    return httpx.Response(200, json=body)


def _reader(handler, **kwargs):
    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1")
    return OpenAIExtractor(api_key="sk-test", model="gpt-6.2-sol", effort="max", client=client, **kwargs)


def test_the_request_is_blind_and_asks_for_the_schema():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return _response()

    assert _reader(handler).extract(PNG) == Extraction.model_validate(ANSWER)
    body = seen["body"]
    assert body["model"] == "gpt-6.2-sol"
    assert body["reasoning"] == {"effort": "max"}
    assert body["text"]["format"]["type"] == "json_schema" and body["text"]["format"]["strict"] is True
    content = body["input"][0]["content"]
    assert [part["type"] for part in content] == ["input_image", "input_text"]
    assert content[0]["image_url"] == "data:image/png;base64," + base64.b64encode(PNG).decode()
    # The same constant prompt as the Claude reader; nothing else goes in.
    assert content[1]["text"] == READER_PROMPT
    assert body.get("store") is False
    assert seen["auth"] == "Bearer sk-test"


def test_the_schema_is_strict_and_covers_every_field():
    seen = {}

    def handler(request):
        seen["schema"] = json.loads(request.content)["text"]["format"]["schema"]
        return _response()

    _reader(handler).extract(PNG)
    schema = seen["schema"]
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(Extraction.model_fields)
    for field in schema["properties"].values():
        assert field["additionalProperties"] is False
        assert set(field["required"]) == {"verbatim", "found", "value"}


@pytest.mark.parametrize("status", ["incomplete", "failed", "cancelled"])
def test_an_unfinished_reply_is_an_error_not_a_transcript(status):
    with pytest.raises(RuntimeError, match=status):
        _reader(lambda r: _response(status=status, incomplete_details={"reason": "max_output_tokens"})).extract(PNG)


def test_a_reply_that_is_not_the_schema_is_an_error_without_its_text():
    with pytest.raises(RuntimeError) as caught:
        _reader(lambda r: _response(text='{"brand_name": "secret label words"}')).extract(PNG)
    assert "secret label words" not in str(caught.value)


def test_an_http_error_is_raised():
    with pytest.raises(httpx.HTTPStatusError):
        _reader(lambda r: httpx.Response(400, json={"error": {"message": "bad"}})).extract(PNG)


def test_cost_comes_from_the_reported_usage():
    # 800 fresh input at $2/M, 200 cached at $0.10/M, 3000 output (reasoning included) at $10/M.
    assert cost_usd("gpt-6.2-sol", USAGE) == pytest.approx((800 * 2.0 + 200 * 0.10 + 3000 * 10.0) / 1e6)


def test_an_unpriced_model_is_refused():
    with pytest.raises(KeyError):
        cost_usd("gpt-unknown", USAGE)


# --- the spend cap ----------------------------------------------------------------


def test_the_cap_counts_real_cost_and_logs_each_call(tmp_path):
    log = tmp_path / "usage.jsonl"
    cap = SpendCap(cap_usd=1.0, log_path=log)
    reader = _reader(lambda r: _response(), spend=cap)
    reader.extract(PNG)
    reader.extract(PNG)
    one = cost_usd("gpt-6.2-sol", USAGE)
    assert cap.spent_usd == pytest.approx(2 * one)
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2 and lines[0]["reasoning_tokens"] == 2500
    assert lines[1]["total_usd"] == pytest.approx(2 * one)


def test_the_next_call_is_refused_when_it_would_pass_the_cap():
    one = cost_usd("gpt-6.2-sol", USAGE)
    calls = []

    def handler(request):
        calls.append(1)
        return _response()

    # Each call is reserved at 1000 input and 3000 output tokens, a shade over one.
    cap = SpendCap(cap_usd=2.5 * one)
    reader = _reader(handler, spend=cap, max_input_tokens=1000, max_output_tokens=3000)
    reader.extract(PNG)
    reader.extract(PNG)
    with pytest.raises(SpendCapReached):
        reader.extract(PNG)
    assert len(calls) == 2  # the refused call never reached the API


def test_concurrent_calls_reserve_before_they_spend():
    one = cost_usd("gpt-6.2-sol", USAGE)
    gate = threading.Event()

    def handler(request):
        gate.wait(5)
        return _response()

    # Each call is reserved at 1000 input and 3000 output tokens, a shade over one.
    cap = SpendCap(cap_usd=2.5 * one)
    reader = _reader(handler, spend=cap, max_input_tokens=1000, max_output_tokens=3000)
    results = []

    def run():
        try:
            reader.extract(PNG)
            results.append("ok")
        except SpendCapReached:
            results.append("refused")

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join()
    assert results.count("ok") == 2 and results.count("refused") == 2
    assert cap.spent_usd <= 2.5 * one


def test_a_call_that_fails_without_usage_is_charged_its_reservation():
    cap = SpendCap(cap_usd=1.0)
    with pytest.raises(httpx.HTTPStatusError):
        _reader(lambda r: httpx.Response(500, json={}), spend=cap, max_input_tokens=1000,
                max_output_tokens=3000).extract(PNG)
    assert cap.spent_usd == pytest.approx(cost_usd("gpt-6.2-sol", {"input_tokens": 1000, "output_tokens": 3000}))


def test_every_request_bounds_its_output():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return _response()

    _reader(handler, max_output_tokens=4321).extract(PNG)
    assert seen["body"]["max_output_tokens"] == 4321


def test_a_call_is_reserved_at_its_worst_case_cost_not_a_past_average():
    # The bound is the input allowance and the output limit at full price, so a
    # cap that holds one worst case but not two refuses the second call even
    # when the first came in cheap.
    worst = cost_usd("gpt-6.2-sol", {"input_tokens": 1000, "output_tokens": 3000})
    cap = SpendCap(cap_usd=1.5 * worst)
    cheap = {"input_tokens": 10, "output_tokens": 10}
    reader = _reader(lambda r: _response(usage=cheap), spend=cap, max_input_tokens=1000, max_output_tokens=3000)
    reader.extract(PNG)
    reader.extract(PNG)  # spent so far is tiny, so a whole worst case still fits
    assert cap.spent_usd < worst
    pricey = SpendCap(cap_usd=1.5 * worst)
    gate = threading.Event()

    def slow(request):
        gate.wait(5)
        return _response(usage=cheap)

    slow_reader = _reader(slow, spend=pricey, max_input_tokens=1000, max_output_tokens=3000)
    outcomes = []

    def run():
        try:
            slow_reader.extract(PNG)
            outcomes.append("ok")
        except SpendCapReached:
            outcomes.append("refused")

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["ok", "refused"]


def test_spend_never_passes_the_cap_when_calls_cost_up_to_their_reservation():
    # The probe that showed the old projection could be overrun: two calls
    # reserved at a low estimate each billed far more.
    cap = SpendCap(cap_usd=0.1)
    first = cap.reserve(0.05)
    second = cap.reserve(0.05)
    with pytest.raises(SpendCapReached):
        cap.reserve(0.05)
    cap.settle(first, 0.05)
    cap.settle(second, 0.05)
    assert cap.spent_usd <= 0.1


def test_a_call_that_cost_more_than_its_reservation_raises_later_reservations():
    cap = SpendCap(cap_usd=1.0)
    cap.settle(cap.reserve(0.05), 0.2)
    assert cap.reserve(0.05) == pytest.approx(0.2)


def test_a_usage_log_works_without_a_cap(tmp_path):
    log = tmp_path / "usage.jsonl"
    meter = SpendCap(cap_usd=None, log_path=log)
    reader = _reader(lambda r: _response(), spend=meter)
    for _ in range(3):
        reader.extract(PNG)
    assert len(log.read_text(encoding="utf-8").splitlines()) == 3


def test_a_usage_log_setting_alone_logs_paid_calls(tmp_path):
    from label_assay.config import Settings
    from label_assay.web import service

    service._EXTRACTORS.clear()
    service._METER = None
    log = tmp_path / "usage.jsonl"
    reader = service.default_extractor(Settings(reader="openai", openai_api_key="k", usage_log=str(log),
                                                spend_cap_usd=None, _env_file=None))
    assert reader._spend is not None
    service._EXTRACTORS.clear()
    service._METER = None


def test_a_cap_set_after_the_reader_was_cached_still_applies():
    from label_assay.config import Settings
    from label_assay.web import service

    service._EXTRACTORS.clear()
    service._METER = None
    uncapped = service.default_extractor(Settings(reader="openai", openai_api_key="k", _env_file=None))
    uncapped._spend.settle(uncapped._spend.reserve(0.01), 0.01)
    capped = service.default_extractor(Settings(reader="openai", openai_api_key="k", spend_cap_usd=0.05,
                                                _env_file=None))
    assert capped._spend is not None
    with pytest.raises(SpendCapReached):
        capped._spend.reserve(0.05)  # 0.01 already spent counts against the new cap
    service._EXTRACTORS.clear()
    service._METER = None


def test_concurrent_first_calls_share_one_reader(monkeypatch):
    from label_assay.config import Settings
    from label_assay.web import service

    service._EXTRACTORS.clear()
    service._METER = None
    barrier = threading.Barrier(2)

    class Slow:
        def __init__(self, **kwargs):
            # Unsynchronized, both threads meet here and each builds its own
            # reader with its own ledger. Synchronized, the second waits outside.
            try:
                barrier.wait(1)
            except threading.BrokenBarrierError:
                pass
            self._spend = kwargs.get("spend")

    monkeypatch.setattr(service, "OpenAIExtractor", Slow)
    settings = Settings(reader="openai", openai_api_key="k", spend_cap_usd=0.1, _env_file=None)
    built = []
    threads = [threading.Thread(target=lambda: built.append(service.default_extractor(settings))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert built[0] is built[1]
    service._EXTRACTORS.clear()
    service._METER = None


# --- selection --------------------------------------------------------------------


def test_the_reader_setting_selects_the_provider(monkeypatch):
    from label_assay.config import Settings
    from label_assay.extract.haiku import HaikuExtractor
    from label_assay.web import service

    service._EXTRACTORS.clear()
    haiku = service.default_extractor(Settings(anthropic_api_key="k", _env_file=None))
    assert isinstance(haiku, HaikuExtractor)
    openai = service.default_extractor(Settings(reader="openai", openai_api_key="k", _env_file=None))
    assert isinstance(openai, OpenAIExtractor)
    service._EXTRACTORS.clear()


def test_the_openai_reader_without_a_key_is_unavailable():
    from label_assay.config import Settings
    from label_assay.web import service

    with pytest.raises(service.ExtractionUnavailable):
        service.default_extractor(Settings(reader="openai", openai_api_key=None, _env_file=None))


# --- warm-up and health follow the configured reader ------------------------------


def test_health_reports_the_configured_reader(monkeypatch):
    from fastapi.testclient import TestClient

    from label_assay.config import Settings
    from label_assay.web import app as webapp

    monkeypatch.setattr(webapp, "get_settings",
                        lambda: Settings(reader="openai", openai_api_key="k", anthropic_api_key=None, _env_file=None))
    body = TestClient(webapp.app).get("/health").json()
    assert body["ai_reader"] == "configured"
    assert body["reader"] == "openai" and body["reader_model"] == "gpt-6.2-sol"
    monkeypatch.setattr(webapp, "get_settings",
                        lambda: Settings(reader="openai", openai_api_key=None, anthropic_api_key="k", _env_file=None))
    assert TestClient(webapp.app).get("/health").json()["ai_reader"] == "not-configured"


def test_the_warm_up_can_be_switched_off(monkeypatch):
    from label_assay.config import Settings
    from label_assay.web import app as webapp

    calls = []
    monkeypatch.setattr(webapp, "check_label", lambda *a, **k: calls.append(1))
    monkeypatch.setattr(webapp, "get_settings",
                        lambda: Settings(reader="openai", openai_api_key="k", anthropic_api_key="k",
                                         warm_reader=False, _env_file=None))
    webapp._warm_reader()
    assert calls == []

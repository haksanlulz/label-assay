"""verify_deploy.py against a replay-mode demo: a replayed reader is expected,
uploads must be refused, and the compliant samples must come out compliant."""
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

import verify_deploy  # noqa: E402

_HEALTHY = {"status": "ok", "ocr": "ready", "rulebook_version": "v1"}


def test_a_replay_demo_needs_no_configured_reader() -> None:
    assert verify_deploy.health_problems({**_HEALTHY, "mode": "replay", "ai_reader": "replayed"}, "v1") == []


def test_a_replay_demo_that_claims_a_live_reader_is_wrong() -> None:
    problems = verify_deploy.health_problems({**_HEALTHY, "mode": "replay", "ai_reader": "configured"}, "v1")
    assert any("replayed" in p for p in problems)


def test_a_live_instance_still_needs_a_configured_reader() -> None:
    assert verify_deploy.health_problems({**_HEALTHY, "mode": "live", "ai_reader": "configured"}, "v1") == []
    assert verify_deploy.health_problems({**_HEALTHY, "ai_reader": "not-configured"}, "v1") != []


def test_an_upload_the_demo_accepts_is_a_problem() -> None:
    assert verify_deploy.upload_refusal_problems(403) == []
    assert verify_deploy.upload_refusal_problems(200) != []
    assert verify_deploy.upload_refusal_problems(503) != []


def test_the_compliant_samples_are_the_ones_probed() -> None:
    pack = Path(__file__).resolve().parents[1] / "demo" / "replay"
    probes = verify_deploy.compliant_samples(pack)
    assert probes, "the committed demo pack has no compliant sample"
    assert all(title.startswith("Compliant") for _id, title, _beverage in probes)

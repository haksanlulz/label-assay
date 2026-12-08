"""Score the generated corpus with the vision reader replaced by ground truth.

Each label goes through the real check path (``web.service.check_label``): the
local OCR read, the second look at lines it left unconfirmed, the bold
measurement, the rules engine and the legibility gate. Only the model step is
replaced, by a reader that answers with exactly what the generator painted. No
API call is made and nothing is spent.

What this isolates: every hold or false verdict it reports comes from the scan
side or the rules, never from a misreading model. It is the way to measure a
change to OCR, the gate or the bold check on the same 100 labels before and
after, without a paid run. It says nothing about the vision reader's accuracy;
`tools/score_batch.py` against a running instance measures the whole path.

Exits non-zero on any false pass or false fail.

Run:  uv run python tools/make_test_labels.py --seed 20261110 --count 100 --out /tmp/corpus
      uv run python tools/score_perfect_reader.py --corpus /tmp/corpus --seed 20261110 --count 100
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import make_test_labels as gen  # noqa: E402
from fixture_corpus import application_for, perfect_extractor  # noqa: E402

from label_assay.web.service import check_label  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--corpus", type=Path, required=True, help="folder make_test_labels.py wrote")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--out", type=Path, help="optional JSON file for the per-label rows")
    args = parser.parse_args()

    manifest = {row["filename"]: row for row in csv.DictReader((args.corpus / "manifest.csv").open(encoding="utf-8"))}
    tally: Counter[tuple[str, str]] = Counter()
    rows = []
    wrong = 0
    for spec in gen.build_corpus(args.seed, args.count):
        image = (args.corpus / spec.filename).read_bytes()
        result = check_label(image, application_for(spec), extractor=perfect_extractor(spec, image),
                             log_context="perfect-reader")
        verdict = result.report.verdict.value
        expected = manifest[spec.filename]["expected_verdict"]
        group = "compliant" if expected == "pass" else "defective"
        tally[(group, verdict)] += 1
        false = (group == "defective" and verdict == "pass") or (group == "compliant" and verdict == "fail")
        wrong += false
        held = [f.rule_id for f in result.report.findings if f.verdict.value == "needs_review"]
        rows.append({"filename": spec.filename, "defect": spec.defect, "expected_verdict": expected,
                     "verdict": verdict, "held_rules": held})
        mark = "  FALSE" if false else ("  held" if verdict == "needs_review" else "")
        print(f"{spec.filename} {spec.defect:24s} expected={expected:12s} got={verdict}{mark}")

    print()
    for group in ("compliant", "defective"):
        counts = {v: tally[(group, v)] for v in ("pass", "needs_review", "fail")}
        print(f"{group}: {counts}")
    print(f"false verdicts: {wrong}")
    if args.out:
        args.out.write_text(json.dumps({"seed": args.seed, "count": args.count, "labels": rows}, indent=2),
                            encoding="utf-8")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())

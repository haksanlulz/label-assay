"""Build the replay pack the public demo serves (see extract/replay.py).

Picks labels from a generated corpus and stores, for each, the image, the
application filed for it, and the reader's output. The reader's output comes
from one of two places, and the pack says which on every page it serves:

    --recorded DIR   a real reader run recorded with RECORD_DIR set (the honest
                     demo: the transcription a real model made of that image)
    (no --recorded)  the generator's ground truth, i.e. a perfect reader; only
                     for building and testing the demo before a recorded run

Run:  uv run python tools/make_test_labels.py --seed 20261110 --count 100 --out /tmp/corpus
      uv run python tools/build_replay_pack.py --corpus /tmp/corpus --seed 20261110 --count 100 \\
          --out demo/replay [--recorded /tmp/record --source "a recorded run of ... on 2026-12-08"]
"""

from __future__ import annotations

import argparse
import csv
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))

import make_test_labels as gen  # noqa: E402
from fixture_corpus import application_for, perfect_extraction  # noqa: E402

from label_assay.extract.base import Extraction  # noqa: E402
from label_assay.extract.replay import Sample, load_pack, replay_key, write_pack  # noqa: E402

# One sample of each kind of label the corpus holds, in the order the gallery
# shows them. Every pick checked to its expected verdict on the perfect-reader
# run of 2026-12-07 (docs/evaluation/perfect-reader-2026-12-07/).
DEFAULT_PICKS = (
    "label_002.png", "label_090.png", "label_000.png", "label_020.png", "label_010.png",
    "label_005.png", "label_017.png", "label_012.png", "label_001.png",
)

_TITLES = {
    "compliant": "Compliant {class_type}",
    "proof_mismatch": "{class_type}: proof does not match the alcohol content",
    "warning_altered_text": "{class_type}: health warning wording altered",
    "warning_not_bold": "{class_type}: warning heading not in bold",
    "warning_title_case": "{class_type}: warning heading not in capitals",
    "warning_missing": "{class_type}: no health warning found",
    "brand_mismatch": "{class_type}: brand differs from the application",
    "warning_body_caps": "{class_type}: warning printed all in capitals",
}
_EXPECTED = {"pass": "compliant", "fail": "needs correction", "needs_review": "needs review"}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pick", nargs="*", default=list(DEFAULT_PICKS))
    parser.add_argument("--recorded", type=Path, help="folder a RECORD_DIR run wrote")
    parser.add_argument("--source", help="where the reader output came from, as a visitor should read it")
    args = parser.parse_args()
    if args.recorded and not args.source:
        parser.error("--recorded needs --source, the words the demo shows for where the transcriptions came from")
    source = args.source or "the generator's ground truth (a perfect reader), not a recorded model run"

    specs = {spec.filename: spec for spec in gen.build_corpus(args.seed, args.count)}
    manifest = {row["filename"]: row for row in csv.DictReader((args.corpus / "manifest.csv").open(encoding="utf-8"))}
    samples = []
    for number, filename in enumerate(args.pick):
        spec = specs[filename]
        image = (args.corpus / filename).read_bytes()
        if args.recorded:
            stored = args.recorded / f"{replay_key(image)}.json"
            if not stored.exists():
                print(f"{filename}: no recorded reader output ({stored.name})", file=sys.stderr)
                return 1
            extraction = Extraction.model_validate_json(stored.read_text(encoding="utf-8"))
        else:
            extraction = perfect_extraction(spec)
        expected = _EXPECTED[manifest[filename]["expected_verdict"]]
        samples.append(Sample(
            id=f"sample-{number + 1:02d}",
            title=_TITLES[spec.defect].format(class_type=spec.class_type),
            note=f"Generated test label ({filename}). Built to come out {expected}.",
            image=image, application=application_for(spec), extraction=extraction))

    if args.out.exists():
        shutil.rmtree(args.out)
    write_pack(args.out, samples, source=source)
    pack = load_pack(args.out)  # the server's own check, before anything ships
    for sample in pack.samples:
        print(f"{sample.id}  {sample.title}")
    print(f"{len(pack.samples)} samples; reader output: {pack.source}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

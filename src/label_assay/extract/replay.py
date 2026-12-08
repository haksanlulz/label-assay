"""Replay packs: a fixed set of sample labels with the reader's output recorded.

A pack is a folder:

    samples.json         {"source": ..., "samples": [{id, title, note, image, key, application}]}
    images/<id>.png      the label as a visitor sees it
    extractions/<key>.json   the reader's output for that label

``key`` is ``replay_key(image)``: the content address (``extract/fixture.py``)
of the copy the reader is actually handed, which is the re-encoded vision copy,
not the file. ``RecordingExtractor`` stores what a real reader returned under
the key of the bytes it received, so a recording made during a real run and a
pack built here address the same entry.

The demo runs the local OCR, the second look, the bold check and the rules on
the real image; only the reader step is replayed. Loading a pack checks every
image against its key, so a picture swapped after recording cannot be judged
against another label's transcription.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from label_assay.domain.models import Application
from label_assay.extract.base import Extraction
from label_assay.extract.fixture import FixtureExtractor, fixture_key
from label_assay.extract.images import downscale_for_vision

_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class ReplayPackError(ValueError):
    """The pack is incomplete or does not match its own images."""


def replay_key(image: bytes) -> str:
    """The key the reader's output for ``image`` is stored under."""
    return fixture_key(downscale_for_vision(image))


@dataclass(frozen=True)
class Sample:
    id: str
    title: str
    note: str
    image: bytes
    application: Application
    extraction: Extraction


@dataclass(frozen=True)
class ReplayPack:
    source: str
    samples: tuple[Sample, ...]

    def sample(self, sample_id: str) -> Sample | None:
        return next((s for s in self.samples if s.id == sample_id), None)

    def extractor(self) -> FixtureExtractor:
        return FixtureExtractor({replay_key(s.image): s.extraction for s in self.samples})


def write_pack(out: Path, samples: list[Sample], *, source: str) -> None:
    """Write a pack. ``source`` says where the extractions came from, in words
    a visitor reads ("a recorded run of the Claude Haiku reader on ...")."""
    (out / "images").mkdir(parents=True, exist_ok=True)
    (out / "extractions").mkdir(exist_ok=True)
    rows = []
    for sample in samples:
        if not _ID.match(sample.id):
            raise ReplayPackError(f"sample id {sample.id!r} is not a short lower-case slug")
        key = replay_key(sample.image)
        (out / "images" / f"{sample.id}.png").write_bytes(sample.image)
        (out / "extractions" / f"{key}.json").write_text(
            sample.extraction.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
        rows.append({"id": sample.id, "title": sample.title, "note": sample.note,
                     "image": f"images/{sample.id}.png", "key": key,
                     "application": sample.application.model_dump(mode="json")})
    (out / "samples.json").write_text(
        json.dumps({"source": source, "samples": rows}, indent=2) + "\n", encoding="utf-8", newline="\n")


def load_pack(folder: Path) -> ReplayPack:
    try:
        manifest = json.loads((folder / "samples.json").read_text(encoding="utf-8"))
        samples = []
        for row in manifest["samples"]:
            if not _ID.match(row["id"]) or row["image"] != f"images/{row['id']}.png":
                raise ReplayPackError(f"sample {row['id']!r} has an unexpected id or image path")
            image = (folder / row["image"]).read_bytes()
            if replay_key(image) != row["key"]:
                raise ReplayPackError(f"sample {row['id']!r}: the image does not match its recorded key")
            extraction = Extraction.model_validate_json(
                (folder / "extractions" / f"{row['key']}.json").read_text(encoding="utf-8"))
            samples.append(Sample(id=row["id"], title=row["title"], note=row.get("note", ""), image=image,
                                  application=Application.model_validate(row["application"]),
                                  extraction=extraction))
        if not samples:
            raise ReplayPackError("the pack has no samples")
        if len({s.id for s in samples}) != len(samples):
            raise ReplayPackError("sample ids repeat")
        return ReplayPack(source=str(manifest["source"]), samples=tuple(samples))
    except ReplayPackError:
        raise
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ReplayPackError(f"replay pack at {folder} could not be read: {exc}") from exc


class RecordingExtractor:
    """Wraps a real reader and keeps a copy of each answer under the key of the
    bytes it was handed, for building a replay pack from a real run."""

    def __init__(self, inner, folder: Path) -> None:
        self._inner = inner
        self._folder = Path(folder)
        self._folder.mkdir(parents=True, exist_ok=True)

    def extract(self, image: bytes) -> Extraction:
        extraction = self._inner.extract(image)
        (self._folder / f"{fixture_key(image)}.json").write_text(
            extraction.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
        return extraction

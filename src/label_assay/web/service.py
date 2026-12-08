"""Application service — ties extraction and verification together for the web
shell, and turns infrastructure failures into a clean, user-facing signal
instead of a stack trace.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from typing import NamedTuple

from rapidfuzz import fuzz

from label_assay.config import Settings
from label_assay.domain.models import Application, LabelReport
from label_assay.extract.base import Extraction, ExtractorPort
from label_assay.extract.haiku import HaikuExtractor
from label_assay.extract.openai_reader import OpenAIExtractor
from label_assay.extract.spend import SpendCap
from label_assay.extract.images import (
    RIGHT_ANGLE_TRANSPOSES,
    ImageTooLarge,
    downscale_for_vision,
    transpose_image,
)
from label_assay.extract.ocr import OcrLine, read_lines, reread_boxes
from label_assay.extract.replay import RecordingExtractor, ReplayPack, load_pack
from label_assay.rulebook.loader import Rulebook, load_rulebook
from label_assay.text.normalize import squash
from label_assay.verify.confidence import corroborates_exactly, ocr_is_alive, unconfirmed_fields
from label_assay.verify.engine import verify
from label_assay.web.budget import BudgetExhausted, DailyBudget

logger = logging.getLogger(__name__)


class ExtractionUnavailable(Exception):
    """The label could not be read (no key configured, the reader failed, or the
    day's spend limit is reached). The message is safe to show a user."""


class CheckResult(NamedTuple):
    """One check's verdict report together with the extraction it was judged
    from and the image bytes the readers actually saw — rotated, when the
    operator said the upload was. The result page shows the reviewer what the
    reader returned and echoes exactly the raster that was judged; carrying
    the extraction here keeps extractor types out of the domain report."""

    report: LabelReport
    extraction: Extraction
    image: bytes


# One extractor per (key, model): the SDK client owns an httpx connection pool,
# and building a fresh one per request pays a new TCP+TLS handshake against the
# 5-second target. The batch path already reuses one; this makes the single path
# match.
_EXTRACTORS: dict[tuple, ExtractorPort] = {}
# Lookup and build happen under one lock, so two first requests (or a request
# racing the startup warm-up) share one reader and one ledger.
_EXTRACTORS_LOCK = threading.Lock()
# One spend meter for the whole process, shared by every paid reader. Its cap
# and log follow the current settings; what it has counted is never reset.
_METER: SpendCap | None = None


def _process_meter(settings: Settings) -> SpendCap:
    global _METER
    log_path = Path(settings.usage_log) if settings.usage_log else None
    if _METER is None:
        _METER = SpendCap(settings.spend_cap_usd, log_path=log_path)
    else:
        _METER.configure(settings.spend_cap_usd, log_path)
    return _METER


_PACKS: dict[str, ReplayPack] = {}


def replay_pack(settings: Settings) -> ReplayPack | None:
    """The demo's sample pack when the server runs in replay mode, else None.
    A pack that does not load is a deployment error and raises."""
    if not settings.replay_dir:
        return None
    pack = _PACKS.get(settings.replay_dir)
    if pack is None:
        pack = _PACKS[settings.replay_dir] = load_pack(Path(settings.replay_dir))
    return pack


def default_extractor(settings: Settings) -> ExtractorPort:
    # Replay mode is checked first and returns before a key is even looked at:
    # the demo must not be able to reach the paid reader, whatever else is set.
    pack = replay_pack(settings)
    if pack is not None:
        return pack.extractor()
    if settings.reader == "openai":
        if not settings.openai_api_key:
            raise ExtractionUnavailable("The label reader is not configured on this server.")
        key = ("openai", settings.openai_api_key, settings.openai_model, settings.openai_effort,
               settings.openai_max_output_tokens, settings.openai_max_input_tokens)
        with _EXTRACTORS_LOCK:
            meter = _process_meter(settings)
            extractor = _EXTRACTORS.get(key)
            if extractor is None:
                extractor = _EXTRACTORS[key] = OpenAIExtractor(
                    api_key=settings.openai_api_key, model=settings.openai_model,
                    effort=settings.openai_effort, spend=meter,
                    max_output_tokens=settings.openai_max_output_tokens,
                    max_input_tokens=settings.openai_max_input_tokens)
    else:
        if not settings.anthropic_api_key:
            raise ExtractionUnavailable("The label reader is not configured on this server.")
        key = (settings.anthropic_api_key, settings.haiku_model)
        with _EXTRACTORS_LOCK:
            extractor = _EXTRACTORS.get(key)
            if extractor is None:
                extractor = _EXTRACTORS[key] = HaikuExtractor(api_key=key[0], model=key[1])
    if settings.record_dir:
        return RecordingExtractor(extractor, Path(settings.record_dir))
    return extractor


# Retry rotations for labels that print the mandated warning sideways along an
# edge (two of the eleven real registry composites in tests/fixtures/cola do).
_ROTATION_RETRIES = (90, 180, 270)


def _mandated_warning(rulebook: Rulebook) -> str | None:
    """The statutory warning text, read from the rulebook — its single owner."""
    for rule in rulebook.rules:
        if rule.match.strategy == "verbatim" and rule.match.field == "government_warning":
            return rule.match.reference
    return None


def _recover_rotated_warning(
    image: bytes, lines: list[OcrLine], *, background: bool
) -> list[OcrLine]:
    """Bounded rotation retry: when the upright OCR read does not contain the
    mandated warning text, re-read the image rotated 90, 180, and 270 degrees,
    stopping at the first rotation whose read does contain it, and append that
    pass's lines — marked with their rotation — so corroboration sees them.

    The vision model reads rotated text natively, but the OCR channel does not,
    so without this the corroboration gate holds every sideways-warning label
    for review. The cost bound: at most three extra OCR passes, paid only when
    the warning was not found upright — a label whose warning reads upright
    pays nothing. The vision call is never retried. Callers opt in per check
    (``check_label(recover_rotation=True)``): the batch path does by default,
    because nobody is waiting on any one of its labels; the interactive path
    never does, because its latency target does not admit serial retry passes
    — there the operator states the rotation up front instead.

    This lives in the service layer, not in the OCR spine, for two reasons.
    The loop must sit outside the engine slot: each pass here is its own
    read_lines call, so it takes the engine lock and the bounded decode exactly
    like the first pass and no lock is held between passes — a loop inside the
    slot would hold the lock for up to four inferences and break the priority
    gate's guarantee that an interactive check waits behind at most one. And
    deciding whether warning text was found takes the rulebook's reference,
    which the generic OCR reader deliberately does not know.
    """
    reference = _mandated_warning(load_rulebook())
    if reference is None or corroborates_exactly(reference, lines):
        return lines
    for rotation in _ROTATION_RETRIES:
        rotated = read_lines(image, background=background, rotation=rotation)
        if corroborates_exactly(reference, rotated):
            # Upright lines first: geometry consumers take the first heading
            # line they find, and a box in the upright frame is the measurable
            # one. The rotated lines carry their rotation as the marker.
            return [*lines, *rotated]
    return lines


# --- a second look at lines the first read left unconfirmed -------------------
#
# The full-page scan loses text that is plainly printed: its detector drops a
# whole line of the warning now and then, and reads "(1)" as "(l)" or a zero as
# "o" from the tight crop it cuts. Every such label was held for a person. The
# strip reader (extract/ocr.reread_boxes) reads one line at a time, magnified,
# and answers only when two magnifications agree. Nothing here lowers a bar:
# the statement must still be in the scan character for character, and a field
# must still be corroborated; the second look only supplies a better read of
# pixels the first one already covered. It is paid for only when the first read
# left something unconfirmed.

_Rereader = Callable[..., list[OcrLine | None]]
_REREAD_MARGIN = 4            # pixels around a strip; the detector's own crop is too tight
_REREAD_CONFIDENCE = 0.80     # a strip read less sure than this is not used
_STATEMENT_LINE_MIN = 6       # shorter scan lines match any long text by accident
_STATEMENT_LINE_FLOOR = 80.0  # a scan line this close to a stretch of the statement belongs to it
_SAME_LINE_FLOOR = 85.0       # a second read must still be the line the first read saw
_FIELD_LINE_FLOOR = 60.0      # the scan line a short field was most likely read from
_LINE_PITCH = 1.3             # line pitch over line height, when no two detected lines are adjacent
_MAX_MISSING = 4              # more dropped lines than this between two found ones: not one block


def _rect(line: OcrLine) -> tuple[float, float, float, float]:
    xs = [x for x, _y in line.box or ()]
    ys = [y for _x, y in line.box or ()]
    return min(xs), min(ys), max(xs), max(ys)


def reread_statement(
    image: bytes, lines: list[OcrLine], reference: str, *, background: bool,
    reread: _Rereader | None = None,
) -> list[OcrLine]:
    """When the scan located the warning but does not contain it exactly, read
    the statement's lines again one strip at a time: each located line whose
    text is not a stretch of the statement, and each line-sized gap between two
    located lines, where the detector dropped one.

    All or nothing. The second read replaces the first only when every strip
    came back as a stretch of the statement and the assembled read then
    contains the statement exactly; otherwise the first read is returned
    untouched, so a held finding's note still describes one read. A line is
    only replaced by a strip that still resembles it, and a changed word on the
    label reads back changed, so this cannot turn an altered statement into a
    confirmed one.
    """
    if corroborates_exactly(reference, lines):
        return lines
    target = squash(reference)
    members = [
        index for index, line in enumerate(lines)
        if line.box and not line.rotation and len(squash(line.text)) >= _STATEMENT_LINE_MIN
        and fuzz.partial_ratio(squash(line.text), target) >= _STATEMENT_LINE_FLOOR
    ]
    if len(members) < 2:
        return lines
    rects = {index: _rect(lines[index]) for index in members}
    members.sort(key=lambda index: rects[index][1])
    line_height = median(rects[index][3] - rects[index][1] for index in members)
    left = min(rects[index][0] for index in members)
    right = max(rects[index][2] for index in members)
    pairs = list(zip(members, members[1:]))
    adjacent = [rects[b][1] - rects[a][1] for a, b in pairs if rects[b][1] - rects[a][3] < 0.6 * line_height]
    pitch = median(adjacent) if adjacent else _LINE_PITCH * line_height

    # (index of the line to replace or to insert after, is a gap, strip box)
    requests: list[tuple[int, bool, tuple[int, int, int, int]]] = []
    for index in members:
        if squash(lines[index].text) not in target:
            x0, y0, x1, y1 = rects[index]
            requests.append((index, False, (int(x0) - _REREAD_MARGIN, int(y0) - _REREAD_MARGIN,
                                            int(x1) + _REREAD_MARGIN, int(y1) + _REREAD_MARGIN)))
    for above, below in pairs:
        top, bottom = rects[above][3], rects[below][1]
        missing = round((rects[below][1] - rects[above][1]) / pitch) - 1
        if missing < 1 or bottom - top < 0.6 * line_height:
            continue
        if missing > _MAX_MISSING:
            return lines
        step = (bottom - top) / missing
        for nth in range(missing):
            # A dropped line can run past the right edge of the lines that were
            # found; to the left is another column's text on some layouts.
            requests.append((above, True, (int(left) - _REREAD_MARGIN, int(top + nth * step),
                                           int(right + 3 * line_height), int(top + (nth + 1) * step))))
    if not requests:
        return lines

    answers = (reread or reread_boxes)(image, [box for _index, _gap, box in requests], background=background)
    replaced = list(lines)
    inserted: dict[int, list[OcrLine]] = {}
    for (index, is_gap, _box), answer in zip(requests, answers):
        if answer is None or answer.confidence < _REREAD_CONFIDENCE:
            return lines
        piece = squash(answer.text)
        if len(piece) < _STATEMENT_LINE_MIN or piece not in target:
            return lines
        if is_gap:
            inserted.setdefault(index, []).append(answer)
        elif fuzz.ratio(squash(lines[index].text), piece) < _SAME_LINE_FLOOR:
            return lines
        else:
            # The first read's box stays: it is the tight one the typography
            # check measures.
            replaced[index] = dataclasses.replace(lines[index], text=answer.text, confidence=answer.confidence)
    out: list[OcrLine] = []
    for index, line in enumerate(replaced):
        out.append(line)
        out.extend(inserted.get(index, ()))
    return out if corroborates_exactly(reference, out) else lines


def reread_fields(
    image: bytes, lines: list[OcrLine], extraction: Extraction, *, background: bool,
    reread: _Rereader | None = None,
) -> list[OcrLine]:
    """For each short field the scan did not corroborate, read again the one
    scan line it most resembles, and keep the second read only if the field is
    corroborated with it. A second read that still disagrees with the reader
    changes nothing, and the finding stays held."""
    if not ocr_is_alive(lines):
        return lines
    pending = sorted(unconfirmed_fields(extraction, lines) - {"government_warning"})
    requests: list[tuple[str, int, tuple[int, int, int, int]]] = []
    for name in pending:
        field = getattr(extraction, name)
        quote = squash(field.verbatim or field.value or "")
        candidates = [
            (fuzz.ratio(quote, squash(line.text)), index) for index, line in enumerate(lines)
            if line.box and not line.rotation and len(squash(line.text)) >= 3
        ]
        if len(quote) < 3 or not candidates:
            continue
        score, index = max(candidates)
        if score < _FIELD_LINE_FLOOR:
            continue
        x0, y0, x1, y1 = _rect(lines[index])
        requests.append((name, index, (int(x0) - _REREAD_MARGIN, int(y0) - _REREAD_MARGIN,
                                       int(x1) + _REREAD_MARGIN, int(y1) + _REREAD_MARGIN)))
    if not requests:
        return lines
    answers = (reread or reread_boxes)(image, [box for _name, _index, box in requests], background=background)
    for (name, index, _box), answer in zip(requests, answers):
        if answer is None or answer.confidence < _REREAD_CONFIDENCE:
            continue
        if fuzz.ratio(squash(lines[index].text), squash(answer.text)) < _SAME_LINE_FLOOR:
            continue
        candidate = list(lines)
        candidate[index] = dataclasses.replace(lines[index], text=answer.text, confidence=answer.confidence)
        if name not in unconfirmed_fields(extraction, candidate):
            lines = candidate
    return lines


def _second_look(image: bytes, lines: list[OcrLine], extraction: Extraction, *, background: bool) -> list[OcrLine]:
    """Both second looks, never fatal: a strip read that fails leaves the first
    read standing, which is where the check was before it."""
    try:
        reference = _mandated_warning(load_rulebook())
        if reference and (extraction.government_warning.verbatim or "").strip():
            lines = reread_statement(image, lines, reference, background=background)
        return reread_fields(image, lines, extraction, background=background)
    except Exception:
        logger.exception("Second look at unconfirmed scan lines failed; keeping the first read")
        return lines


def check_label(
    image: bytes,
    application: Application,
    *,
    extractor: ExtractorPort,
    budget: DailyBudget | None = None,
    background: bool = False,
    rotation: int = 0,
    recover_rotation: bool = False,
    log_context: str = "check",
) -> CheckResult:
    # ``background=True`` marks a batch item: its OCR read yields to any pending
    # interactive check at the engine's priority gate (see extract/ocr.py).
    # ``log_context`` prefixes the completion timing line; the batch path passes
    # its job id + item index so the line is attributable without ever carrying
    # a filename or any label content.
    # ``rotation`` is the operator's statement of how the upload looks: the
    # clockwise right angle the label appears rotated by (0, 90, 180, or 270).
    # The raster is transposed once, losslessly, before anything reads it — an
    # image that looks rotated N degrees clockwise comes upright under the
    # N-degree counter-clockwise transpose, which is what the shared map
    # applies — so the vision copy, OCR, and the returned bytes all carry the
    # same corrected raster. ``recover_rotation`` opts in to the bounded
    # sideways-warning retry; the interactive path leaves it off because its
    # latency target is unconditional.
    if rotation and rotation not in RIGHT_ANGLE_TRANSPOSES:
        raise ValueError(f"rotation must be 0, 90, 180, or 270, not {rotation}")
    started = time.perf_counter()
    timings: dict[str, float] = {}
    # Reject undecodable or bomb-sized images before any money or CPU is spent.
    # The header alone carries the dimensions, so this costs microseconds. The
    # vision call then gets a bounded copy: the hosted API rejects images over
    # 8000 px on a side and downscales the rest server-side anyway, so sending a
    # registry-size composite full-size buys nothing and loses the tallest ones
    # entirely. OCR and the typography crops keep the original bytes — the
    # corroboration gate depends on reading the fine print.
    try:
        if rotation:
            image = transpose_image(image, rotation)
        vision_bytes = downscale_for_vision(image)
    except ImageTooLarge as exc:
        raise ExtractionUnavailable(
            "That image is too large to process. Upload a smaller scan of the label."
        ) from exc
    except Exception as exc:
        logger.exception("Image decode failed before extraction")
        raise ExtractionUnavailable("That file could not be read as an image.") from exc

    # Account for the paid call before making it, so a public instance cannot be
    # driven past its daily bound.
    if budget is not None:
        try:
            budget.reserve()
        except BudgetExhausted as exc:
            raise ExtractionUnavailable(str(exc)) from exc

    # The two reads share only the image bytes, so they run concurrently and a
    # check costs max(vision call, OCR) rather than the sum — the 5-second target
    # does not survive running them back to back. OCR stays on this thread (it is
    # already serialized under its own lock); the network-bound vision call gets
    # the worker. The readers fail for different reasons and are worth telling
    # apart, both for the person looking at the page and for whoever has to fix
    # the server.
    def _timed_extract() -> Extraction:
        t0 = time.perf_counter()
        extracted = extractor.extract(vision_bytes)
        timings["vision"] = time.perf_counter() - t0
        return extracted

    pool = ThreadPoolExecutor(max_workers=1)
    try:
        vision = pool.submit(_timed_extract)
        try:
            t0 = time.perf_counter()
            ocr_lines = read_lines(image, background=background)
            if recover_rotation:
                # At most three extra OCR passes, and only when the upright read
                # did not contain the mandated warning (see _recover_rotated_warning).
                ocr_lines = _recover_rotated_warning(image, ocr_lines, background=background)
            # The rotation retries are OCR passes, so they bill to the OCR phase.
            timings["ocr"] = time.perf_counter() - t0
        except Exception as exc:  # OCR engine failure is infrastructure, not a verdict
            logger.exception("OCR read failed")
            raise ExtractionUnavailable(
                "The label scanner could not run on this server. Try again later."
            ) from exc
        try:
            extraction = vision.result()
        except Exception as exc:  # network / API / decode — surface cleanly, never a 500
            logger.exception("Vision extraction failed")
            raise ExtractionUnavailable(
                "The AI label reader was unavailable. Try again."
            ) from exc
    finally:
        # wait=False so an OCR failure reports immediately instead of holding the
        # page for the vision call's timeout; the stray call finishes on its own.
        pool.shutdown(wait=False)

    t0 = time.perf_counter()
    ocr_lines = _second_look(image, ocr_lines, extraction, background=background)
    timings["ocr"] += time.perf_counter() - t0

    report = verify(extraction, application, load_rulebook(), image=image, ocr_lines=ocr_lines)
    # One INFO line per completed check, so a slow check is attributable to its
    # phase — the provider call's tail latency vs. the local CPU-bound OCR read.
    # Phase times only, plus the caller's context: never a filename or any label
    # content (log minimization).
    logger.info(
        "%s timed: vision=%.1fs ocr=%.1fs total=%.1fs",
        log_context,
        timings["vision"],
        timings["ocr"],
        time.perf_counter() - started,
    )
    return CheckResult(report=report, extraction=extraction, image=image)

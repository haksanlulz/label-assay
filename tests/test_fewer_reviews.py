"""Compliant labels that were held because the scan, not the label, fell short.

Measured on the 100 generated labels of seed 20261110 with a perfect reader:
15 of 50 compliant labels were held, every one on the scan side. Four kinds:

- the scan's detector dropped a whole line of the warning on a clean label;
- the scan read the enumerator "(1)" as "(l)" or "(I)", or a zero as "o";
- a proof printed straight after an abbreviation's period ("Vol.80") was not
  counted as a number;
- the heading's weight measured "borderline" because the heading was cut from
  the body at a character-count estimate that lands inside a bold heading.

The fixes add evidence or measure better. None lowers a bar: the statement
must still be in the scan character for character, and the bold threshold is
unchanged.
"""

from __future__ import annotations

import dataclasses
import io

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

import fixture_corpus
from label_assay.domain.models import Application, Verdict
from label_assay.extract.base import ExtractedField, Extraction
from label_assay.extract.ocr import OcrLine
from label_assay.match import bold
from label_assay.rulebook.loader import load_rulebook
from label_assay.verify.confidence import corroborates_exactly
from label_assay.verify.engine import verify
from label_assay.web import service
from synthetic_images import solid_png

REFERENCE = fixture_corpus.mandated_warning()
STATEMENT = (
    "GOVERNMENT WARNING: (1) According to the Surgeon General,",
    "women should not drink alcoholic beverages during pregnancy",
    "because of the risk of birth defects. (2) Consumption of alcoholic",
    "beverages impairs your ability to drive a car or operate machinery, and",
    "may cause health problems.",
)
PITCH, HEIGHT, LEFT, RIGHT, TOP = 34.0, 29.0, 44.0, 820.0, 491.0
IMAGE = solid_png(900, 700)


def _box(row: float, left: float = LEFT, right: float = RIGHT) -> tuple[tuple[float, float], ...]:
    y = TOP + PITCH * row
    return ((left, y), (right, y), (right, y + HEIGHT), (left, y + HEIGHT))


def _statement_lines(texts=STATEMENT, skip: tuple[int, ...] = ()) -> list[OcrLine]:
    return [OcrLine(text, 0.98, _box(row)) for row, text in enumerate(texts) if row not in skip]


def _label_lines(statement: list[OcrLine], alcohol: str = "40% Alc./Vol. (80 Proof)") -> list[OcrLine]:
    top = ((300.0, 100.0), (600.0, 100.0), (600.0, 130.0), (300.0, 130.0))
    return [
        OcrLine("OLD TOM DISTILLERY", 0.98, top),
        OcrLine("Kentucky Straight Bourbon Whiskey", 0.97, tuple((x, y + 60) for x, y in top)),
        OcrLine(alcohol, 0.96, tuple((x, y + 120) for x, y in top)),
        OcrLine("750 mL", 0.99, tuple((x, y + 180) for x, y in top)),
        *statement,
    ]


def _f(text: str | None) -> ExtractedField:
    return ExtractedField(verbatim=text, found=text is not None, value=text)


def _extraction(alcohol: str = "40% Alc./Vol. (80 Proof)") -> Extraction:
    return Extraction(
        brand_name=_f("OLD TOM DISTILLERY"),
        class_type=_f("Kentucky Straight Bourbon Whiskey"),
        alcohol_content=_f(alcohol),
        net_contents=_f("750 mL"),
        government_warning=_f(REFERENCE),
    )


APPLICATION = Application(brand_name="Old Tom Distillery", class_type="Kentucky Straight Bourbon Whiskey")


class _Reader:
    def __init__(self, extraction: Extraction) -> None:
        self._extraction = extraction

    def extract(self, image: bytes) -> Extraction:
        return self._extraction


def _row_of(box: tuple[int, int, int, int]) -> int:
    """Which statement row a requested strip covers, by its vertical middle."""
    return round(((box[1] + box[3]) / 2 - HEIGHT / 2 - TOP) / PITCH)


def _rereader(answers: dict[int, str | None], seen: list | None = None):
    """A strip reader that answers per statement row; None means the two
    magnified reads did not agree."""

    def reread(image: bytes, boxes, *, background: bool = False):
        out = []
        for box in boxes:
            if seen is not None:
                seen.append(box)
            text = answers.get(_row_of(box))
            corners = ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))
            out.append(None if text is None else OcrLine(text, 0.97, tuple((float(x), float(y)) for x, y in corners)))
        return out

    return reread


def _finding(report, rule_id: str):
    return next(f for f in report.findings if f.rule_id == rule_id)


def _check(monkeypatch, lines: list[OcrLine], answers: dict[int, str | None], extraction: Extraction | None = None):
    monkeypatch.setattr(service, "read_lines", lambda image, *, background=False, rotation=0: list(lines))
    monkeypatch.setattr(service, "reread_boxes", _rereader(answers))
    return check_label(extraction or _extraction())


def check_label(extraction: Extraction):
    return service.check_label(IMAGE, APPLICATION, extractor=_Reader(extraction)).report


# --- a line of the statement the detector dropped ---------------------------


def test_a_dropped_statement_line_is_read_from_its_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = _label_lines(_statement_lines(skip=(3,)))
    report = _check(monkeypatch, lines, {3: STATEMENT[3]})
    assert _finding(report, "health_warning_verbatim").verdict == Verdict.PASS


def test_two_dropped_lines_in_one_gap_are_both_read(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = _label_lines(_statement_lines(skip=(1, 2)))
    report = _check(monkeypatch, lines, {1: STATEMENT[1], 2: STATEMENT[2]})
    assert _finding(report, "health_warning_verbatim").verdict == Verdict.PASS


def test_a_gap_that_reads_as_something_else_stays_held(monkeypatch: pytest.MonkeyPatch) -> None:
    # The label prints a changed word on the line the detector dropped. The
    # reader recites the statute; the strip read shows the changed word.
    lines = _label_lines(_statement_lines(skip=(3,)))
    altered = STATEMENT[3].replace("impairs", "affects")
    report = _check(monkeypatch, lines, {3: altered})
    assert _finding(report, "health_warning_verbatim").verdict == Verdict.NEEDS_REVIEW


def test_a_gap_whose_two_reads_disagree_stays_held(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = _label_lines(_statement_lines(skip=(3,)))
    report = _check(monkeypatch, lines, {3: None})
    assert _finding(report, "health_warning_verbatim").verdict == Verdict.NEEDS_REVIEW


# --- a line the scan misread -------------------------------------------------


def test_a_misread_enumerator_is_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    misread = (STATEMENT[0].replace("(1)", "(l)"), *STATEMENT[1:])
    report = _check(monkeypatch, _label_lines(_statement_lines(misread)), {0: STATEMENT[0]})
    assert _finding(report, "health_warning_verbatim").verdict == Verdict.PASS


def test_a_second_read_that_repeats_the_difference_stays_held(monkeypatch: pytest.MonkeyPatch) -> None:
    printed = (STATEMENT[0], STATEMENT[1], STATEMENT[2].replace("birth", "brith"), *STATEMENT[3:])
    report = _check(monkeypatch, _label_lines(_statement_lines(printed)), {2: printed[2]})
    finding = _finding(report, "health_warning_verbatim")
    assert finding.verdict == Verdict.NEEDS_REVIEW
    assert "brith" in finding.detail  # the first read's differences are still named


def test_a_second_read_unlike_the_first_is_not_swapped_in(monkeypatch: pytest.MonkeyPatch) -> None:
    # A strip that comes back as a different stretch of the statute is not a
    # better read of this line; it is a different line.
    printed = (STATEMENT[0], STATEMENT[1], "because of the risk of harm. (2) Consumption of alcoholic", *STATEMENT[3:])
    lines = _statement_lines(printed)
    out = service.reread_statement(IMAGE, lines, REFERENCE, background=False,
                                   reread=_rereader({2: STATEMENT[1]}))
    assert out == lines


def test_nothing_is_reread_when_the_first_read_confirms(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*_args, **_kwargs):
        raise AssertionError("a confirmed read must not pay for a second one")

    monkeypatch.setattr(service, "read_lines",
                        lambda image, *, background=False, rotation=0: _label_lines(_statement_lines()))
    monkeypatch.setattr(service, "reread_boxes", explode)
    report = check_label(_extraction())
    assert _finding(report, "health_warning_verbatim").verdict == Verdict.PASS


def test_a_reread_is_all_or_nothing() -> None:
    # One gap reads back as the statute, the other does not: the first read is
    # returned untouched, so the note on the held finding describes one read.
    lines = _statement_lines(skip=(1, 3))
    out = service.reread_statement(IMAGE, lines, REFERENCE, background=False,
                                   reread=_rereader({1: STATEMENT[1], 3: None}))
    assert out == lines


def test_reread_lines_keep_their_place_and_their_boxes() -> None:
    lines = _statement_lines(skip=(3,))
    out = service.reread_statement(IMAGE, lines, REFERENCE, background=False,
                                   reread=_rereader({3: STATEMENT[3]}))
    assert corroborates_exactly(REFERENCE, out)
    assert [line.text for line in out] == list(STATEMENT)
    tops = [min(y for _x, y in line.box) for line in out]
    assert tops == sorted(tops)


# --- a short field the scan misread ------------------------------------------


def test_a_misread_alcohol_line_is_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = _label_lines(_statement_lines(), alcohol="Alc.40%byVol.8oProof")
    monkeypatch.setattr(service, "read_lines", lambda image, *, background=False, rotation=0: list(lines))

    def reread(image, boxes, *, background=False):
        return [OcrLine("Alc. 40% by Vol. 80 Proof", 0.99, lines[2].box) for _ in boxes]

    monkeypatch.setattr(service, "reread_boxes", reread)
    report = check_label(_extraction("Alc. 40% by Vol. 80 Proof"))
    assert _finding(report, "alcohol_content_internally_consistent").verdict == Verdict.PASS


def test_a_second_read_with_another_number_stays_held(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = _label_lines(_statement_lines(), alcohol="Alc.40%byVol.8oProof")
    monkeypatch.setattr(service, "read_lines", lambda image, *, background=False, rotation=0: list(lines))

    def reread(image, boxes, *, background=False):
        return [OcrLine("Alc. 40% by Vol. 90 Proof", 0.99, lines[2].box) for _ in boxes]

    monkeypatch.setattr(service, "reread_boxes", reread)
    report = check_label(_extraction("Alc. 40% by Vol. 80 Proof"))
    assert _finding(report, "alcohol_content_internally_consistent").verdict == Verdict.NEEDS_REVIEW


# --- a number printed straight after an abbreviation's period ----------------


@pytest.mark.parametrize("scanned", ["Alc. 40% by Vol.80 Proof", "Alc.40% by Vol. 80 Proof"])
def test_a_number_after_an_abbreviation_period_counts(scanned: str) -> None:
    lines = _label_lines(_statement_lines(), alcohol=scanned)
    report = verify(_extraction("Alc. 40% by Vol. 80 Proof"), APPLICATION, load_rulebook(), ocr_lines=lines)
    assert _finding(report, "alcohol_content_internally_consistent").verdict == Verdict.PASS


@pytest.mark.parametrize(("read", "scanned"), [
    ("5% Alc./Vol.", ".5% Alc./Vol."),          # a leading-dot decimal is not the whole number
    ("40% Alc./Vol. 80 Proof", "40% Alc./Vol. 1.80 Proof"),
    ("40% Alc./Vol. 80 Proof", "40% Alc./Vol. 1,80 Proof"),
])
def test_digits_inside_a_decimal_still_do_not_count(read: str, scanned: str) -> None:
    lines = _label_lines(_statement_lines(), alcohol=scanned)
    report = verify(_extraction(read), APPLICATION, load_rulebook(), ocr_lines=lines)
    assert _finding(report, "alcohol_content_internally_consistent").verdict == Verdict.NEEDS_REVIEW


# --- where the heading ends on its line --------------------------------------


def _font(names: tuple[str, ...], size: int):
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _one_line(*, head_bold: bool, size: int = 28) -> tuple[bytes, OcrLine, float, float]:
    """A heading and body on one line, and where the heading really ends and
    the body really starts, from the font's own metrics."""
    head_font = _font(("DejaVuSans-Bold.ttf", "arialbd.ttf") if head_bold else ("DejaVuSans.ttf", "arial.ttf"), size)
    body_font = _font(("DejaVuSans.ttf", "arial.ttf"), size)
    head, body = "GOVERNMENT WARNING:", " (1) According to the Surgeon General,"
    img = Image.new("RGB", (1200, 90), "white")
    draw = ImageDraw.Draw(img)
    x0, y0 = 20, 24
    head_end = x0 + draw.textlength(head, font=head_font)
    draw.text((x0, y0), head, font=head_font, fill="black")
    draw.text((head_end, y0), body, font=body_font, fill="black")
    body_start = head_end + draw.textlength(" ", font=body_font)
    right = head_end + draw.textlength(body, font=body_font)
    top, bottom = y0 + 2, y0 + size + 6
    line = OcrLine(head + body, 0.98, ((x0 - 2, top), (right + 2, top), (right + 2, bottom), (x0 - 2, bottom)))
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return buffer.getvalue(), line, head_end, body_start


@pytest.mark.parametrize("head_bold", [True, False])
def test_the_heading_is_cut_at_the_printed_gap(head_bold: bool) -> None:
    image, line, head_end, body_start = _one_line(head_bold=head_bold)
    gray = np.asarray(Image.open(io.BytesIO(image)).convert("L"))
    x0 = int(min(x for x, _y in line.box))
    y0, y1 = int(min(y for _x, y in line.box)), int(max(y for _x, y in line.box))
    x1 = int(max(x for x, _y in line.box))
    crop = gray[y0:y1, x0:x1]
    estimate = int((x1 - x0) * (len("GOVERNMENT WARNING") / len(line.text)))
    split = x0 + bold.heading_split(crop, estimate)
    # A pixel of slack for anti-aliasing at the glyph edges.
    assert head_end - 1 <= split <= body_start + 1


def test_a_line_with_no_word_gaps_keeps_the_estimate() -> None:
    crop = np.full((30, 300), 255, dtype=np.uint8)
    crop[8:22, 10:290] = 0  # one solid bar: nothing to cut at
    assert bold.heading_split(crop, 120) == 120


def test_a_bold_heading_on_a_long_line_is_cleared() -> None:
    image, line, _head_end, _body_start = _one_line(head_bold=True)
    result = bold.check_warning_bold(image, [line])
    assert result.verdict == bold.BoldVerdict.BOLD_OK


def test_a_regular_heading_on_a_long_line_is_not_cleared() -> None:
    image, line, _head_end, _body_start = _one_line(head_bold=False)
    result = bold.check_warning_bold(image, [line])
    assert result.verdict != bold.BoldVerdict.BOLD_OK


# --- the strip reader itself, on real pixels ----------------------------------


def test_strip_reader_reads_a_rendered_line() -> None:
    from label_assay.extract.ocr import reread_boxes

    image, line, _head_end, _body_start = _one_line(head_bold=True)
    xs, ys = [x for x, _y in line.box], [y for _x, y in line.box]
    box = (int(min(xs)) - 4, int(min(ys)) - 4, int(max(xs)) + 4, int(max(ys)) + 4)
    (read,) = reread_boxes(image, [box])
    assert read is not None
    squashed = "".join(ch for ch in read.text.casefold() if ch.isalnum())
    assert squashed == "governmentwarning1accordingtothesurgeongeneral"
    assert read.box == ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))


def test_strip_reader_declines_reads_that_differ_by_a_decimal_point(monkeypatch: pytest.MonkeyPatch) -> None:
    # "40%" and "4.0%" share every letter and digit; the two magnifications
    # disagree by a factor of ten and must not count as agreeing.
    from label_assay.extract import ocr

    answers = iter(["40% ALC/VOL", "4.0% ALC/VOL"])
    monkeypatch.setattr(ocr, "_engine", lambda: lambda array, **kw: ([[next(answers), 0.99, 0.0]], 0.0))
    assert ocr.reread_boxes(solid_png(400, 200), [(10, 10, 390, 60)]) == [None]


def test_strip_reader_declines_a_blank_strip() -> None:
    from label_assay.extract.ocr import reread_boxes

    assert reread_boxes(solid_png(400, 200), [(10, 10, 390, 60)]) == [None]


# --- real scan, real labels: a changed letter must never be read back right ---


_ALTERATIONS = (
    ("machinery", "machinry"),
    ("birth", "brith"),
    ("impairs", "impalrs"),
    ("problems", "problem"),
    ("(1)", "(I)"),
    ("should not", "should"),
)


@pytest.mark.slow
@pytest.mark.parametrize(("printed", "changed"), _ALTERATIONS)
def test_a_changed_letter_on_the_label_is_never_passed(tmp_path, printed: str, changed: str) -> None:
    gen = fixture_corpus.generator()
    spec = next(s for s in fixture_corpus.corpus_specs()
                if s.defect == "compliant" and s.palette in ("white", "cream") and s.warning_text == REFERENCE)
    assert printed in REFERENCE
    altered = dataclasses.replace(spec, warning_text=REFERENCE.replace(printed, changed, 1),
                                  filename=f"altered_{abs(hash(changed)) % 10_000}.png")
    image = gen.render(altered, tmp_path).read_bytes()
    reciting = fixture_corpus.perfect_extraction(spec)  # quotes the statute, not what is printed
    report = service.check_label(image, fixture_corpus.application_for(spec), extractor=_Reader(reciting)).report
    assert _finding(report, "health_warning_verbatim").verdict != Verdict.PASS
    assert report.verdict != Verdict.PASS

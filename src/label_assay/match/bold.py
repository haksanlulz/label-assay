"""Bold detection for the Government Warning heading — 27 CFR 16.22(a)(2).

The heading words of the warning must appear in bold and the remainder must not.
Bold cannot be read from a font name (labels arrive as raster images), so it is
measured: the mean stroke width of the heading is compared against the body text
sitting on the same line, at the same size. The comparison is RELATIVE and
INTERNAL — no absolute DPI is needed, only "are the heading's strokes meaningfully
thicker than the body's, right next to it."

Method: mean stroke width from the distance transform over the skeleton of the
tall connected components (which drops small punctuation). Because the heading
and the body share a line and a type size, their raw stroke widths compare
directly — a ratio at/above 1.30 is bold; a NOT_BOLD verdict requires the ratio
to be conclusively low (at/below 0.90) AND the same-size premise to actually
hold (cap heights within 1.4x of each other); everything between is a human
call. The conclusive floor is empirical: on real registry composites, strokes
render 2–4 px wide and a genuinely bold-vs-regular pair still measures within a
few percent of 1.0 — noise, not evidence — while a truly regular-weight heading
measures well under 0.9 against its own body text. Cap height is also used to
abstain when the text is under ~14px (too small to judge from pixels). Tuned so
a false verdict in either direction is near-zero; residual errors fall to
review.

The raw stroke comparison is only meaningful when the heading and real body
text share the located line, and with it a type size. When OCR returns the
heading as its own line (a common narrow-label layout), the check compares
across lines instead, normalizing each line's stroke width by its cap height so
different type sizes become comparable at all. That normalization is an
approximation — faces and rasterization vary the stroke-to-cap proportion — so
the cross-line ratio is only ever used to CLEAR a heading as bold, never to
fail one: measured on rendered warnings, regular-weight headings score
0.75–1.01 against their body lines and true-bold headings 1.16–2.02, and a
heading that does not clear the floor between those bands falls to the same
review abstention as before. A heading found only by the service's rotation
retry abstains before any measurement: its box is in the rotated frame, so
cropping the upright image with it would measure the wrong pixels.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from statistics import median

from rapidfuzz import fuzz

_MIN_CAP_PX = 14.0
_BOLD_RATIO = 1.30
_NOT_BOLD_RATIO = 1.12
# A ratio near 1.0 is what measurement noise looks like at registry print
# resolutions (anti-aliased strokes a few pixels wide); only a heading that
# measures conclusively thinner-or-equal is called not bold.
_NOT_BOLD_CONCLUSIVE = 0.90
# Beyond this cap-height ratio the heading and body are not "same line, same
# size", and their raw stroke widths stop being directly comparable.
_SAME_SIZE_MAX = 1.40
# Ordinary words of the 27 CFR 16.21 statement body (the statement's own common
# English words, not the statutory text — this layer stays rulebook-free): an
# OCR line containing at least two of them is treated as warning body when the
# heading prints on its own line.
_WARNING_BODY_WORDS = (
    "surgeon", "general", "women", "should", "drink", "alcoholic", "beverages",
    "pregnancy", "birth", "defects", "consumption", "impairs", "ability",
    "machinery", "health",
)
# Clearance floor for the cross-line ratio, (heading stroke/cap) over the
# median body-line stroke/cap. Empirical separation on rendered warnings:
# regular-weight headings measure 0.75–1.01 against their body lines, true-bold
# headings 1.16–2.02; 1.15 sits between the classes. Clear-only — a ratio under
# the floor is a missing clearance, not evidence of a regular heading (see
# _cross_line_ratio).
_CROSS_LINE_BOLD = 1.15


class BoldVerdict(enum.StrEnum):
    BOLD_OK = "bold_ok"      # heading bold, remainder not
    NOT_BOLD = "not_bold"    # heading not distinctly bolder than the body
    REVIEW = "review"        # too small / could not measure


@dataclass(frozen=True)
class BoldFinding:
    verdict: BoldVerdict
    detail: str
    ratio: float | None


@dataclass(frozen=True)
class _Strokes:
    stroke_px: float  # mean stroke width in pixels
    cap_px: float     # cap height in pixels, for the too-small-to-judge guard


def measure_strokes(gray) -> _Strokes | None:
    """Mean stroke-width-to-cap-height for the dark text in a grayscale crop."""
    import cv2
    import numpy as np
    from skimage.morphology import skeletonize

    if gray is None or gray.size == 0 or min(gray.shape[:2]) < 4:
        return None

    # Otsu; on a light label, THRESH_BINARY_INV makes dark text the foreground.
    _thr, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    if (binary > 0).mean() > 0.5:  # text should be the minority; fix polarity if not
        binary = cv2.bitwise_not(binary)
    if int((binary > 0).sum()) < 20:
        return None

    count, labels, stats, _centroids = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if count <= 1:
        return None
    heights = stats[1:, cv2.CC_STAT_HEIGHT]
    tall_threshold = 0.6 * float(heights.max())
    tall_ids = [i for i in range(1, count) if stats[i, cv2.CC_STAT_HEIGHT] >= tall_threshold]
    if not tall_ids:
        return None

    cap = float(np.median([stats[i, cv2.CC_STAT_HEIGHT] for i in tall_ids]))
    tall_mask = np.isin(labels, tall_ids)
    skeleton = skeletonize(tall_mask)
    if not skeleton.any() or cap <= 0:
        return None

    dist = cv2.distanceTransform(tall_mask.astype(np.uint8), cv2.DIST_L2, 5)
    stroke = float(np.mean(2.0 * dist[skeleton]))
    return _Strokes(stroke_px=stroke, cap_px=cap)


# A blank run of columns is a word gap when it is this many times the line's
# typical blank run (the gaps between letters) and at least this share of the
# line's height. Measured on the generated corpus: letter gaps run 3 to 7 px
# and word gaps 8 to 19 px on lines 24 to 35 px tall, proportional and
# typewriter faces alike.
_WORD_GAP_OVER_TYPICAL = 1.6
_WORD_GAP_MIN_HEIGHT_SHARE = 0.15
# The printed gap is trusted only this far from the character-count estimate.
_SPLIT_RANGE = (0.6, 1.8)


def heading_split(line_gray, estimate: int) -> int:
    """Where the two heading words end on their line, in pixels from the
    crop's left edge: the middle of the second word gap, the one after
    "WARNING:".

    ``estimate`` is the heading's share of the line by character count. It
    lands inside a bold heading, whose capitals are wider than the body's
    letters, and then the "body" crop holds the heading's last letters and the
    two crops measure nearly alike: bold headings read 1.26 to 1.30 against a
    1.30 bar. The printed gap puts the cut where the heading ends. A wrong cut
    in either direction mixes the two weights and pulls the ratio toward 1, so
    it can cost a clearance but cannot make a regular heading look bold. With
    fewer than two word gaps, or a gap far from the estimate, the estimate is
    kept.
    """
    import cv2

    if line_gray is None or line_gray.size == 0 or min(line_gray.shape[:2]) < 4:
        return estimate
    _thr, binary = cv2.threshold(line_gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    if (binary > 0).mean() > 0.5:
        binary = cv2.bitwise_not(binary)
    inked = (binary > 0).any(axis=0)
    runs: list[tuple[int, int]] = []
    start = None
    for x, on in enumerate(inked):
        if not on and start is None:
            start = x
        elif on and start is not None:
            if start > 0:  # the margin before the first letter is not a gap
                runs.append((start, x))
            start = None
    widths = [end - begin for begin, end in runs if end - begin >= 2]
    if not widths:
        return estimate
    floor = max(_WORD_GAP_OVER_TYPICAL * median(widths), _WORD_GAP_MIN_HEIGHT_SHARE * line_gray.shape[0])
    gaps = [(begin, end) for begin, end in runs if end - begin >= floor]
    if len(gaps) < 2:
        return estimate
    split = (gaps[1][0] + gaps[1][1]) // 2
    if not _SPLIT_RANGE[0] * estimate <= split <= _SPLIT_RANGE[1] * estimate:
        return estimate
    return split


def _box_crop(gray, box):
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    return gray[int(min(ys)):int(max(ys)), int(min(xs)):int(max(xs))]


def _cross_line_ratio(gray, head_line, ocr_lines) -> float | None:
    """Median size-normalized stroke ratio of the heading against the warning
    body lines, or None when too little measures reliably.

    Normalizing stroke width by cap height is what makes lines of different
    type sizes comparable, and it is an approximation — faces and rasterization
    vary the stroke-to-cap proportion — so callers may use this ratio only to
    CLEAR a heading as bold, never to convict one.

    The cap-height floor binds the heading — the text the verdict is about, at
    the same threshold the same-line path uses. Body lines are evidence
    samples, not verdict subjects, and carry no floor of their own: each must
    only measure at all, its legibility is vouched for by OCR having read its
    words, and warning bodies print smaller than 14px caps on labels this check
    must still clear (the corpus' own body lines measure 12px). The empirical
    bands behind _CROSS_LINE_BOLD were measured under exactly this rule.
    """
    head = measure_strokes(_box_crop(gray, head_line.box))
    if head is None or head.cap_px < _MIN_CAP_PX:
        return None
    ratios = []
    for line in ocr_lines:
        if line is head_line or not line.box or line.rotation:
            # A rotation-retry line's box is in the rotated frame; cropping the
            # upright image with it would measure unrelated pixels.
            continue
        text = line.text.casefold()
        if sum(word in text for word in _WARNING_BODY_WORDS) < 2:
            continue
        body = measure_strokes(_box_crop(gray, line.box))
        if body is None or body.stroke_px <= 0 or body.cap_px <= 0:
            continue
        ratios.append((head.stroke_px / head.cap_px) / (body.stroke_px / body.cap_px))
    if len(ratios) < 2:  # a single line is one noisy sample, not a median
        return None
    return median(ratios)


def bold_ratio_verdict(head_gray, body_gray) -> BoldFinding:
    head, body = measure_strokes(head_gray), measure_strokes(body_gray)
    if head is None or body is None or body.stroke_px <= 0:
        return BoldFinding(BoldVerdict.REVIEW, "Could not measure stroke widths reliably.", None)
    if min(head.cap_px, body.cap_px) < _MIN_CAP_PX:
        return BoldFinding(BoldVerdict.REVIEW, "Warning text is too small to judge boldness from the image.", None)

    ratio = head.stroke_px / body.stroke_px
    if ratio >= _BOLD_RATIO:
        return BoldFinding(BoldVerdict.BOLD_OK, f"The heading is bolder than the body text (ratio {ratio:.2f}).", ratio)
    if ratio <= _NOT_BOLD_RATIO:
        # A failing verdict is only issued when the measurement is trustworthy:
        # the premise (same size) must hold, and the ratio must sit clearly
        # below the noise around 1.0. Anything less goes to a person.
        size_ratio = max(head.cap_px, body.cap_px) / min(head.cap_px, body.cap_px)
        if size_ratio > _SAME_SIZE_MAX:
            return BoldFinding(
                BoldVerdict.REVIEW,
                "The heading and body text print at different sizes here, so their "
                "stroke widths do not compare directly; a person should check the weight.",
                ratio,
            )
        if ratio > _NOT_BOLD_CONCLUSIVE:
            return BoldFinding(
                BoldVerdict.REVIEW,
                f"The heading does not measure distinctly bolder than the body "
                f"(ratio {ratio:.2f}), but the margin is within measurement noise "
                f"at this print resolution; a person should check.",
                ratio,
            )
        return BoldFinding(
            BoldVerdict.NOT_BOLD,
            f"The heading is not distinctly bolder than the rest of the statement (ratio {ratio:.2f}).",
            ratio,
        )
    return BoldFinding(BoldVerdict.REVIEW, f"Heading weight is borderline (ratio {ratio:.2f}).", ratio)


def is_warning_heading(text: str) -> bool:
    """Does this scan line carry the statement's heading? Space-insensitive,
    because OCR drops the space between rendered words, and tolerant of a
    letter or two in GOVERNMENT, because a misprinted or misread heading still
    has a weight to measure — its spelling is the wording check's business."""
    squashed = re.sub(r"[^a-z0-9]", "", text.casefold())
    # Every "warning" on the line, not only the first: an allergen notice can
    # sit ahead of the statement in one scan line.
    return any(
        fuzz.ratio("government", squashed[at - width:at]) >= 80
        for at in (m.start() for m in re.finditer("warning", squashed))
        for width in (8, 9, 10, 11) if at >= width
    )


def check_warning_bold(image: bytes, ocr_lines) -> BoldFinding:
    """Locate the warning heading via OCR and compare stroke widths: against the
    body text on the same line when there is any, otherwise across the
    statement's own body lines, size-normalized and clear-only."""
    import numpy as np

    from label_assay.extract.images import open_bounded

    gray = np.asarray(open_bounded(image).convert("L"))
    # OCR often drops the space between rendered words ("GOVERNMENTWARNING"), so
    # locate the heading on the space-insensitive form.
    line = next((ln for ln in ocr_lines if ln.box and is_warning_heading(ln.text)), None)
    if line is None:
        return BoldFinding(BoldVerdict.REVIEW, "Could not locate the warning heading to check boldness.", None)
    if line.rotation:
        # A rotation-retry read: its box is in the rotated frame, so the crops
        # below would slice the upright image at coordinates that mean nothing
        # there. The heading is located, honestly not measurable.
        return BoldFinding(
            BoldVerdict.REVIEW,
            "The warning was only readable after rotating the image, so its "
            "boldness could not be measured; a person should check the weight.",
            None,
        )

    xs = [p[0] for p in line.box]
    ys = [p[1] for p in line.box]
    x0, x1, y0, y1 = int(min(xs)), int(max(xs)), int(min(ys)), int(max(ys))

    match = re.search(r"warning", line.text, re.IGNORECASE)
    if not match:
        return BoldFinding(BoldVerdict.REVIEW, "Could not delimit the warning heading.", None)
    # Gate on content, not pixels: with no real text after the heading on this
    # line, the proportional split below would carve a sliver of the heading
    # itself and compare the heading against its own tail.
    remainder = re.sub(r"[^a-z0-9]", "", line.text[match.end():].casefold())
    if len(remainder) < 8:
        # Nothing beside the heading to compare raw widths against, so measure
        # across lines, size-normalized. Clear-only: cross-line normalization
        # is an approximation, so a ratio at or above the floor clears the
        # heading and anything else keeps the abstention — this path never
        # emits NOT_BOLD.
        ratio = _cross_line_ratio(gray, line, ocr_lines)
        if ratio is not None and ratio >= _CROSS_LINE_BOLD:
            return BoldFinding(
                BoldVerdict.BOLD_OK,
                f"The heading is bolder than the statement body across lines, "
                f"size-normalized (ratio {ratio:.2f}).",
                ratio,
            )
        detail = "The warning heading sits on its own line; boldness needs a person to check."
        if ratio is not None:
            detail += f" Measured across lines, size-normalized: ratio {ratio:.2f}."
        return BoldFinding(BoldVerdict.REVIEW, detail, ratio)
    split = x0 + heading_split(gray[y0:y1, x0:x1], int((x1 - x0) * (match.end() / len(line.text))))

    head, body = gray[y0:y1, x0:split], gray[y0:y1, split:x1]
    if head.size == 0 or body.size == 0 or (x1 - split) < 10:
        return BoldFinding(BoldVerdict.REVIEW, "Not enough body text beside the heading to compare.", None)
    finding = bold_ratio_verdict(head, body)
    if finding.verdict is BoldVerdict.NOT_BOLD and any(ln.rotation for ln in ocr_lines):
        # The warning only read exactly after a rotation retry, so the upright
        # pass may have read this line upside down: the OCR flips the text, but
        # the box stays in the upright frame, and the split above then puts the
        # heading's crop over the body text. That measurement may clear a
        # heading, never convict one.
        return BoldFinding(
            BoldVerdict.REVIEW,
            "The label reads rotated, so the heading's position on the line is "
            "uncertain and its weight could not be compared; a person should check.",
            finding.ratio,
        )
    return finding

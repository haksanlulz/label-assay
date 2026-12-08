"""Per-class label checks: alcohol statement (27 CFR 4.36, 5.65, 7.65), class
and type, net contents, name and address, and country of origin.

A matcher returns None when its rule does not apply to this label (a range
rule on a label with no range, the country rule on a domestic product): no
finding, rather than a "not checked" that would read as a gap. "Not checked"
is kept for a check that could apply but lacks what it needs from the
application.

Standing policy, as for the warning and brand checks: a check fails a label
only on text the reader quoted and the scan corroborated (the engine's
legibility gate enforces the second half). Something not read is held for a
person, never failed, because "not printed" and "not read" look the same, and
because the regulations let some items sit on another label or be moulded
into the container.
"""

from __future__ import annotations

import re
from decimal import Decimal

from label_assay.domain.models import Finding, Verdict
from label_assay.extract.base import ExtractedField
from label_assay.rulebook.loader import Rule
from label_assay.text.alcohol_form import form_problem, read_range
from label_assay.text.normalize import canon_brand
from label_assay.text.numbers import read_alcohol_content
from label_assay.text.volume import (
    SPIRITS_STANDARDS_ML, WINE_STANDARDS_ML, WINE_STANDARDS_STOP_ML, WINE_US_EQUIVALENT_FL_OZ,
    malt_form_problem, parse_net_contents, us_equivalent_fl_oz,
)
from label_assay.verify.classes import recognized_class
from label_assay.verify.context import VerifyContext, finding

# 27 CFR 4.21(a)(5) and (e)(6): table wine and light wine are not over 14% by volume.
TABLE_WINE_MAX_ABV = Decimal(14)
# 27 CFR 4.36(b)(2): a range of at most 2 points above 14%, at most 3 at 14% or under.
WINE_RANGE_OVER_14 = Decimal(2)
WINE_RANGE_UP_TO_14 = Decimal(3)
# 27 CFR 7.65(b)(2): to the nearest tenth at 0.5% and over.
MALT_TENTHS_FROM = Decimal("0.5")
# 27 CFR 7.65(d): "low alcohol" and "reduced alcohol" only under 2.5%.
LOW_ALCOHOL_BELOW = Decimal("2.5")

# "State" in 27 CFR 4.10, 5.1 and 7.1: the 50 States, the District of
# Columbia and Puerto Rico. The two-letter forms are USPS Publication 28,
# Appendix B, which 5.66(d)(1), 5.68(b)(2), 7.66(c) and 7.68(b)(2) allow.
STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
    "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "District of Columbia": "DC",
    "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL",
    "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA",
    "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN",
    "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
    "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR",
    "Pennsylvania": "PA", "Puerto Rico": "PR", "Rhode Island": "RI", "South Carolina": "SC",
    "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT",
    "Virginia": "VA", "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
}
_STATE_NAME = re.compile(r"\b(?:" + "|".join(re.escape(n) for n in sorted(STATES, key=len, reverse=True)) + r")\b",
                         re.IGNORECASE)
# A postal abbreviation counts only as printed in capitals after a comma (the
# address form "Bardstown, KY"), so "IN" or "OR" in a sentence is not a State.
_STATE_CODE = re.compile(r",\s*(?:" + "|".join(sorted(set(STATES.values()))) + r")\b(?![a-z])")

# 5.66(b)(1)-(3): the function phrase before a domestic spirits bottler's,
# processor's or distiller's name.
_SPIRITS_PHRASE = re.compile(
    r"\b(?:bottled|canned|packed|filled|blended|made|prepared|produced|manufactured|distilled)"
    r"(?:\s+and\s+[a-z]+)?\s+by\b", re.IGNORECASE)
# 4.35(a)(1): an American wine states "bottled by" or "packed by".
_WINE_PHRASE = re.compile(r"\b(?:bottled|packed)\s+by\b", re.IGNORECASE)
# 4.35(b)(1)(i), 5.68(b), 7.68(b): "imported by" or a similar appropriate phrase.
_IMPORTED_PHRASE = re.compile(r"\bimport(?:ed|er)\b", re.IGNORECASE)
_TABLE_OR_LIGHT = re.compile(r"\b(?:table|light)\b", re.IGNORECASE)
_LOW_ALCOHOL = re.compile(r"\b(?:low|reduced)[\s-]+alcohol\b", re.IGNORECASE)


def _text(field: ExtractedField) -> str:
    return field.verbatim or field.value or ""


def _read(field: ExtractedField) -> bool:
    return bool(field.found and _text(field).strip())


def _f(rule: Rule, ctx: VerifyContext, verdict: Verdict, detail: str) -> Finding:
    return finding(rule, verdict, detail, beverage_class=ctx.beverage_class)


def _label_class_text(ctx: VerifyContext) -> str:
    return _text(ctx.extraction.class_type)


# --- item 1: alcohol content ----------------------------------------------------------


def match_alcohol_stated(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """1c: required for spirits (5.65(a)); for wine over 14%, and optional at
    14% or under when "table" or "light" wine is the designation (4.36(a));
    optional for malt (7.65(a))."""
    field = ctx.extraction.alcohol_content
    text = _text(field)
    reading = read_alcohol_content(text)
    stated = reading.content is not None or read_range(text) is not None
    if stated:
        return _f(rule, ctx, Verdict.PASS, "An alcohol content statement is on the label.")
    if reading.reason is not None and text:
        return _f(rule, ctx, Verdict.NEEDS_REVIEW, f"Could not read the alcohol content: {reading.reason}.")
    bev = ctx.beverage_class
    if bev == "malt":
        return None
    if bev == "wine" and _TABLE_OR_LIGHT.search(_label_class_text(ctx)):
        return _f(rule, ctx, Verdict.PASS,
                  "No alcohol content was read, and the label is designated table or light wine, "
                  "which may leave it off (4.36(a)).")
    if bev == "wine":
        return _f(rule, ctx, Verdict.NEEDS_REVIEW,
                  "No alcohol content was read. A wine over 14% must state it, and one at 14% or under may "
                  "leave it off only when designated table or light wine; check the label.")
    return _f(rule, ctx, Verdict.NEEDS_REVIEW, "No alcohol content statement was read; check the label.")


def match_alcohol_form(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """1d: the statement is in a form the class's part allows."""
    text = _text(ctx.extraction.alcohol_content).strip()
    if not text:
        return None
    problem = form_problem(text, ctx.beverage_class)
    if problem is None:
        return _f(rule, ctx, Verdict.PASS, "The alcohol content statement is in an allowed form.")
    why, is_failure = problem
    return _f(rule, ctx, Verdict.FAIL if is_failure else Verdict.NEEDS_REVIEW, why[0].upper() + why[1:] + ".")


def match_wine_range(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """1e: a wine range statement is no wider than 4.36(b)(2) allows."""
    span = read_range(_text(ctx.extraction.alcohol_content))
    if span is None:
        return None
    low, high = span
    limit = WINE_RANGE_OVER_14 if high > TABLE_WINE_MAX_ABV else WINE_RANGE_UP_TO_14
    if high - low > limit:
        return _f(rule, ctx, Verdict.FAIL,
                  f"The range {low}% to {high}% spans {high - low} points; 4.36(b)(2) allows at most {limit} "
                  f"{'above' if limit == WINE_RANGE_OVER_14 else 'at or under'} 14%.")
    return _f(rule, ctx, Verdict.PASS, f"The range {low}% to {high}% is within {limit} points.")


def _stated_max(text: str) -> Decimal | None:
    span = read_range(text)
    if span:
        return span[1]
    content = read_alcohol_content(text).content
    return content.abv if content else None


def match_table_wine_limit(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """1f: "table wine" or "light wine" with a stated content over 14%."""
    designation = _label_class_text(ctx)
    if not _TABLE_OR_LIGHT.search(designation):
        return None
    top = _stated_max(_text(ctx.extraction.alcohol_content))
    if top is None:
        return None
    if top > TABLE_WINE_MAX_ABV:
        return _f(rule, ctx, Verdict.FAIL,
                  f"The label says \"{designation.strip()}\" but states {top}% alcohol; table and light wine "
                  "are not over 14% (4.21(a)(5), 4.21(e)(6), 4.36(c)).")
    return _f(rule, ctx, Verdict.PASS, f"Designated table or light wine at {top}%, within the 14% limit.")


def match_malt_precision(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """1g: malt content to the nearest tenth at 0.5% and over (7.65(b)(2))."""
    content = read_alcohol_content(_text(ctx.extraction.alcohol_content)).content
    if content is None:
        return None
    places = -content.abv.as_tuple().exponent
    if content.abv >= MALT_TENTHS_FROM and places >= 2:
        return _f(rule, ctx, Verdict.FAIL,
                  f"{content.abv}% is stated to {places} decimal places; at 0.5% and over a malt beverage's "
                  "content is stated to the nearest tenth (7.65(b)(2)).")
    return _f(rule, ctx, Verdict.PASS, f"{content.abv}% is stated to the nearest tenth or better.")


def match_low_alcohol_term(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """1h: "low alcohol" or "reduced alcohol" only under 2.5% (7.65(d))."""
    words = " ".join(_text(getattr(ctx.extraction, name)) for name in ("brand_name", "class_type", "alcohol_content"))
    term = _LOW_ALCOHOL.search(words)
    if not term:
        return None
    content = read_alcohol_content(_text(ctx.extraction.alcohol_content)).content
    if content is None:
        return _f(rule, ctx, Verdict.NEEDS_REVIEW,
                  f"The label says \"{term.group(0)}\" but no alcohol content was read to check it is under 2.5%.")
    if content.abv >= LOW_ALCOHOL_BELOW:
        return _f(rule, ctx, Verdict.FAIL,
                  f"The label says \"{term.group(0)}\" and states {content.abv}%; the term is allowed only "
                  "under 2.5% (7.65(d)).")
    return _f(rule, ctx, Verdict.PASS, f"\"{term.group(0)}\" at {content.abv}%, under 2.5%.")


# --- item 2: class and type, net contents ---------------------------------------------


def _canon(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def match_class_type(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2a: the class and type is on the label and agrees with the application."""
    field = ctx.extraction.class_type
    if not _read(field):
        return _f(rule, ctx, Verdict.NEEDS_REVIEW, "No class and type designation was read; check the label.")
    label = _text(field).strip()
    filed = ctx.application.class_type.strip()
    if not filed:
        return _f(rule, ctx, Verdict.NOT_EVALUABLE,
                  f"The label reads \"{label}\"; no class and type was filed to compare it with.")
    if _canon(label) == _canon(filed):
        return _f(rule, ctx, Verdict.PASS, f"The label's class and type matches the application (\"{filed}\").")
    label_class, filed_class = recognized_class(label), recognized_class(filed)
    if label_class and filed_class and label_class != filed_class:
        return _f(rule, ctx, Verdict.FAIL,
                  f"The label reads \"{label}\" ({label_class}) but the application files \"{filed}\" ({filed_class}).")
    return _f(rule, ctx, Verdict.NEEDS_REVIEW,
              f"The label reads \"{label}\" and the application files \"{filed}\". A wine may carry a grape "
              "variety in place of its class (4.34(a)), so a person should compare them.")


def match_field_stated(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2b, 2g: a mandatory item was read. Not read is held, because the parts
    let it sit on another label or be moulded into the container."""
    field = getattr(ctx.extraction, rule.match.field)
    if _read(field):
        return _f(rule, ctx, Verdict.PASS, f"Read on the label: \"{_text(field).strip()}\".")
    return _f(rule, ctx, Verdict.NEEDS_REVIEW,
              "Not read on this label. It may be on another label or marked on the container; check.")


def match_standard_of_fill(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2c: a metric size is an authorized standard of fill (5.203(a); 4.72)."""
    net = parse_net_contents(_text(ctx.extraction.net_contents))
    if not net.metric_ml:
        return None
    size = net.metric_ml[0]
    shown = f"{size.normalize():f} mL"
    if ctx.beverage_class == "wine":
        if size >= WINE_STANDARDS_STOP_ML:
            return None
        if "sake" in _canon(_label_class_text(ctx) + " " + ctx.application.class_type).split():
            return None
        whole_liters = size >= 4000 and size % 1000 == 0  # 4.72(b)
        if size in WINE_STANDARDS_ML or whole_liters:
            return _f(rule, ctx, Verdict.PASS, f"{shown} is an authorized standard of fill for wine.")
        return _f(rule, ctx, Verdict.FAIL, f"{shown} is not an authorized standard of fill for wine (4.72).")
    if size in SPIRITS_STANDARDS_ML:
        return _f(rule, ctx, Verdict.PASS, f"{shown} is an authorized standard of fill for distilled spirits.")
    return _f(rule, ctx, Verdict.FAIL, f"{shown} is not an authorized standard of fill for distilled spirits (5.203(a)).")


def match_net_units(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2d: metric for spirits (5.70(a)) and wine (4.37(a)); U.S. measure for
    malt, with metric only in addition (7.70(a), (c))."""
    net = parse_net_contents(_text(ctx.extraction.net_contents))
    if not net.metric_ml and not net.us_parts:
        return None
    if ctx.beverage_class == "malt":
        if not net.us_parts:
            return _f(rule, ctx, Verdict.FAIL,
                      "Stated in metric only; a malt beverage states U.S. measure, with metric only in addition (7.70(a), (c)).")
        return _f(rule, ctx, Verdict.PASS, "Stated in U.S. measure.")
    if not net.metric_ml:
        part = "5.70(a)" if ctx.beverage_class == "spirits" else "4.37(a)"
        return _f(rule, ctx, Verdict.NEEDS_REVIEW,
                  f"Only U.S. measure was read; the net contents is stated in metric ({part}). Check the label "
                  "and the container.")
    return _f(rule, ctx, Verdict.PASS, "Stated in metric measure.")


def match_malt_net_form(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2e: the U.S. measure is in the form 7.70(a)-(b) prescribes."""
    net = parse_net_contents(_text(ctx.extraction.net_contents))
    if not net.us_parts:
        return None
    problem = malt_form_problem(net)
    total = net.us_fl_oz
    if problem is None:
        return _f(rule, ctx, Verdict.PASS, "The U.S. measure is in the prescribed form.")
    amount = f"{float(total):g} fluid ounces" if total is not None else "the stated volume"
    return _f(rule, ctx, Verdict.FAIL, f"For {amount}, {problem}.")


def match_wine_us_equivalent(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2f: a printed U.S. equivalent agrees with 4.37(b)(1), table 1."""
    net = parse_net_contents(_text(ctx.extraction.net_contents))
    shown = us_equivalent_fl_oz(net)
    if shown is None or not net.metric_ml:
        return None
    size = net.metric_ml[0]
    expected = WINE_US_EQUIVALENT_FL_OZ.get(size)
    if expected is None:
        return None
    if shown == expected:
        return _f(rule, ctx, Verdict.PASS, f"{size.normalize():f} mL is shown as {shown} fl. oz., as the table gives.")
    return _f(rule, ctx, Verdict.FAIL,
              f"{size.normalize():f} mL is shown as {shown} fl. oz.; 4.37(b)(1) gives {expected} fl. oz.")


# --- item 2: name and address, origin -------------------------------------------------


def match_name_address_phrase(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2h: the statement carries its required phrase."""
    field = ctx.extraction.name_address
    if not _read(field):
        return None
    text = _text(field)
    source, bev = ctx.application.source, ctx.beverage_class
    if source == "imported":
        if _IMPORTED_PHRASE.search(text):
            return _f(rule, ctx, Verdict.PASS, "The statement says the product was imported, and by whom.")
        return _f(rule, ctx, Verdict.NEEDS_REVIEW,
                  "The application says imported, and the statement read has no \"imported by\" phrase; check the label.")
    if bev == "malt":
        return _f(rule, ctx, Verdict.PASS, "A domestic malt beverage need not carry a phrase before the name (7.66(d)).")
    phrase = _WINE_PHRASE if bev == "wine" else _SPIRITS_PHRASE
    if phrase.search(text) or (not source and _IMPORTED_PHRASE.search(text)):
        return _f(rule, ctx, Verdict.PASS, "The statement carries the phrase before the name.")
    wanted = "\"bottled by\" or \"packed by\" (4.35(a)(1))" if bev == "wine" else \
        "a phrase such as \"bottled by\" or \"distilled by\" (5.66(b))"
    return _f(rule, ctx, Verdict.NEEDS_REVIEW, f"The statement read has no {wanted}; check the label.")


def match_city_state(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2i: the address gives a city and State."""
    field = ctx.extraction.name_address
    if not _read(field):
        return None
    text = _text(field)
    named = _STATE_NAME.search(text) or _STATE_CODE.search(text)
    if named:
        return _f(rule, ctx, Verdict.PASS, f"The address names a State ({named.group(0).strip(', ')}).")
    return _f(rule, ctx, Verdict.NEEDS_REVIEW, "No U.S. State was read in the address; check the label.")


def match_applicant(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2j: the name agrees with the applicant on the application."""
    applicant = ctx.application.applicant_name.strip()
    if not applicant:
        return _f(rule, ctx, Verdict.NOT_EVALUABLE, "No applicant name was filed to compare with.")
    field = ctx.extraction.name_address
    if not _read(field):
        return None
    wanted, read = canon_brand(applicant), canon_brand(_text(field))
    if wanted and f" {wanted} " in f" {read} ":
        return _f(rule, ctx, Verdict.PASS, f"The statement names the applicant ({applicant}).")
    return _f(rule, ctx, Verdict.NEEDS_REVIEW,
              f"The statement does not name the applicant \"{applicant}\". A label may carry a trade name from "
              "the permit, which this tool cannot see; check.")


def match_country_of_origin(rule: Rule, ctx: VerifyContext) -> Finding | None:
    """2k: an imported product names its country of origin (19 CFR 134.11)."""
    source = ctx.application.source
    if source != "imported":
        if source == "domestic":
            return None
        return _f(rule, ctx, Verdict.NOT_EVALUABLE,
                  "The application does not say whether the product is imported, so this was not checked.")
    field = ctx.extraction.country_of_origin
    if not _read(field):
        return _f(rule, ctx, Verdict.NEEDS_REVIEW,
                  "The application says imported and no country of origin was read; check the label.")
    read = _text(field).strip()
    filed = ctx.application.origin.strip()
    if filed and f" {_canon(filed)} " not in f" {_canon(read)} ":
        return _f(rule, ctx, Verdict.NEEDS_REVIEW, f"The label reads \"{read}\" but the application files \"{filed}\"; check.")
    return _f(rule, ctx, Verdict.PASS, f"Country of origin read: \"{read}\".")


MATCHERS = {
    "alcohol_stated": match_alcohol_stated,
    "alcohol_form": match_alcohol_form,
    "wine_range": match_wine_range,
    "table_wine_limit": match_table_wine_limit,
    "malt_precision": match_malt_precision,
    "low_alcohol_term": match_low_alcohol_term,
    "class_type_match": match_class_type,
    "field_stated": match_field_stated,
    "standard_of_fill": match_standard_of_fill,
    "net_units": match_net_units,
    "malt_net_form": match_malt_net_form,
    "wine_us_equivalent": match_wine_us_equivalent,
    "name_address_phrase": match_name_address_phrase,
    "city_state": match_city_state,
    "applicant_match": match_applicant,
    "country_of_origin": match_country_of_origin,
}

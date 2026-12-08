"""Items 1 and 2: per-class alcohol rules and the missing field checks.

Each case runs the real rulebook through verify() with no OCR, so it pins the
matcher's verdict; the legibility gate is pinned in its own tests below.
"""

from __future__ import annotations

import pytest

from label_assay.domain.models import Application, Verdict
from label_assay.extract.base import ExtractedField, Extraction
from label_assay.extract.ocr import OcrLine
from label_assay.rulebook.loader import load_rulebook
from label_assay.text.volume import malt_form_problem, parse_net_contents
from label_assay.verify.classes import infer_beverage_class
from label_assay.verify.engine import verify

WARNING = next(r for r in load_rulebook().rules if r.id == "health_warning_verbatim").match.reference


def _f(text):
    return ExtractedField(verbatim=text, found=text is not None, value=text)


def run(*, class_type="Vodka", alcohol="40% Alc./Vol. (80 Proof)", net="750 mL",
        name_address="Bottled by Copper Harrow Distillery, Bardstown, KY", country=None,
        brand="Copper Harrow", app_class=None, source="", applicant="", origin="", ocr=None):
    extraction = Extraction(
        brand_name=_f(brand), class_type=_f(class_type), alcohol_content=_f(alcohol),
        net_contents=_f(net), government_warning=_f(WARNING),
        name_address=_f(name_address), country_of_origin=_f(country),
    )
    app = Application(brand_name=brand, class_type=(class_type or "") if app_class is None else app_class,
                      source=source, applicant_name=applicant, origin=origin)
    report = verify(extraction, app, load_rulebook(), ocr_lines=ocr)
    return {f.rule_id: f for f in report.findings}, report


def verdict(rule_id, **kw):
    """The rule's verdict, or None when it does not apply (no finding)."""
    findings, _ = run(**kw)
    return findings[rule_id].verdict if rule_id in findings else None


# --- class routing and citations ------------------------------------------------------


@pytest.mark.parametrize("text,expected", [
    ("Cabernet Sauvignon", "wine"), ("CHARDONNAY", "wine"), ("Albarino", "wine"),
    ("India Pale Ale", "malt"), ("Kentucky Straight Bourbon Whiskey", "spirits"),
    ("Cascade Pale Ale", "malt"),
])
def test_varietal_names_route_to_wine(text, expected):
    assert infer_beverage_class(text) == expected


def test_findings_carry_their_class_citation():
    wine, _ = run(class_type="Red Table Wine", alcohol="Alc. 13% by Vol.")
    malt, _ = run(class_type="Lager Beer", alcohol="5.0% ALC/VOL", net="12 FL OZ")
    spirits, _ = run()
    assert wine["brand_name_matches_application"].citation == "27 CFR 4.33(a)"
    assert malt["brand_name_matches_application"].citation == "27 CFR 7.64(a)"
    assert spirits["brand_name_matches_application"].citation == "27 CFR 5.64(a)"
    assert wine["alcohol_statement_form"].citation == "27 CFR 4.36(b)"
    assert "alcohol_content_internally_consistent" not in wine


def test_a_compliant_label_of_each_class_passes():
    _, spirits = run(source="domestic", applicant="Copper Harrow Distillery")
    _, wine = run(class_type="Red Table Wine", alcohol="Alc. 13% by Vol.", net="750 mL",
                  name_address="Produced and Bottled by Osier Bend Cellars, Healdsburg, California",
                  source="domestic", applicant="Osier Bend Cellars", brand="Osier Bend")
    _, malt = run(class_type="India Pale Ale", alcohol="6.2% ALC/VOL", net="12 FL OZ (355 mL)",
                  name_address="Brewed and canned by Lantern Shoal Brewing Co., Portland, OR",
                  source="domestic", applicant="Lantern Shoal Brewing Co.", brand="Lantern Shoal")
    for report in (spirits, wine, malt):
        assert report.verdict is Verdict.PASS, [(f.rule_id, f.detail) for f in report.findings
                                                if f.verdict is not Verdict.PASS]


# --- item 1 ------------------------------------------------------------------------------


def test_1c_alcohol_stated_per_class():
    assert verdict("alcohol_content_stated", alcohol=None) is Verdict.NEEDS_REVIEW
    assert verdict("alcohol_content_stated", class_type="Red Table Wine", alcohol=None) is Verdict.PASS
    assert verdict("alcohol_content_stated", class_type="Cabernet Sauvignon", alcohol=None) is Verdict.NEEDS_REVIEW
    assert verdict("alcohol_content_stated", class_type="Stout", alcohol=None, net="12 FL OZ") is None
    _, malt = run(class_type="Stout", alcohol=None, net="12 FL OZ", source="domestic")
    assert malt.verdict is Verdict.PASS


def test_1b_proof_check_is_spirits_only_and_silent_when_nothing_is_read():
    findings, _ = run(alcohol=None)
    assert "alcohol_content_internally_consistent" not in findings
    assert verdict("alcohol_content_internally_consistent", alcohol="45% Alc./Vol. (95 Proof)") is Verdict.FAIL


@pytest.mark.parametrize("cls,text,expected", [
    ("Vodka", "40% alc/vol", Verdict.PASS),
    ("Vodka", "Alc. 40 percent by vol.", Verdict.PASS),
    ("Vodka", "Alc 40% by vol", Verdict.PASS),
    ("Vodka", "40% Alcohol by Volume", Verdict.PASS),
    ("Vodka", "Alcohol by volume 40 percent", Verdict.PASS),
    ("Vodka", "45% ALC/VOL 90 PROOF", Verdict.PASS),
    ("Vodka", "40% ABV", Verdict.NEEDS_REVIEW),
    ("Lager Beer", "4.2% alc/vol", Verdict.PASS),
    ("Lager Beer", "5.9% Alcohol by Volume", Verdict.PASS),
    ("Lager Beer", "5% ABV", Verdict.NEEDS_REVIEW),
    ("Red Table Wine", "Alcohol 12.5% by volume", Verdict.PASS),
    ("Red Table Wine", "Alc. 12.5% by Vol.", Verdict.PASS),
    ("Red Table Wine", "Alcohol 11% to 13% by volume", Verdict.PASS),
    ("Red Table Wine", "12.5% Alc./Vol.", Verdict.NEEDS_REVIEW),
    ("Red Table Wine", "25 Proof", Verdict.FAIL),
])
def test_1d_alcohol_statement_form(cls, text, expected):
    net = "12 FL OZ" if cls == "Lager Beer" else "750 mL"
    assert verdict("alcohol_statement_form", class_type=cls, alcohol=text, net=net) is expected


def test_1e_wine_range_width():
    assert verdict("wine_alcohol_range", class_type="Red Wine", alcohol="Alcohol 11% to 14% by volume") is Verdict.PASS
    assert verdict("wine_alcohol_range", class_type="Red Wine", alcohol="Alcohol 10% to 14% by volume") is Verdict.FAIL
    assert verdict("wine_alcohol_range", class_type="Dessert Wine", alcohol="Alcohol 17% to 19% by volume") is Verdict.PASS
    assert verdict("wine_alcohol_range", class_type="Dessert Wine", alcohol="Alcohol 16% to 19% by volume") is Verdict.FAIL


def test_1f_table_wine_over_14_fails():
    assert verdict("table_wine_alcohol_limit", class_type="Red Table Wine", alcohol="Alc. 14.5% by Vol.") is Verdict.FAIL
    assert verdict("table_wine_alcohol_limit", class_type="Light White Wine", alcohol="Alc. 11% by Vol.") is Verdict.PASS
    assert verdict("table_wine_alcohol_limit", class_type="Red Table Wine",
                   alcohol="Alcohol 12% to 15% by volume") is Verdict.FAIL
    assert verdict("table_wine_alcohol_limit", class_type="Zinfandel", alcohol="Alc. 15.5% by Vol.") is None


def test_1g_malt_tenths():
    kw = dict(class_type="India Pale Ale", net="12 FL OZ")
    assert verdict("malt_alcohol_precision", alcohol="6.25% ALC/VOL", **kw) is Verdict.FAIL
    assert verdict("malt_alcohol_precision", alcohol="6.2% ALC/VOL", **kw) is Verdict.PASS
    assert verdict("malt_alcohol_precision", alcohol="0.45% ALC/VOL", **kw) is Verdict.PASS


def test_1h_low_alcohol_term():
    kw = dict(net="12 FL OZ")
    assert verdict("malt_low_alcohol_term", class_type="Low Alcohol Lager", alcohol="3.2% ALC/VOL", **kw) is Verdict.FAIL
    assert verdict("malt_low_alcohol_term", class_type="Reduced Alcohol Lager", alcohol="2.4% ALC/VOL", **kw) is Verdict.PASS
    assert verdict("malt_low_alcohol_term", class_type="Lager Beer", alcohol="3.2% ALC/VOL", **kw) is None


# --- item 2 ------------------------------------------------------------------------------


def test_2a_class_type_against_the_application():
    assert verdict("class_type_matches_application") is Verdict.PASS
    assert verdict("class_type_matches_application", class_type=None) is Verdict.NEEDS_REVIEW
    assert verdict("class_type_matches_application", class_type="Cabernet Sauvignon",
                   app_class="Red Wine", alcohol="Alc. 13% by Vol.") is Verdict.NEEDS_REVIEW
    assert verdict("class_type_matches_application", class_type="Red Table Wine",
                   app_class="Straight Rye Whiskey") is Verdict.FAIL


def test_2b_net_contents_missing_is_held():
    assert verdict("net_contents_stated", net=None) is Verdict.NEEDS_REVIEW
    assert verdict("net_contents_stated") is Verdict.PASS


@pytest.mark.parametrize("cls,net,expected", [
    ("Vodka", "750 mL", Verdict.PASS), ("Vodka", "1.75 L", Verdict.PASS), ("Vodka", "1 L", Verdict.PASS),
    ("Vodka", "800 mL", Verdict.FAIL), ("Vodka", "473 mL", Verdict.FAIL),
    ("Red Wine", "473 mL", Verdict.PASS), ("Red Wine", "5 L", Verdict.PASS), ("Red Wine", "4.5 L", Verdict.FAIL),
    ("Red Wine", "650 mL", Verdict.FAIL), ("Red Wine", "20 L", None),
    ("Junmai Sake", "650 mL", None),
])
def test_2c_standard_of_fill(cls, net, expected):
    assert verdict("standard_of_fill", class_type=cls, net=net, alcohol="Alc. 13% by Vol.") is expected


def test_2c_is_not_applied_to_malt():
    findings, _ = run(class_type="Lager Beer", net="12 FL OZ", alcohol="5.0% ALC/VOL")
    assert "standard_of_fill" not in findings


def test_2d_units():
    assert verdict("net_contents_units", class_type="Lager Beer", net="355 mL", alcohol="5.0% ALC/VOL") is Verdict.FAIL
    assert verdict("net_contents_units", class_type="Lager Beer", net="12 FL OZ (355 mL)", alcohol="5.0% ALC/VOL") is Verdict.PASS
    assert verdict("net_contents_units", net="25.4 FL OZ") is Verdict.NEEDS_REVIEW
    assert verdict("net_contents_units") is Verdict.PASS


@pytest.mark.parametrize("net,fl_oz", [
    # NIST Handbook 44 (2026), Appendix C: 1 liquid pint = 16 fl oz (C-15);
    # 2 pints = 1 quart, 4 quarts = 1 gallon (C-6).
    ("1 PINT", 16), ("1 QUART", 32), ("1 GALLON", 128), ("1/2 GALLON", 64),
    ("2 QUARTS 1 PINT 4 FL OZ", 84),
])
def test_us_measure_converts_by_handbook_44(net, fl_oz):
    assert parse_net_contents(net).us_fl_oz == fl_oz


@pytest.mark.parametrize("net,ok", [
    ("12 FL OZ", True), ("1/2 PINT", True), ("1 PINT", True), ("16 FL OZ", False),
    ("22 FL OZ", False), ("1 PINT 6 FL OZ", True), ("3/4 QUART", True), ("1 QUART", True),
    ("32 FL OZ", False), ("2 PINTS", False), ("1/2 GALLON", True), ("2 QUARTS 1 PINT", True),
    ("1 GALLON", True), ("5 GALLONS", True), ("2/4 GALLON", False), ("1 1/2 GALLONS", True),
    ("40 FL OZ", False), ("1 QUART 8 FL OZ", True),
])
def test_2e_malt_form(net, ok):
    assert (malt_form_problem(parse_net_contents(net)) is None) is ok
    expected = Verdict.PASS if ok else Verdict.FAIL
    assert verdict("malt_net_contents_form", class_type="Lager Beer", net=net, alcohol="5.0% ALC/VOL") is expected


def test_2f_wine_us_equivalent():
    kw = dict(class_type="Red Wine", alcohol="Alc. 13% by Vol.")
    assert verdict("wine_us_equivalent", net="750 mL (25.4 FL. OZ.)", **kw) is Verdict.PASS
    assert verdict("wine_us_equivalent", net="750 mL (25.3 FL. OZ.)", **kw) is Verdict.FAIL
    assert verdict("wine_us_equivalent", net="750 mL", **kw) is None


def test_2g_name_address_missing_is_held():
    assert verdict("name_address_stated", name_address=None) is Verdict.NEEDS_REVIEW


def test_2h_phrase():
    wine = dict(class_type="Red Wine", alcohol="Alc. 13% by Vol.")
    assert verdict("name_address_phrase", name_address="Copper Harrow Distillery, Bardstown, KY") is Verdict.NEEDS_REVIEW
    assert verdict("name_address_phrase", name_address="Distilled and Bottled by X, Bardstown, KY") is Verdict.PASS
    assert verdict("name_address_phrase", name_address="Cellared by X, Napa, CA", **wine) is Verdict.NEEDS_REVIEW
    assert verdict("name_address_phrase", name_address="Vinted and bottled by X, Napa, CA", **wine) is Verdict.PASS
    assert verdict("name_address_phrase", class_type="Stout", net="12 FL OZ", alcohol="5.0% ALC/VOL",
                   name_address="Lantern Shoal Brewing, Portland, OR") is Verdict.PASS
    assert verdict("name_address_phrase", source="imported", name_address="Bottled by X, Cork, Ireland") is Verdict.NEEDS_REVIEW
    assert verdict("name_address_phrase", source="imported", name_address="Imported by X, New York, NY") is Verdict.PASS


def test_2i_state():
    assert verdict("name_address_city_state", name_address="Bottled by X, Bardstown, Kentucky") is Verdict.PASS
    assert verdict("name_address_city_state", name_address="Bottled by X, Bardstown, KY 40004") is Verdict.PASS
    assert verdict("name_address_city_state", name_address="Bottled by X, San Juan, PR") is Verdict.PASS
    assert verdict("name_address_city_state", name_address="Bottled by X, Bardstown") is Verdict.NEEDS_REVIEW
    # "Oregon" is in the bottler's name, not its address: no State is given.
    assert verdict("name_address_city_state", name_address="Bottled by Oregon Trail Co, Paris") is Verdict.NEEDS_REVIEW
    assert verdict("name_address_city_state", name_address="Bottled IN Paris OR nowhere") is Verdict.NEEDS_REVIEW


def test_2j_applicant():
    assert verdict("name_matches_applicant") is Verdict.NOT_EVALUABLE
    assert verdict("name_matches_applicant", applicant="Copper Harrow Distillery, LLC") is Verdict.PASS
    assert verdict("name_matches_applicant", applicant="Thornbury Vale Spirits") is Verdict.NEEDS_REVIEW


def test_2k_country_of_origin():
    assert verdict("country_of_origin_stated") is Verdict.NOT_EVALUABLE
    assert verdict("country_of_origin_stated", source="domestic") is None
    imported = dict(source="imported", name_address="Imported by X, New York, NY")
    assert verdict("country_of_origin_stated", **imported) is Verdict.NEEDS_REVIEW
    assert verdict("country_of_origin_stated", country="Product of France", origin="France", **imported) is Verdict.PASS
    assert verdict("country_of_origin_stated", country="Product of Italy", origin="France", **imported) is Verdict.NEEDS_REVIEW


# --- the legibility gate -----------------------------------------------------------------


def test_a_fail_on_an_unread_class_type_is_held():
    """The table-wine fail rests on the class and type too: when the scan
    does not corroborate that field, the fail is held, not shown."""
    lines = [OcrLine(text=t, confidence=0.99, box=((0, 0), (1, 0), (1, 1), (0, 1)))
             for t in ("Copper Harrow", "Some Other Words", "Alc. 14.5% by Vol.", "750 mL", WARNING,
                       "Bottled by Copper Harrow Distillery, Bardstown, KY")]
    findings, _ = run(class_type="Red Table Wine", alcohol="Alc. 14.5% by Vol.", ocr=lines)
    assert findings["table_wine_alcohol_limit"].verdict is Verdict.NEEDS_REVIEW


def test_old_extractions_without_the_new_fields_still_load():
    old = {"brand_name": {"verbatim": "A", "found": True, "value": "A"}}
    for name in ("class_type", "alcohol_content", "net_contents", "government_warning"):
        old[name] = {"verbatim": None, "found": False, "value": None}
    extraction = Extraction.model_validate(old)
    assert extraction.name_address.found is False

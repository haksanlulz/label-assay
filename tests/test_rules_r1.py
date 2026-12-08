"""Net contents, alcohol and address rules: cases a review found the rules got
wrong. Each regulation quoted is from the eCFR text of title 27 as of
2026-12-04; the fluid ounce in milliliters is NIST Handbook 44 (2026),
Appendix C, page C-16."""
from __future__ import annotations

from decimal import Decimal

import pytest
from test_class_rules import WARNING, run

from label_assay.domain.models import Verdict
from label_assay.extract.ocr import OcrLine
from label_assay.text.numbers import read_alcohol_content
from label_assay.text.volume import parse_net_contents

BOX = ((0, 0), (1, 0), (1, 1), (0, 1))
ADDRESS = "Bottled by Copper Harrow Distillery, Bardstown, KY"


def ocr(*texts):
    return [OcrLine(text=t, confidence=0.99, box=BOX) for t in texts]


def verdict_of(rule_id, **kw):
    findings, _ = run(**kw)
    return findings[rule_id].verdict if rule_id in findings else None


# --- the scan must show what a failure rests on --------------------------------------


def test_a_net_contents_the_scan_did_not_read_is_held_not_failed():
    lines = ocr("Copper Harrow", "Vodka", "40% Alc./Vol. (80 Proof)", "750 mL", WARNING, ADDRESS)
    assert verdict_of("standard_of_fill", net="7000 mL", ocr=lines) is Verdict.NEEDS_REVIEW


def test_a_net_contents_the_scan_read_still_fails():
    lines = ocr("Copper Harrow", "Vodka", "40% Alc./Vol. (80 Proof)", "740 mL", WARNING, ADDRESS)
    assert verdict_of("standard_of_fill", net="740 mL", ocr=lines) is Verdict.FAIL


def test_a_light_wine_designation_the_scan_did_not_show_is_held():
    lines = ocr("Copper Harrow", "White Wine", "Alc. 15% by Vol.", "750 mL", WARNING, ADDRESS)
    got = verdict_of("table_wine_alcohol_limit", class_type="Light White Wine", alcohol="Alc. 15% by Vol.", ocr=lines)
    assert got is Verdict.NEEDS_REVIEW


def test_a_light_wine_designation_the_scan_showed_fails():
    lines = ocr("Copper Harrow", "Light White Wine", "Alc. 15% by Vol.", "750 mL", WARNING, ADDRESS)
    got = verdict_of("table_wine_alcohol_limit", class_type="Light White Wine", alcohol="Alc. 15% by Vol.", ocr=lines)
    assert got is Verdict.FAIL


def test_a_low_alcohol_term_the_scan_did_not_show_is_held():
    lines = ocr("Copper Harrow", "Lager", "3.2% ALC/VOL", "12 FL OZ", WARNING, ADDRESS)
    got = verdict_of("malt_low_alcohol_term", class_type="Low Alcohol Lager", alcohol="3.2% ALC/VOL",
                     net="12 FL OZ", ocr=lines)
    assert got is Verdict.NEEDS_REVIEW


def test_extra_decimal_places_the_scan_did_not_show_are_held():
    lines = ocr("Copper Harrow", "Stout", "6.2% ALC/VOL", "12 FL OZ", WARNING, ADDRESS)
    got = verdict_of("malt_alcohol_precision", class_type="Stout", alcohol="6.20% ALC/VOL", net="12 FL OZ", ocr=lines)
    assert got is Verdict.NEEDS_REVIEW


def test_extra_decimal_places_the_scan_showed_fail():
    lines = ocr("Copper Harrow", "Stout", "6.20% ALC/VOL", "12 FL OZ", WARNING, ADDRESS)
    got = verdict_of("malt_alcohol_precision", class_type="Stout", alcohol="6.20% ALC/VOL", net="12 FL OZ", ocr=lines)
    assert got is Verdict.FAIL


# --- alcohol content -------------------------------------------------------------------


@pytest.mark.parametrize("text", ["Alcohol by volume 4.25 percent", "Alcohol by volume: 4.25 percent",
                                  "4.25 percent alcohol by volume"])
def test_the_word_orders_7_65_allows_are_read(text):
    # 7.65(b)(3)(i): "Alcohol __ percent by volume", "__ percent alcohol by
    # volume", "Alcohol by volume: __ percent".
    assert read_alcohol_content(text).content.abv == Decimal("4.25")
    assert verdict_of("malt_alcohol_precision", class_type="Stout", net="12 FL OZ", alcohol=text) is Verdict.FAIL


def test_under_half_a_percent_thousandths_are_too_precise():
    # 7.65(b)(2): under 0.5%, the nearest tenth or the nearest hundredth.
    got = verdict_of("malt_alcohol_precision", class_type="Stout", net="12 FL OZ", alcohol="0.456% ALC/VOL")
    assert got is Verdict.FAIL
    ok = verdict_of("malt_alcohol_precision", class_type="Stout", net="12 FL OZ", alcohol="0.45% ALC/VOL")
    assert ok is Verdict.PASS


@pytest.mark.parametrize("text", ["Alcohol 13% to 15% by volume", "Alcohol 15% to 17% by volume",
                                  "Alcohol 20% to 22% by volume"])
def test_a_wine_range_may_not_straddle_a_limit(text):
    # 4.36(c): no range that overlaps a prescribed limitation on the alcohol
    # content of a class, type or taxable grade (14% here; 16, 21 and 24 for
    # the tax grades of 26 U.S.C. 5041(b)).
    assert verdict_of("wine_alcohol_range", class_type="Red Wine", alcohol=text) is Verdict.FAIL


@pytest.mark.parametrize("text", ["Alcohol 11% to 14% by volume", "Alcohol 14.1% to 16% by volume"])
def test_a_wine_range_inside_a_bracket_passes(text):
    assert verdict_of("wine_alcohol_range", class_type="Red Wine", alcohol=text) is Verdict.PASS


# --- net contents ----------------------------------------------------------------------


def test_a_zero_denominator_is_not_a_crash():
    findings, report = run(class_type="Stout", net="1/0 PINT", alcohol="5.0% ALC/VOL")
    assert findings["net_contents_units"].verdict is Verdict.NEEDS_REVIEW


@pytest.mark.parametrize("net", ["not legible", "seven fifty"])
def test_a_net_contents_with_no_volume_read_is_held(net):
    findings, report = run(net=net)
    assert findings["net_contents_units"].verdict is Verdict.NEEDS_REVIEW
    assert report.verdict is not Verdict.PASS


def test_a_leading_point_decimal_is_read():
    assert parse_net_contents(".80 L").metric_ml == (Decimal("800.00"),)
    assert verdict_of("standard_of_fill", net=".80 L") is Verdict.FAIL


def test_a_fraction_before_a_metric_unit_is_not_a_volume():
    assert parse_net_contents("1/2 L").metric_ml == ()
    findings, report = run(net="1/2 L")
    assert "standard_of_fill" not in findings
    assert findings["net_contents_units"].verdict is Verdict.NEEDS_REVIEW


def test_centiliters_alone_are_not_the_required_statement():
    # 5.70(a): centiliters may appear in addition to liters or milliliters.
    assert verdict_of("net_contents_units", net="75 cL") is Verdict.FAIL
    assert verdict_of("net_contents_units", net="750 mL (75 cL)") is Verdict.PASS


@pytest.mark.parametrize("net,expected", [("0.75 L", Verdict.FAIL), ("750 mL", Verdict.PASS),
                                          ("1500 mL", Verdict.FAIL), ("1.5 L", Verdict.PASS)])
def test_wine_is_stated_in_the_unit_of_its_standard(net, expected):
    # 4.37(a), 4.72(a): the standard's manner and form; milliliters under a
    # liter, liters from one liter up.
    got = verdict_of("net_contents_units", class_type="Red Wine", alcohol="Alcohol 13% by volume", net=net)
    assert got is expected


def test_bare_ounces_on_malt_are_held():
    # 7.70(a)(1): fluid ounces; "OZ" alone may be weight.
    got = verdict_of("malt_net_contents_form", class_type="Stout", net="12 OZ", alcohol="5% ALC/VOL")
    assert got is Verdict.NEEDS_REVIEW


def test_a_wine_equivalent_not_in_fluid_ounces_fails():
    # 4.37(b)(2)-(3): "in fluid ounces only".
    got = verdict_of("wine_us_equivalent", class_type="Red Wine", alcohol="Alcohol 13% by volume",
                     net="750 mL (1 PINT)")
    assert got is Verdict.FAIL


@pytest.mark.parametrize("net,expected", [("6 L (999 FL OZ)", Verdict.FAIL), ("6 L (203 FL OZ)", Verdict.PASS),
                                          ("4 L (135 FL OZ)", Verdict.PASS), ("4 L (135.3 FL OZ)", Verdict.FAIL)])
def test_a_wine_equivalent_off_the_table_is_computed(net, expected):
    # 4.37(b)(3): 100 fluid ounces and over to the nearest whole ounce
    # ("6 liters (203 fl. oz.)"). 4000 / 29.57353 = 135.26.
    got = verdict_of("wine_us_equivalent", class_type="Red Wine", alcohol="Alcohol 13% by volume", net=net)
    assert got is expected


def test_every_metric_volume_is_checked():
    assert verdict_of("standard_of_fill", net="750 mL (800 mL)") is Verdict.FAIL
    assert verdict_of("standard_of_fill", net="750 mL (1 L)") is Verdict.NEEDS_REVIEW


def test_every_fluid_ounce_equivalent_is_checked():
    got = verdict_of("wine_us_equivalent", class_type="Red Wine", alcohol="Alcohol 13% by volume",
                     net="750 mL (25.4 FL OZ / 99 FL OZ)")
    assert got is Verdict.FAIL


# --- name and address ------------------------------------------------------------------


@pytest.mark.parametrize("address", ["Bottled by X, KY", "Bottled by Oregon Trail Co, Paris",
                                     "Bottled by Kentucky Spirits, KY"])
def test_a_state_with_no_city_is_held(address):
    assert verdict_of("name_address_city_state", name_address=address) is Verdict.NEEDS_REVIEW


@pytest.mark.parametrize("address", [
    "Bottled by Copper Harrow Distillery, Bardstown, KY",
    "Bottled by Acme Spirits, Louisville KY 40202",
    "Imported by Acme Co., New York, NY",
    "Distilled and Bottled by Tamsin Row Distilling Co., Albany, New York",
    "Bottled by Acme, Inc., 123 Main St., Louisville, KY",
])
def test_a_city_and_state_pass(address):
    assert verdict_of("name_address_city_state", name_address=address) is Verdict.PASS


@pytest.mark.parametrize("address,expected", [
    ("Imported wine, X, New York, NY", Verdict.NEEDS_REVIEW),
    ("Imported by Acme Co., New York, NY", Verdict.PASS),
    ("Imported exclusively by Acme Co., New York, NY", Verdict.PASS),
    ("Imported and bottled by Acme Co., New York, NY", Verdict.PASS),
    ("Importer: Acme Co., New York, NY", Verdict.PASS),
])
def test_the_importer_phrase_is_followed_by_a_name(address, expected):
    # 4.35(b)(1)(i): "imported by" or a similar phrase, followed by the name.
    got = verdict_of("name_address_phrase", source="imported", country="Product of France", origin="France",
                     name_address=address)
    assert got is expected


# --- country of origin with no origin filed --------------------------------------------


@pytest.mark.parametrize("country, expected", [
    ("Product of unknown", Verdict.NEEDS_REVIEW),
    ("Product of Atlantis", Verdict.NEEDS_REVIEW),
    ("Product of France", Verdict.PASS),
    ("Product of the Republic of Korea", Verdict.PASS),
    ("Product of Cote d'Ivoire", Verdict.PASS),
    ("Product of Türkiye", Verdict.PASS),
    ("Product of Nigeria", Verdict.PASS),
    # The source writes some short forms inverted ("Korea, South"); a label
    # prints them in normal order, with or without "The".
    ("Product of South Korea", Verdict.PASS),
    ("Product of North Korea", Verdict.PASS),
    ("Product of The Bahamas", Verdict.PASS),
    ("Product of Bahamas", Verdict.PASS),
    ("Product of The Gambia", Verdict.PASS),
    # Names the source does not give still go to review.
    ("Product of Korea", Verdict.NEEDS_REVIEW),
    ("Product of Scotland", Verdict.NEEDS_REVIEW),
    ("Product of Holland", Verdict.NEEDS_REVIEW),
    ("Product of England", Verdict.NEEDS_REVIEW),
    ("Made in the PRC", Verdict.NEEDS_REVIEW),
])
def test_with_no_origin_filed_the_country_read_must_be_a_listed_state(country, expected):
    # 19 CFR 134.11: the English name of the country. With nothing filed to
    # compare against, only a name on the State Department list passes.
    got = verdict_of("country_of_origin_stated", source="imported", country=country, origin="")
    assert got is expected


def test_a_filed_origin_still_decides_when_present():
    got = verdict_of("country_of_origin_stated", source="imported", country="Product of Scotland", origin="Scotland")
    assert got is Verdict.PASS

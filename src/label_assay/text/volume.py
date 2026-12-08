"""Parse net contents statements: metric volumes and U.S. customary measures.

Every table below is copied from the regulation it is named after, read in the
eCFR text of title 27 as of 2026-12-04. The relations between the U.S. units
(16 fluid ounces to the pint, 2 pints to the quart, 4 quarts to the gallon) are
from NIST Handbook 44, 2026 edition, Appendix C, pages C-6 ("Units of Liquid
Volume") and C-15 ("Units of Capacity or Volume - Liquid Volume Measure"):
part 7 defines the gallon (27 CFR 7.1) and calls the other measures its
subdivisions without printing them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from math import gcd

# 27 CFR 5.203(a): the 25 authorized standards of fill for distilled spirits, in mL.
SPIRITS_STANDARDS_ML = frozenset(Decimal(v) for v in (
    3750, 3000, 2000, 1800, 1750, 1500, 1000, 945, 900, 750, 720, 710, 700,
    570, 500, 475, 375, 355, 350, 331, 250, 200, 187, 100, 50,
))
# 27 CFR 4.72(a): the 25 authorized standards of fill for wine, in mL. Over
# 3 liters, 4.72(b) allows 4 liters and up in even liters.
WINE_STANDARDS_ML = frozenset(Decimal(v) for v in (
    3000, 2250, 1800, 1500, 1000, 750, 720, 700, 620, 600, 568, 550, 500,
    473, 375, 360, 355, 330, 300, 250, 200, 187, 180, 100, 50,
))
# 27 CFR 4.70(b)(2): the wine standards do not apply at 18 liters and over.
WINE_STANDARDS_STOP_ML = Decimal(18000)
# 27 CFR 4.37(b)(1), table 1: the U.S. equivalent, in fluid ounces, of each
# metric standard of fill for wine, as it must be shown when shown.
WINE_US_EQUIVALENT_FL_OZ = {Decimal(ml): Decimal(oz) for ml, oz in (
    (3000, "101"), (2250, "76.1"), (1800, "60.9"), (1500, "50.7"), (1000, "33.8"),
    (750, "25.4"), (720, "24.3"), (700, "23.7"), (620, "21.0"), (600, "20.3"),
    (568, "19.2"), (550, "18.6"), (500, "16.9"), (473, "16"), (375, "12.7"),
    (360, "12.2"), (355, "12.0"), (330, "11.2"), (300, "10.1"), (250, "8.5"),
    (200, "6.8"), (187, "6.3"), (180, "6.1"), (100, "3.4"), (50, "1.7"),
)}

# NIST Handbook 44 (2026), Appendix C, p. C-6 and p. C-15.
FL_OZ_PER_PINT = 16
PINTS_PER_QUART = 2
QUARTS_PER_GALLON = 4
FL_OZ_PER_QUART = FL_OZ_PER_PINT * PINTS_PER_QUART
FL_OZ_PER_GALLON = FL_OZ_PER_QUART * QUARTS_PER_GALLON
# NIST Handbook 44 (2026), Appendix C, p. C-16: 1 fluid ounce = 29.573 53 mL.
ML_PER_FL_OZ = Decimal("29.57353")
# 27 CFR 4.37(b)(2)-(3): under 100 fluid ounces to the nearest tenth, from 100
# up to the nearest whole fluid ounce.
WINE_WHOLE_FL_OZ_FROM = Decimal(100)

# A number, or a decimal with no leading digit (".80 L").
_NUMBER = r"(?:\d+(?:[.,]\d+)?|[.,]\d+)"
# The lookbehind also refuses a slash, so the "2" of "1/2 L" is not a volume.
_METRIC = re.compile(
    rf"(?<![\d.,/])(?P<n>{_NUMBER})\s*"
    r"(?P<unit>ml|milliliters?|millilitres?|cl|centiliters?|centilitres?|l|liters?|litres?)\.?(?![a-z])",
    re.IGNORECASE,
)
_METRIC_FACTOR = {"ml": 1, "cl": 10, "l": 1000}
# A whole number, a decimal, a fraction "3/4", or a mixed number "1 1/2". A
# fraction's denominator is never zero.
_DENOMINATOR = r"0*[1-9]\d*"
_AMOUNT = rf"(?:\d+\s+\d+/{_DENOMINATOR}|\d+/{_DENOMINATOR}|\d+(?:\.\d+)?)"
_US = re.compile(
    rf"(?<![\d./])(?P<n>{_AMOUNT})\s*"
    r"(?P<unit>fl\.?\s*oz|fluid\s+ounces?|ounces?|oz|pints?|pt|quarts?|qt|gallons?|gal)\.?(?![a-z])",
    re.IGNORECASE,
)


def _metric_unit(word: str) -> str:
    word = word.lower()
    if word.startswith("m"):
        return "ml"
    if word.startswith("c"):
        return "cl"
    return "l"


def _us_unit(word: str) -> str:
    word = word.lower()
    if word.startswith(("fl", "ou", "oz")):
        return "fl_oz"
    if word.startswith("p"):
        return "pint"
    if word.startswith("q"):
        return "quart"
    return "gallon"


@dataclass(frozen=True)
class UsPart:
    amount: Fraction
    unit: str           # fl_oz | pint | quart | gallon
    written: str        # the amount as printed, for the lowest-terms check
    # "OZ" or "ounces" with no "fluid": counted as fluid ounces, but the label
    # may mean weight, so a check that needs fluid ounces holds it for a person.
    bare_ounces: bool = False


@dataclass(frozen=True)
class NetContents:
    metric_ml: tuple[Decimal, ...]
    us_parts: tuple[UsPart, ...]
    # The unit each metric volume was printed in, in the same order: ml, cl or l.
    metric_units: tuple[str, ...] = ()

    @property
    def stated_ml(self) -> tuple[Decimal, ...]:
        """The volumes printed in liters or milliliters. Centiliters may only
        accompany one of these (27 CFR 5.70(a))."""
        return tuple(ml for ml, unit in zip(self.metric_ml, self.metric_units) if unit != "cl")

    @property
    def us_fl_oz(self) -> Fraction | None:
        if not self.us_parts:
            return None
        per = {"fl_oz": 1, "pint": FL_OZ_PER_PINT, "quart": FL_OZ_PER_QUART, "gallon": FL_OZ_PER_GALLON}
        return sum((part.amount * per[part.unit] for part in self.us_parts), Fraction(0))


def _fraction(text: str) -> Fraction:
    parts = text.split()
    return sum((Fraction(p) for p in parts), Fraction(0))


def parse_net_contents(text: str | None) -> NetContents:
    """Every metric volume and every U.S. measure in a net contents statement."""
    text = text or ""
    metric = [(Decimal(m.group("n").replace(",", ".")), _metric_unit(m.group("unit")))
              for m in _METRIC.finditer(text)]
    us = tuple(
        UsPart(_fraction(m.group("n")), _us_unit(m.group("unit")), m.group("n"),
               bare_ounces=m.group("unit").lower().startswith(("ou", "oz")))
        for m in _US.finditer(text)
    )
    return NetContents(metric_ml=tuple(n * _METRIC_FACTOR[unit] for n, unit in metric), us_parts=us,
                       metric_units=tuple(unit for _n, unit in metric))


def wine_us_equivalent(ml: Decimal) -> Decimal:
    """The U.S. equivalent of a wine volume as 4.37(b) prescribes it: table 1
    for its sizes, otherwise computed, to the tenth under 100 fluid ounces and
    to the whole ounce from 100 up."""
    if ml in WINE_US_EQUIVALENT_FL_OZ:
        return WINE_US_EQUIVALENT_FL_OZ[ml]
    fl_oz = ml / ML_PER_FL_OZ
    step = Decimal(1) if fl_oz >= WINE_WHOLE_FL_OZ_FROM else Decimal("0.1")
    return fl_oz.quantize(step, rounding=ROUND_HALF_UP)


def _lowest_terms(part: UsPart) -> bool:
    """27 CFR 7.70(b): every fraction in its lowest terms ("1/2", not "2/4")."""
    for piece in part.written.split():
        if "/" in piece:
            num, den = (int(x) for x in piece.split("/"))
            if gcd(num, den) != 1:
                return False
    return True


def malt_form_problem(net: NetContents) -> str | None:
    """Why a malt beverage's U.S. measure is not in the form 27 CFR 7.70(a)-(b)
    prescribes, or None when it is. Expects at least one U.S. part."""
    parts = net.us_parts
    total = net.us_fl_oz
    assert total is not None
    units = [part.unit for part in parts]
    unit_set = set(units)
    if len(units) != len(unit_set):
        return "the same unit is stated twice"
    for part in parts:
        if not _lowest_terms(part):
            return f"the fraction {part.written} is not in its lowest terms (7.70(b))"

    def amounts(unit: str) -> Fraction:
        return next((p.amount for p in parts if p.unit == unit), Fraction(0))

    if total == FL_OZ_PER_PINT:
        return None if units == ["pint"] and amounts("pint") == 1 else "one pint must be stated as \"1 pint\" (7.70(a)(2))"
    if total == FL_OZ_PER_QUART:
        return None if units == ["quart"] and amounts("quart") == 1 else "one quart must be stated as \"1 quart\" (7.70(a)(2))"
    if total == FL_OZ_PER_GALLON:
        return None if units == ["gallon"] and amounts("gallon") == 1 else "one gallon must be stated as \"1 gallon\" (7.70(a)(2))"
    if total < FL_OZ_PER_PINT:
        if unit_set == {"fl_oz"} or (unit_set == {"pint"} and amounts("pint") < 1):
            return None
        return "less than one pint must be stated in fluid ounces or fractions of a pint (7.70(a)(1))"
    if total < FL_OZ_PER_QUART:
        if unit_set == {"quart"} and amounts("quart") < 1:
            return None
        if unit_set == {"pint", "fl_oz"} and amounts("pint") == 1 and amounts("fl_oz") < FL_OZ_PER_PINT:
            return None
        return ("between one pint and one quart must be stated in fractions of a quart, "
                "or in pints and fluid ounces (7.70(a)(3))")
    if total < FL_OZ_PER_GALLON:
        if unit_set == {"gallon"} and amounts("gallon") < 1:
            return None
        whole = all(p.amount.denominator == 1 for p in parts if p.unit in ("quart", "pint"))
        if (unit_set <= {"quart", "pint", "fl_oz"} and whole and amounts("quart") < QUARTS_PER_GALLON
                and amounts("pint") < PINTS_PER_QUART and amounts("fl_oz") < FL_OZ_PER_PINT):
            return None
        return ("between one quart and one gallon must be stated in fractions of a gallon, "
                "or in quarts, pints and fluid ounces (7.70(a)(4))")
    if unit_set == {"gallon"}:
        return None
    return "more than one gallon must be stated in gallons and fractions of a gallon (7.70(a)(5))"

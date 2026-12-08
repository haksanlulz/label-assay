"""The form of an alcohol content statement, per class.

Spirits, 27 CFR 5.65(b)(2)-(3), and malt, 7.65(b)(3)-(4), allow three word
orders ("Alcohol __ percent by volume", "__ percent alcohol by volume",
"Alcohol by volume __ percent") with four short forms: "alc", "%", "/" for
"by", and "vol"; words may sit in parentheses and short forms may carry a
period. Wine, 4.36(b), allows "Alcohol __% by volume" (or a range, "Alcohol
__% to __% by volume") "or similar appropriate phrase", with only "alc" and
"vol" as short forms, and a percentage by volume "and not otherwise".

A statement that does not fit is not failed: "similar appropriate phrase" is a
person's call, so it is held. Only a wine statement in proof fails.
"""

from __future__ import annotations

import re
from decimal import Decimal

from label_assay.text.numbers import decimal_commas

_PROOF = re.compile(r"(?<![a-z])(\d+(?:\.\d+)?\s*)?(?:°\s*)?proof(?![a-z])", re.IGNORECASE)
# "Alcohol 12% to 14% by volume", "Alc. 12 - 14% by vol."
_RANGE = re.compile(
    r"(?<![\d.])(?P<low>\d{1,2}(?:\.\d+)?)\s*(?:%|percent)?\s*(?:to|-|–)\s*"
    r"(?P<high>\d{1,2}(?:\.\d+)?)\s*(?:%|percent)",
    re.IGNORECASE,
)


def read_range(text: str | None) -> tuple[Decimal, Decimal] | None:
    """The minimum and maximum of a range statement, or None when there is none."""
    match = _RANGE.search(decimal_commas(text or ""))
    if not match:
        return None
    low, high = Decimal(match.group("low")), Decimal(match.group("high"))
    return (low, high) if low < high else None


def has_proof(text: str | None) -> bool:
    return bool(_PROOF.search(text or ""))


def _canonical(text: str, *, slash_is_by: bool) -> str:
    s = decimal_commas(text).lower()
    s = _PROOF.sub(" ", s)            # proof may accompany a spirits statement, 5.65(b)(1)(i)
    s = re.sub(r"[()\"“”]", " ", s)
    s = re.sub(r"(?<=[a-z])\.", " ", s)  # periods after short forms
    s = re.sub(r"\balcohol\b", "alc", s)
    s = re.sub(r"\bvolume\b", "vol", s)
    s = re.sub(r"\bpercent\b", "%", s)
    if slash_is_by:
        s = s.replace("/", " by ")
    s = re.sub(r"\d+(?:\.\d+)?", "N", s)
    s = re.sub(r"\s*%", "%", s)
    s = re.sub(r"[,:;]", " ", s)
    return " ".join(s.split())


_SPIRITS_MALT_FORMS = frozenset({"alc N% by vol", "N% alc by vol", "alc by vol N%"})
_WINE_FORMS = frozenset({
    "alc N% by vol", "N% alc by vol", "alc by vol N%",
    "alc N% to N% by vol", "alc N%-N% by vol", "alc N to N% by vol", "N% to N% alc by vol",
})


def form_problem(text: str, beverage_class: str) -> tuple[str, bool] | None:
    """(why the statement does not fit its class's forms, whether that is a
    failure rather than a person's call), or None when it fits."""
    if beverage_class == "wine":
        if has_proof(text):
            return ("a wine's alcohol content is stated as a percentage by volume and not "
                    "otherwise (4.36(b)), and this one states proof", True)
        if "/" in text:
            return ("the statement uses \"/\", which 4.36(b) does not list among a wine's short "
                    "forms (only \"alc\" and \"vol\"); a person should decide whether it is a "
                    "\"similar appropriate phrase\"", False)
        canon = _canonical(text, slash_is_by=False)
        if canon in _WINE_FORMS:
            return None
        return (f"\"{text.strip()}\" is not in the form \"Alcohol __% by volume\" (4.36(b)); a person "
                "should decide whether it is a \"similar appropriate phrase\"", False)
    canon = _canonical(text, slash_is_by=True)
    if canon in _SPIRITS_MALT_FORMS:
        return None
    section = "5.65(b)(2)-(3)" if beverage_class == "spirits" else "7.65(b)(3)-(4)"
    return (f"\"{text.strip()}\" is not one of the forms {section} allows (for example "
            "\"40% alc/vol\" or \"Alc. 40 percent by vol.\")", False)

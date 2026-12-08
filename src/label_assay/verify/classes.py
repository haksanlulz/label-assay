"""Which of the three commodities a class and type designation names."""

from __future__ import annotations

import importlib.resources as resources
import re
import unicodedata
from functools import lru_cache

_SPIRIT_WORDS = frozenset({
    "whisky", "whiskey", "whiskies", "bourbon", "scotch", "vodka", "gin", "rum", "tequila", "mezcal",
    "brandy", "cognac", "pisco", "grappa", "liqueur", "cordial", "schnapps", "spirits",
})
_WINE_WORDS = frozenset({"wine", "port", "sherry", "vermouth", "madeira", "champagne", "cider", "mead", "sake"})
_MALT_WORDS = frozenset({"beer", "ale", "lager", "porter", "stout", "malt", "pilsner", "pils"})


def recognized_class(class_type: str | None) -> str | None:
    """spirits, wine or malt, from whole words of the class and type; None when
    no word names one.

    Whole words, because "port" is inside "Porter" and "Imported", and "ale"
    inside most of the dictionary. Spirit words win, because spirits are
    routinely described by what they were made from or aged in: "Single Malt
    Scotch Whisky", "Sherry Cask Bourbon"."""
    words = set(re.findall(r"[a-z]+", (class_type or "").lower()))
    words |= {word[:-1] for word in words if word.endswith("s")}
    if words & _SPIRIT_WORDS:
        return "spirits"
    if words & _WINE_WORDS:
        return "wine"
    if words & _MALT_WORDS:
        return "malt"
    # 27 CFR 4.34(a): a varietal wine may carry its grape variety in place of
    # a class word, so "Cabernet Sauvignon" alone is a wine. Tried last, so a
    # variety name that is also an ordinary word cannot pull a beer or a spirit.
    folded = f" {_fold(class_type or '')} "
    if any(f" {name} " in folded for name in _varieties()):
        return "wine"
    return None


def _fold(text: str) -> str:
    # 4.91: names may be written in either case, with or without hyphens or
    # diacritic marks.
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain.lower()).split())


@lru_cache(maxsize=1)
def _varieties() -> tuple[str, ...]:
    path = resources.files("label_assay.rulebook") / "data" / "grape_varieties_4_91.txt"
    lines = path.read_text(encoding="utf-8").splitlines()
    return tuple(_fold(line) for line in lines if line.strip() and not line.startswith("#"))


def infer_beverage_class(class_type: str | None) -> str:
    """As ``recognized_class``, with unrecognised text read as spirits, the
    class whose rules (part 5) the rulebook was first written from."""
    return recognized_class(class_type) or "spirits"

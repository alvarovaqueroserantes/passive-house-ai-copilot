"""Numeric literals in multilingual answers, independent of the cited value.

Use syntax, never the expected result, to distinguish decimal/group separators.
Both 11,422.99 and 11.422,99 are unambiguous. A lone comma with three trailing
digits is conventional grouping (except 0,123); other lone commas are decimals.
Invalid groupings raise rather than silently deleting punctuation.

The one shape syntax cannot settle is that lone comma: "9,726" is 9726 to an
English reader and 9.726 to a Spanish or German one. The text's language decides
it — the reader's convention, still never the cited value. Measured in the live
agent eval v2 (2026-09-30, C2-es and C2-de): an overheating margin of 9.726 %
written "9,726 %" was read as 9726, and a correct answer was withheld.
"""
from __future__ import annotations

import re
from typing import Optional

NUMBER_TOKEN = r"[+−–-]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)*)"

#: Languages whose readers write the decimal mark as a comma, keyed like
#: `brain._detect_lang`. In these a single comma is the decimal mark whatever
#: follows it; two or more commas are still grouping, since a decimal mark occurs
#: once. Any other language, or none detected, keeps the grouping reading.
DECIMAL_COMMA_LANGS = frozenset({"de", "es"})


def normalise_number(raw: str, *, lang: Optional[str] = None) -> str:
    text = raw.replace("−", "-").replace("–", "-")
    if any(c in text for c in " \u00a0\u202f"):
        if not re.fullmatch(r"[+-]?\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?", text):
            raise ValueError(f"invalid space grouping: {raw!r}")
        text = re.sub(r"[ \u00a0\u202f]", "", text)
    if not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)*", text):
        raise ValueError(f"not a numeric literal: {raw!r}")
    text = text.removeprefix("+")
    if "." in text and "," in text:
        decimal = "." if text.rfind(".") > text.rfind(",") else ","
        grouping = "," if decimal == "." else "."
        integer, fraction = text.rsplit(decimal, 1)
        if decimal in integer or not re.fullmatch(
                rf"-?\d{{1,3}}(?:{re.escape(grouping)}\d{{3}})+", integer):
            raise ValueError(f"invalid number grouping: {raw!r}")
        return integer.replace(grouping, "") + "." + fraction
    if "," in text:
        if text.count(",") == 1 and lang in DECIMAL_COMMA_LANGS:
            return text.replace(",", ".")
        if re.fullmatch(r"-?[1-9]\d{0,2}(?:,\d{3})+", text):
            return text.replace(",", "")
        if text.count(",") == 1:
            return text.replace(",", ".")
        raise ValueError(f"invalid comma grouping: {raw!r}")
    if text.count(".") > 1:
        if re.fullmatch(r"-?[1-9]\d{0,2}(?:\.\d{3})+", text):
            return text.replace(".", "")
        raise ValueError(f"invalid dot grouping: {raw!r}")
    return text


def agrees_at_resolution(stated: float, resolution: float, true: float) -> bool:
    """Could ``stated`` be ``true`` written to ``resolution``?

    Two ways a person legitimately shortens a number, and both are admitted:

      * ROUNDED — ``true`` within half a unit of the last place stated.
      * TRUNCATED toward zero — ``80.9877408`` written as ``80.98``. Truncation is
        one-sided and its side depends on the sign, which is why this window is
        asymmetric rather than a symmetric ±1 unit: a symmetric window would accept
        ``81`` against ``80.0``, and that is a real mismatch this must still catch.

    The epsilon is float-representation slack, not tolerance: ``10 ** -2`` is not
    exactly 0.01, and ``80.9877408`` against a stated ``80.99`` must not fail on
    the last bit.
    """
    eps = 1e-9 * max(1.0, abs(stated), abs(true))
    half = 0.5 * resolution
    if stated >= 0:
        low, high = stated - half, stated + resolution      # round down | truncate up
    else:
        low, high = stated - resolution, stated + half
    return (low - eps) <= true <= (high + eps)

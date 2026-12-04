"""Classify every LibreOffice-vs-Excel disagreement in the reference workbook (W4.3).

WHY THIS EXISTS
---------------
The platform's headline promise is that a KPI comes from LibreOffice recalculating
the user's own formulas. How far LibreOffice and Excel agree is therefore a number
the product depends on -- and until this script ran, Platform did not have its own. What
the documentation carried was the PUBLIC benchmark figure (96.7-98.9 %), measured by
someone else on someone else's spreadsheets.

``recalc.recalc_and_merge`` already diffs every non-empty cell of a recalculated copy
against the cache, but it keeps at most 50 example rows: enough to notice a problem,
useless for deciding WHICH problem. This script does the same comparison with no cap
and sorts the disagreements into families, which is what turns a percentage into a
decision about ``build_verification_sample``'s two-cells-per-function sample.

WHAT IS COMPARED, AND WHY IT IS READ THIS WAY
---------------------------------------------
Both sides are read with **python-calamine**: the cached values Excel last wrote into
the reference workbook, and the values LibreOffice computes in a recalculated copy.
Using one reader for both sides is the point. Reading the cached side with openpyxl
(as the compiled graph does) would put a second reader's type coercion inside the
measurement, and a "disagreement" that is really ``datetime`` vs ``str`` would be
indistinguishable from one where the two engines computed different numbers.

Formulas come from openpyxl in ``read_only`` mode, which streams. They are used ONLY
to classify a cell that already disagreed; they never take part in the comparison.

USAGE
-----
    python scripts/classify_recalc_diffs.py --out /repo/ai-svc/phpp-graph/build

Run it in the gate container, not beside a live worker: LibreOffice is single-writer
and this holds a recalculated 9.7 MB workbook plus two full value maps.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
_PHPP_GRAPH = _HERE.parent / "phpp-graph"
if str(_PHPP_GRAPH) not in sys.path:
    sys.path.insert(0, str(_PHPP_GRAPH))


# ---------------------------------------------------------------------------
# Classification -- pure functions, unit-tested in tests/test_recalc_classifier.py
# ---------------------------------------------------------------------------

#: Excel function -> family. A family is a group we would act on TOGETHER: if
#: ``SUMIF`` disagrees, ``SUMIFS`` and ``COUNTIF`` are the next cells to look at,
#: and the fix (criteria parsing) is one fix. Functions absent from this map land
#: in ``other``, and the report lists them by name so the map can grow from
#: evidence rather than from imagination.
_FAMILIES: dict[str, tuple[str, ...]] = {
    "lookup": ("VLOOKUP", "HLOOKUP", "XLOOKUP", "LOOKUP", "INDEX", "MATCH",
               "OFFSET", "INDIRECT", "CHOOSE"),
    "criteria": ("SUMIF", "SUMIFS", "COUNTIF", "COUNTIFS", "AVERAGEIF",
                 "AVERAGEIFS", "MAXIFS", "MINIFS", "DSUM", "DCOUNT", "DGET"),
    "aggregate": ("SUM", "AVERAGE", "MAX", "MIN", "COUNT", "COUNTA", "COUNTBLANK",
                  "PRODUCT", "SUMPRODUCT", "SUBTOTAL", "AGGREGATE", "SUMSQ"),
    "logical": ("IF", "IFS", "AND", "OR", "NOT", "XOR", "IFERROR", "IFNA",
                "SWITCH", "TRUE", "FALSE"),
    "text": ("TEXT", "CONCATENATE", "CONCAT", "TEXTJOIN", "LEFT", "RIGHT", "MID",
             "LEN", "TRIM", "SUBSTITUTE", "REPLACE", "FIND", "SEARCH", "UPPER",
             "LOWER", "PROPER", "VALUE", "REPT", "CHAR", "CODE", "EXACT",
             "FIXED", "CLEAN"),
    "math": ("ABS", "ROUND", "ROUNDUP", "ROUNDDOWN", "MROUND", "INT", "MOD",
             "POWER", "SQRT", "EXP", "LN", "LOG", "LOG10", "SIGN", "TRUNC",
             "CEILING", "FLOOR", "QUOTIENT", "GCD", "LCM", "FACT", "RAND",
             "RANDBETWEEN"),
    "trig": ("SIN", "COS", "TAN", "ASIN", "ACOS", "ATAN", "ATAN2", "SINH",
             "COSH", "TANH", "PI", "RADIANS", "DEGREES"),
    "stat": ("LINEST", "LOGEST", "TREND", "GROWTH", "FORECAST", "SLOPE",
             "INTERCEPT", "RSQ", "CORREL", "COVAR", "STDEV", "STDEVP", "STDEVA",
             "VAR", "VARP", "MEDIAN", "MODE", "PERCENTILE", "QUARTILE", "RANK",
             "LARGE", "SMALL", "FREQUENCY", "NORMDIST", "NORMSDIST"),
    "date": ("DATE", "DATEVALUE", "YEAR", "MONTH", "DAY", "HOUR", "MINUTE",
             "SECOND", "TODAY", "NOW", "EOMONTH", "EDATE", "DATEDIF", "WEEKDAY",
             "WEEKNUM", "DAYS", "DAYS360", "YEARFRAC", "TIME"),
    "info": ("ISBLANK", "ISERROR", "ISERR", "ISNA", "ISNUMBER", "ISTEXT",
             "ISNONTEXT", "ISLOGICAL", "ISREF", "ISFORMULA", "N", "NA", "TYPE",
             "ERROR.TYPE", "CELL", "INFO", "ROW", "COLUMN", "ROWS", "COLUMNS",
             "AREAS", "TRANSPOSE"),
    "finance": ("PMT", "PV", "FV", "NPV", "IRR", "RATE", "NPER", "XNPV", "XIRR"),
}

_FUNCTION_TO_FAMILY: dict[str, str] = {
    fn: family for family, fns in _FAMILIES.items() for fn in fns
}

#: A function call in a formula. Excel names may carry a dot (``ERROR.TYPE``), a
#: digit (``LOG10``, ``ATAN2``) and an underscore, and ``_xlfn.`` prefixes appear
#: on newer functions round-tripped through older readers.
_FUNCTION_CALL = re.compile(r"(?:_xlfn\.)?([A-Z][A-Z0-9_.]*)\s*\(")

#: Excel error literals, as they appear both in a formula and as a cached value.
_ERROR_LITERALS = frozenset({
    "#VALUE!", "#REF!", "#DIV/0!", "#NAME?", "#NULL!", "#NUM!", "#N/A",
    "#GETTING_DATA",
})

#: A comparison INSIDE a formula. The leading ``=`` of the formula itself is
#: stripped by the caller, so a bare ``=`` that survives is a comparison
#: (``IF(A1=2,...)``).
_COMPARATORS = ("<=", ">=", "<>", "<", ">", "=")


def _strip_string_literals(body: str) -> str:
    """Blank out ``"..."`` runs so their contents cannot be read as syntax.

    Without this, ``=CONCATENATE("<",A1)`` reports a comparison it does not make
    and ``="SUM("&B1`` reports a call to SUM. Excel escapes a quote by doubling
    it, which this handles naturally: the closing quote of one literal opens the
    next.
    """
    out: list[str] = []
    in_string = False
    for ch in body:
        if ch == '"':
            in_string = not in_string
            out.append(" ")
        else:
            out.append(" " if in_string else ch)
    return "".join(out)


def _string_literals(body: str) -> list[str]:
    """The contents of every ``"..."`` run, in order."""
    out: list[str] = []
    buf: list[str] = []
    in_string = False
    for ch in body:
        if ch == '"':
            if in_string:
                out.append("".join(buf))
                buf = []
            in_string = not in_string
        elif in_string:
            buf.append(ch)
    return out


def functions_in(formula: str | None) -> list[str]:
    """Every function called in ``formula``, upper-cased, in order of appearance.

    Duplicates are kept: a formula that calls ``IF`` three times is a formula whose
    disagreement is three times as likely to be about ``IF``, and collapsing that
    would hide it.
    """
    if not formula or not isinstance(formula, str):
        return []
    body = formula[1:] if formula.startswith("=") else formula
    body = _strip_string_literals(body)
    return [m.group(1).upper() for m in _FUNCTION_CALL.finditer(body)]


def family_of(formula: str | None) -> str:
    """The family this cell belongs to, for grouping the report.

    The OUTERMOST function wins, because that is the one whose semantics produced
    the value that disagreed. ``=IF(SUMIF(...)>0, ...)`` is an ``IF`` that
    disagreed; the ``SUMIF`` inside it is visible in the per-function census.
    """
    fns = functions_in(formula)
    if not fns:
        return "(no formula)" if not formula else "(operators only)"
    return _FUNCTION_TO_FAMILY.get(fns[0], "other")


def comparator_kind(formula: str | None) -> str:
    """Where this formula compares two things: ``operator``, ``criteria``,
    ``both``, or ``none``.

    This axis exists because the criteria functions and ``IF`` are where two
    engines most often differ on COERCION rather than on arithmetic -- ``""<0``,
    ``TRUE=1``, text against number. A disagreement in a formula that compares
    nothing is a different kind of bug and should not share a bucket with those.

    Two places, not one, and that distinction is the reason this returns a label
    instead of a boolean. ``=SUMIF(A:A,">10")`` contains no comparison operator
    anywhere in its syntax -- the ``>`` lives inside a STRING, which
    :func:`_strip_string_literals` deliberately blanks out. Excel's criteria
    grammar is exactly where the coercion rules are least alike, so counting that
    formula as "without comparator" would drop the most interesting family into
    the boring bucket.
    """
    if not formula or not isinstance(formula, str):
        return "none"
    body = formula[1:] if formula.startswith("=") else formula
    in_syntax = any(op in _strip_string_literals(body) for op in _COMPARATORS)
    in_criteria = any(lit.strip().startswith(op)
                      for lit in _string_literals(body)
                      for op in _COMPARATORS)
    if in_syntax and in_criteria:
        return "both"
    if in_syntax:
        return "operator"
    if in_criteria:
        return "criteria"
    return "none"


def has_comparator(formula: str | None) -> bool:
    """The plan's with/without axis, derived from :func:`comparator_kind`."""
    return comparator_kind(formula) != "none"


def is_excel_error(value: Any) -> bool:
    """True when ``value`` is one of Excel's error literals."""
    return isinstance(value, str) and value.strip().upper() in _ERROR_LITERALS


def _relative_error(a: Any, b: Any) -> float:
    scale = max(1.0, abs(float(a)), abs(float(b)))
    return abs(float(a) - float(b)) / scale


#: Excel's serial epoch. Day 1 is 1900-01-01, and Excel believes 1900 was a leap
#: year, so the zero point that makes the arithmetic come out is 1899-12-30.
_EXCEL_EPOCH = _dt.datetime(1899, 12, 30)

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?$")

#: Built rather than pasted. A literal non-breaking space in source is a
#: behaviour an editor can normalise away without changing a visible byte,
#: and a literal U+FFFD is indistinguishable from the mojibake it detects.
_NBSP = chr(0xA0)
_REPLACEMENT_CHAR = chr(0xFFFD)


def _as_excel_serial(value: Any) -> float | None:
    """The Excel serial for a date value, or ``None`` if it is not one.

    Used to TEST the date hypothesis rather than assume it: a cached
    ``2005-05-02`` against a recalculated ``38474.0`` is only a formatting
    round-trip if 38474.0 is genuinely that date's serial. If it is not, the two
    engines disagree about a date, which is a different and much worse finding.

    BOTH SHAPES ARE ACCEPTED, and the second one is why the first run of this
    report said `date_serial: 0`. python-calamine returns real
    ``datetime.datetime`` objects for formatted date cells -- the ISO STRINGS in
    the example dump were ``json.dumps(default=str)`` rendering those objects on
    the way out. A detector that only read strings therefore matched nothing and
    filed 450 formatting round-trips as engine disagreements, which is exactly
    the wrong answer arrived at confidently.
    """
    if isinstance(value, _dt.datetime):
        return (value - _EXCEL_EPOCH).total_seconds() / 86400.0
    if isinstance(value, _dt.date):
        return float((value - _EXCEL_EPOCH.date()).days)
    if isinstance(value, _dt.time):
        # A time-only cell is a fraction of day 0.
        return (value.hour * 3600 + value.minute * 60 + value.second
                + value.microsecond / 1e6) / 86400.0
    if not isinstance(value, str) or not _ISO_DATE.match(value.strip()):
        return None
    text = value.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            parsed = _dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
        return (parsed - _EXCEL_EPOCH).total_seconds() / 86400.0
    return None


def _normalise_text(value: str) -> str:
    """Collapse the differences a file round-trip introduces but a reader would
    never call a disagreement: CRLF, and the non-breaking spaces PHPP's labels
    are padded with."""
    return (value.replace("\r\n", "\n").replace("\r", "\n")
                 .replace(_NBSP, " ").strip())


def text_subkind(cached: Any, recalced: Any) -> str:
    """Why a non-numeric pair differs: ``date_serial``, ``whitespace``,
    ``encoding``, or ``value``.

    THIS IS THE AXIS THAT DECIDES WHAT THE HEADLINE NUMBER MEANS. A cell where
    Excel cached ``'2005-05-02'`` and LibreOffice wrote ``38474.0`` is the SAME
    instant with a lost number format -- the engines agree and the file changed
    shape. Filing that beside a cell where they computed different numbers would
    make the disagreement count a measure of formatting, and the platform would
    be tuning the wrong thing.
    """
    for a, b in ((cached, recalced), (recalced, cached)):
        serial = _as_excel_serial(a)
        if serial is not None and isinstance(b, (int, float)) \
                and not isinstance(b, bool):
            # One minute of slack: PHPP's month steps are 365.25/12 days, so a
            # cached value rounded to the displayed second is not a disagreement.
            if abs(serial - float(b)) < 1.0 / 1440.0:
                return "date_serial"
    if isinstance(cached, str) and isinstance(recalced, str):
        if _normalise_text(cached) == _normalise_text(recalced):
            return "whitespace"
        if _REPLACEMENT_CHAR in cached or _REPLACEMENT_CHAR in recalced:
            return "encoding"
    return "value"


def _short(v: Any, limit: int = 80) -> Any:
    if isinstance(v, str) and len(v) > limit:
        return v[:limit] + "..."
    return v


def classify(coord: str, formula: str | None, cached: Any, recalced: Any) -> dict:
    """One row of the report: what disagreed, and which buckets it falls in."""
    if cached is None:
        kind = "appeared"          # LibreOffice produced a value Excel had not
    elif recalced is None:
        kind = "vanished"          # Excel had a value LibreOffice left empty
    elif is_excel_error(cached) and not is_excel_error(recalced):
        kind = "error_resolved"    # Excel error, LibreOffice value
    elif is_excel_error(recalced) and not is_excel_error(cached):
        kind = "error_introduced"  # Excel value, LibreOffice error
    elif isinstance(cached, (int, float)) and not isinstance(cached, bool) \
            and isinstance(recalced, (int, float)) and not isinstance(recalced, bool):
        kind = "numeric"
    else:
        kind = "type_or_text"
    row = {
        "coord": coord,
        "kind": kind,
        "family": family_of(formula),
        "functions": functions_in(formula),
        "comparator": has_comparator(formula),
        "comparator_kind": comparator_kind(formula),
        "cached": _short(cached),
        "recalced": _short(recalced),
        # The TYPES, recorded because the JSON dump renders a datetime as an ISO
        # string and the first reading of this report mistook one for the other.
        "cached_type": type(cached).__name__,
        "recalced_type": type(recalced).__name__,
        "formula": (formula or "")[:200],
    }
    if kind == "numeric":
        row["rel_error"] = _relative_error(cached, recalced)
    else:
        row["subkind"] = text_subkind(cached, recalced)
    return row


# ---------------------------------------------------------------------------
# Root vs cascade
# ---------------------------------------------------------------------------
#: One A1-style reference, with an optional sheet qualifier that may be quoted
#: (``'Cooling units'!M173``). Anchored dollars are ignored -- ``$AK$63`` and
#: ``AK63`` are the same cell for attribution.
_CELL_REF = re.compile(r"(?:(?:'(?P<q>[^']+)'|(?P<p>[A-Za-z0-9_. ]+))!)?\$?(?P<c>[A-Z]{1,3})\$?(?P<r>\d{1,7})")

#: A range whose two endpoints bound a rectangle. Expanded, because
#: ``=SUM(Areas!AU16:AU30)`` is downstream of a disagreement at ``AU24`` and
#: matching only the endpoints would call that cell a root cause.
_RANGE = re.compile(r"([A-Za-z0-9_.' ]+![$]?[A-Z]{1,3}[$]?[0-9]{1,7}|[$]?[A-Z]{1,3}[$]?[0-9]{1,7})"
                    r":([$]?[A-Z]{1,3}[$]?[0-9]{1,7})")

#: A range wider than this is not expanded -- a whole-column ``A:A`` would
#: manufacture a million coordinates and make every aggregate a cascade.
_MAX_RANGE_CELLS = 20000


def _col_to_index(col: str) -> int:
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    return n


def _index_to_col(n: int) -> str:
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def references_in(formula: str | None, sheet: str) -> set[str]:
    """Every ``Sheet!A1`` coordinate this formula reads, ranges expanded.

    ``sheet`` supplies the qualifier for unqualified references, which is most of
    them: PHPP formulas mostly read their own sheet.
    """
    if not formula or not isinstance(formula, str):
        return set()
    body = _strip_string_literals(formula[1:] if formula.startswith("=") else formula)
    out: set[str] = set()

    def _split(token: str) -> tuple[str, str, int] | None:
        m = _CELL_REF.fullmatch(token.strip())
        if not m:
            return None
        qualifier = m.group("q") or m.group("p") or sheet
        return qualifier.strip(), m.group("c"), int(m.group("r"))

    consumed: list[tuple[int, int]] = []
    for m in _RANGE.finditer(body):
        left, right = _split(m.group(1)), _split(m.group(2))
        if not left or not right:
            continue
        qualifier, c1, r1 = left
        _, c2, r2 = right
        ci1, ci2 = sorted((_col_to_index(c1), _col_to_index(c2)))
        ri1, ri2 = sorted((r1, r2))
        if (ci2 - ci1 + 1) * (ri2 - ri1 + 1) > _MAX_RANGE_CELLS:
            continue
        for ci in range(ci1, ci2 + 1):
            for ri in range(ri1, ri2 + 1):
                out.add(f"{qualifier}!{_index_to_col(ci)}{ri}")
        consumed.append(m.span())

    for m in _CELL_REF.finditer(body):
        if any(a <= m.start() < b for a, b in consumed):
            continue
        qualifier = m.group("q") or m.group("p") or sheet
        out.add(f"{qualifier.strip()}!{m.group('c')}{m.group('r')}")
    return out


def attribute_origins(rows: list[dict]) -> None:
    """Tag each row ``root`` or ``cascade``, in place.

    A cell that disagrees BECAUSE a cell it reads disagrees is not an independent
    finding, and counting it as one is how 132 disagreements read as 132 problems
    instead of the handful that actually are. The reference workbook's own
    residual is dominated by two roots whose cones are large; without this pass
    their size looks like breadth.
    """
    disagreeing = {r["coord"] for r in rows}
    for r in rows:
        sheet = r["coord"].rsplit("!", 1)[0]
        upstream = references_in(r.get("formula"), sheet) & disagreeing
        r["origin"] = "cascade" if upstream else "root"
        r["upstream"] = sorted(upstream)[:8]


# ---------------------------------------------------------------------------
# The measurement
# ---------------------------------------------------------------------------

def equal(a: Any, b: Any) -> bool:
    """The platform's own equality, imported rather than re-stated.

    Re-implementing the tolerance here would let this report disagree with the
    code it is measuring, which is the one thing a baseline may not do.
    """
    from phpp.recalc import _equal
    return _equal(a, b)


def read_formulas(path: Path) -> dict[str, str]:
    """``{"Sheet!A1": "=SUM(...)"}`` for every formula cell, streamed."""
    import openpyxl

    formulas: dict[str, str] = {}
    wb = openpyxl.load_workbook(path, data_only=False, read_only=True)
    try:
        for ws in wb.worksheets:
            title = ws.title
            for row in ws.iter_rows():
                for cell in row:
                    v = cell.value
                    if isinstance(v, str) and v.startswith("="):
                        formulas[f"{title}!{cell.coordinate}"] = v
    finally:
        wb.close()
    return formulas


def _soffice_version() -> str:
    import subprocess

    from phpp.recalc import _soffice_bin
    try:
        out = subprocess.run([_soffice_bin(), "--version"], capture_output=True,
                             text=True, timeout=120)
        return (out.stdout or out.stderr).strip().splitlines()[0]
    except Exception as exc:  # pragma: no cover - reported, never fatal
        return f"(unavailable: {exc})"


def _summarise(rows: list[dict], total: int, agree: int,
               formulas: dict[str, str], keep_examples: int) -> dict:
    by_kind = Counter(r["kind"] for r in rows)
    by_family = Counter(r["family"] for r in rows)
    by_comparator = Counter("with comparator" if r["comparator"]
                            else "without comparator" for r in rows)
    by_comparator_kind = Counter(r["comparator_kind"] for r in rows)
    by_subkind = Counter(r.get("subkind", "(numeric)") for r in rows)
    by_origin = Counter(r.get("origin", "root") for r in rows)
    # What is left once the file round-trip is subtracted: the cells where the
    # two ENGINES disagree, rather than where the two FILES are shaped alike.
    engine_rows = [r for r in rows
                   if r.get("subkind", "value") not in ("date_serial", "whitespace")]
    fn_census = Counter(fn for r in rows for fn in set(r["functions"]))

    # The denominator matters: a family with 3 disagreements out of 4 cells is a
    # broken family; one with 3 out of 40,000 is noise. Both read as "3" in a
    # count-only table, which is how a real defect hides.
    family_population = Counter(family_of(f) for f in formulas.values())

    examples: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        bucket = examples[f"{r['family']}/{r['kind']}"]
        if len(bucket) < keep_examples:
            bucket.append(r)

    numeric = sorted(r["rel_error"] for r in rows if r["kind"] == "numeric")
    return {
        "cells_compared": total,
        "agree": agree,
        "disagree": len(rows),
        "agreement_pct": round(100.0 * agree / total, 4) if total else None,
        "by_kind": dict(by_kind.most_common()),
        "by_family": dict(by_family.most_common()),
        "by_comparator": dict(by_comparator.most_common()),
        "by_comparator_kind": dict(by_comparator_kind.most_common()),
        "by_subkind": dict(by_subkind.most_common()),
        "by_origin": dict(by_origin.most_common()),
        "engine_disagreements": len(engine_rows),
        "engine_by_kind": dict(Counter(r["kind"] for r in engine_rows).most_common()),
        "engine_by_family": dict(Counter(r["family"] for r in engine_rows).most_common()),
        "engine_by_origin": dict(Counter(r.get("origin", "root")
                                         for r in engine_rows).most_common()),
        "engine_roots": [
            {k: r[k] for k in ("coord", "kind", "family", "cached", "recalced",
                               "formula")}
            for r in engine_rows if r.get("origin") == "root"],
        "family_population": dict(family_population.most_common()),
        "function_census": dict(fn_census.most_common(60)),
        "numeric_relative_error": {
            "n": len(numeric),
            "max": numeric[-1] if numeric else None,
            "median": numeric[len(numeric) // 2] if numeric else None,
            "over_1e-6": sum(1 for x in numeric if x > 1e-6),
            "over_1e-3": sum(1 for x in numeric if x > 1e-3),
            "over_1e-1": sum(1 for x in numeric if x > 1e-1),
        },
        "examples": dict(examples),
    }


def render_markdown(report: dict) -> str:
    L: list[str] = []
    A = L.append
    A("# LibreOffice vs Excel on the reference workbook (W4.3)")
    A("")
    A(f"- Workbook: `{report.get('workbook')}`")
    A(f"- LibreOffice: `{report.get('soffice_version')}`")
    A(f"- Cells compared (non-empty in either file): **{report['cells_compared']:,}**")
    A(f"- Agree within the platform's own tolerance: **{report['agree']:,}** "
      f"(**{report['agreement_pct']} %**)")
    A(f"- Disagree: **{report['disagree']:,}**")
    A(f"- Elapsed: {report.get('elapsed_s')} s")
    A("")
    A("## What the residual actually is")
    A("")
    A("A disagreement is not automatically a computation disagreement. A cell")
    A("Excel cached as `2005-05-02` and LibreOffice wrote as `38474.0` is the")
    A("same instant with a lost number format, confirmed by converting the date")
    A("to its serial rather than by assuming.")
    A("")
    A("| Why the two differ | Cells |")
    A("|---|---:|")
    for k, v in report.get("by_subkind", {}).items():
        A(f"| `{k}` | {v:,} |")
    A("")
    eng = report.get("engine_disagreements")
    if eng is not None:
        tot = report["cells_compared"]
        A(f"Subtracting the file round-trip (`date_serial`, `whitespace`) leaves")
        A(f"**{eng:,}** cells where the engines themselves differ — "
          f"**{100.0 * (tot - eng) / tot:.4f} %** agreement.")
        A("")
        A("| Kind | Cells | | Family | Cells |")
        A("|---|---:|---|---|---:|")
        ks = list(report.get("engine_by_kind", {}).items())
        fs = list(report.get("engine_by_family", {}).items())
        for i in range(max(len(ks), len(fs))):
            k = f"`{ks[i][0]}` | {ks[i][1]:,}" if i < len(ks) else " | "
            f = f"`{fs[i][0]}` | {fs[i][1]:,}" if i < len(fs) else " | "
            A(f"| {k} | | {f} |")
        A("")
    roots = report.get("engine_roots")
    if roots is not None:
        A("### Root causes, once the cascades are removed")
        A("")
        A("A cell that disagrees BECAUSE a cell it reads disagrees is not an")
        A("independent finding. Counting the cone makes a handful of causes read")
        A("as breadth.")
        A("")
        for k, v in report.get("engine_by_origin", {}).items():
            A(f"- `{k}`: {v:,}")
        A("")
        A("| Root cell | Kind | Cached | Recalculated | Formula |")
        A("|---|---|---|---|---|")
        for r in roots:
            f = str(r["formula"]).replace("|", "\\|")
            A(f"| `{r['coord']}` | `{r['kind']}` | `{r['cached']}` | "
              f"`{r['recalced']}` | `{f}` |")
        A("")
    A("## By kind of disagreement")
    A("")
    A("| Kind | Cells |")
    A("|---|---:|")
    for k, v in report["by_kind"].items():
        A(f"| `{k}` | {v:,} |")
    A("")
    A("## By function family")
    A("")
    A("| Family | Disagree | Formula cells in workbook | Rate |")
    A("|---|---:|---:|---:|")
    pop = report["family_population"]
    for fam, n in report["by_family"].items():
        p = pop.get(fam, 0)
        rate = f"{100.0 * n / p:.3f} %" if p else "n/a"
        A(f"| `{fam}` | {n:,} | {p:,} | {rate} |")
    A("")
    A("## By comparator")
    A("")
    A("| | Cells |")
    A("|---|---:|")
    for k, v in report["by_comparator"].items():
        A(f"| {k} | {v:,} |")
    A("")
    A("Where the comparison lives -- `criteria` means inside a criteria string")
    A("(`SUMIF(A:A,\">10\")`), which carries no comparison operator in its syntax.")
    A("")
    A("| Where | Cells |")
    A("|---|---:|")
    for k, v in report.get("by_comparator_kind", {}).items():
        A(f"| `{k}` | {v:,} |")
    A("")
    ne = report["numeric_relative_error"]
    A("## Numeric disagreements, by size")
    A("")
    A(f"- n = {ne['n']:,}, median relative error {ne['median']}, max {ne['max']}")
    A(f"- over 1e-6: {ne['over_1e-6']:,} - over 1e-3: {ne['over_1e-3']:,} "
      f"- over 1e-1: {ne['over_1e-1']:,}")
    A("")
    A("## Functions appearing in a disagreeing cell")
    A("")
    A("| Function | Cells |")
    A("|---|---:|")
    for fn, n in report["function_census"].items():
        A(f"| `{fn}` | {n:,} |")
    A("")
    A("## Examples")
    A("")
    for bucket, rows in report["examples"].items():
        A(f"### `{bucket}`")
        A("")
        A("| Cell | Cached | Recalculated | Formula |")
        A("|---|---|---|---|")
        for r in rows[:10]:
            f = str(r["formula"]).replace("|", "\\|")
            A(f"| `{r['coord']}` | `{r['cached']}` | `{r['recalced']}` | `{f}` |")
        A("")
    return "\n".join(L) + "\n"


def run(workbook: Path, out_dir: Path, keep_examples: int = 25) -> dict:
    from phpp.recalc import read_values, recalc_with_libreoffice

    t0 = time.time()
    print(f"[w4.3] reading cached values from {workbook.name} ...", flush=True)
    cached = read_values(workbook)
    print(f"[w4.3]   {len(cached):,} non-empty cached cells "
          f"({time.time() - t0:.0f}s)", flush=True)

    t1 = time.time()
    print("[w4.3] recalculating with LibreOffice ...", flush=True)
    recalc_path = recalc_with_libreoffice(workbook)
    recalced = read_values(recalc_path)
    print(f"[w4.3]   {len(recalced):,} non-empty recalculated cells "
          f"({time.time() - t1:.0f}s)", flush=True)

    t2 = time.time()
    print("[w4.3] reading formulas ...", flush=True)
    formulas = read_formulas(workbook)
    print(f"[w4.3]   {len(formulas):,} formula cells ({time.time() - t2:.0f}s)",
          flush=True)

    coords = set(cached) | set(recalced)
    agree = 0
    rows: list[dict] = []
    for coord in coords:
        c, r = cached.get(coord), recalced.get(coord)
        if equal(c, r):
            agree += 1
            continue
        rows.append(classify(coord, formulas.get(coord), c, r))

    attribute_origins(rows)
    report = _summarise(rows, len(coords), agree, formulas, keep_examples)
    report["workbook"] = workbook.name
    report["elapsed_s"] = round(time.time() - t0, 1)
    report["soffice_version"] = _soffice_version()

    out_dir.mkdir(parents=True, exist_ok=True)
    # EVERY disagreeing row, not just the capped examples. This file is the
    # regression baseline a LibreOffice version bump is diffed against, and a
    # sample cannot answer "which cells moved" -- the failure mode the per-question
    # retrieval gate exists for, one layer down.
    with (out_dir / "recalc_diff_rows.jsonl").open("w", encoding="utf-8",
                                                   newline="\n") as fh:
        for row in sorted(rows, key=lambda r: r["coord"]):
            fh.write(json.dumps(row, default=str, sort_keys=True) + "\n")
    (out_dir / "recalc_diff_classification.json").write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8")
    (out_dir / "recalc_diff_classification.md").write_text(
        render_markdown(report), encoding="utf-8")
    print(f"[w4.3] wrote {out_dir / 'recalc_diff_classification.md'}", flush=True)
    return report


def main(argv: list[str] | None = None) -> int:
    from phpp.config import WORKBOOK_REFERENCE

    ap = argparse.ArgumentParser(description="Classify LibreOffice-vs-Excel diffs")
    ap.add_argument("--workbook", type=Path, default=WORKBOOK_REFERENCE)
    ap.add_argument("--out", type=Path, default=_PHPP_GRAPH / "build")
    ap.add_argument("--examples", type=int, default=25)
    args = ap.parse_args(argv)

    if not args.workbook.exists():
        print(f"error: {args.workbook} not found (licensed workbooks are gitignored)",
              file=sys.stderr)
        return 2
    report = run(args.workbook, args.out, args.examples)
    print(f"[w4.3] agreement {report['agreement_pct']} % "
          f"({report['disagree']:,} of {report['cells_compared']:,} disagree)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

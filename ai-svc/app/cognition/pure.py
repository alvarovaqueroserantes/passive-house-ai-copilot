"""The seven pure operators: the only ones that run here rather than in a tool.

`DOC 03 §2` lists `FILTER COMPARE GROUP RANK ARITHMETIC SET_DIFFERENCE
CHECK_COMPLETENESS` and gives them one rule, which is the reason this module is small
and this docstring is not:

> Pure arithmetic may calculate over already-evidenced inputs. It **must** mint
> `computed` evidence with exact input refs.

An operator that produces a number without input refs is the defect the whole platform
exists to refuse, and it is a defect that hides well: the number is usually right, the
sentence reads normally, and nothing downstream can tell a traced value from a
confident one. So `ARITHMETIC` here does not return a float. It returns an
`EvidenceRef` built by `evidence.computed_ref`, which already raises on an empty input
list — *"a derived number with no provenance is a fabrication"* — and whose inputs the
Evidence Ledger re-checks at admission. Three layers, none of them added by this file.

WHY THEY ARE NOT TOOLS

Everything else in the algebra maps to a registered tool with a spec, a cost class, a
timeout and a permission gate (`DOC 03 §13`). These seven do not, and that is correct
rather than a gap: they operate on evidence the turn has *already admitted*. A tool
call would mean a round trip, a payload cap and a spill for work that is a dict
comprehension. `operators.py` records them as `implemented=False` with no owning phase
for exactly this reason, and `logical_form.validate` lets a plan use them anyway.

WHAT THEY MAY NOT DO

Read anything. Fetch anything. Touch a workbook. Decide an authority. Every input is a
row the turn already has, and every output either is such a row or is a new `derived`
ref that names them.
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Optional

from .. import evidence


class PureOperatorError(ValueError):
    """A pure operator refused its arguments, with the reason named."""


Row = dict[str, Any]

MAX_ROWS = 500


def _rows(value: Any, *, what: str) -> list[Row]:
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise PureOperatorError(f"{what} must be a list of rows, got {type(value).__name__}")
    rows = [dict(r) for r in value if isinstance(r, dict)]
    if len(rows) > MAX_ROWS:
        raise PureOperatorError(
            f"{what} has {len(rows)} rows; this operator handles {MAX_ROWS}")
    return rows


def _key(row: Row, key: str) -> Any:
    return row.get(key)


# ── the six that reshape evidence ────────────────────────────────────────────
#
# None of these mint evidence. They select and order rows the turn already holds, so
# the refs travelling with those rows are the same refs — which is the property that
# makes them safe: reshaping cannot launder provenance it never touched.

def op_filter(rows: Any, *, key: str, equals: Any = None,
              at_least: Optional[float] = None,
              at_most: Optional[float] = None) -> list[Row]:
    """Rows matching a condition on one key."""
    out = []
    for row in _rows(rows, what="FILTER input"):
        value = _key(row, key)
        if equals is not None and value != equals:
            continue
        if at_least is not None:
            if not isinstance(value, (int, float)) or value < at_least:
                continue
        if at_most is not None:
            if not isinstance(value, (int, float)) or value > at_most:
                continue
        out.append(row)
    return out


def op_compare(left: Any, right: Any, *, key: str) -> dict[str, Any]:
    """Two rows' values for one key, side by side, with their refs carried.

    No subtraction here on purpose: a difference is arithmetic and arithmetic mints
    evidence. This states the two values; `ARITHMETIC` is what turns them into a third.
    """
    lrows = _rows(left, what="COMPARE left")
    rrows = _rows(right, what="COMPARE right")
    if len(lrows) != 1 or len(rrows) != 1:
        raise PureOperatorError(
            f"COMPARE takes one row each side, got {len(lrows)} and {len(rrows)}")
    return {
        "key": key,
        "left": _key(lrows[0], key),
        "right": _key(rrows[0], key),
        "left_ref": lrows[0].get("ref_id"),
        "right_ref": rrows[0].get("ref_id"),
    }


def op_group(rows: Any, *, by: str) -> dict[str, list[Row]]:
    """Rows bucketed by one key's value."""
    out: dict[str, list[Row]] = {}
    for row in _rows(rows, what="GROUP input"):
        out.setdefault(str(_key(row, by)), []).append(row)
    return out


def op_rank(rows: Any, *, key: str, descending: bool = True,
            limit: Optional[int] = None) -> list[Row]:
    """Rows ordered by one numeric key. Rows without it are dropped, not sorted last.

    Dropped rather than ranked, because a row with no value for the ranking key has no
    position, and giving it one invents an ordering the evidence does not support.
    """
    scored = [r for r in _rows(rows, what="RANK input")
              if isinstance(_key(r, key), (int, float))]
    scored.sort(key=lambda r: float(_key(r, key)), reverse=descending)
    return scored[:limit] if limit else scored


def op_set_difference(left: Any, right: Any, *, key: str) -> list[Row]:
    """Rows on the left whose `key` appears nowhere on the right."""
    seen = {_key(r, key) for r in _rows(right, what="SET_DIFFERENCE right")}
    return [r for r in _rows(left, what="SET_DIFFERENCE left")
            if _key(r, key) not in seen]


def op_check_completeness(admitted_lanes: Iterable[str],
                          *, requirements: Iterable[Any]) -> dict[str, Any]:
    """Which obligations the evidence so far does not discharge.

    Mints nothing: it is the question, not an answer. This is what closes the PIKE loop
    of `DOC 03 §5` — the gap it reports is what the planner proposes against next.
    """
    lanes = [str(lane) for lane in admitted_lanes]
    unmet = [r.name for r in requirements if not r.satisfied_by(lanes)]
    return {
        "complete": not unmet,
        "unmet": unmet,
        "lanes_seen": sorted(set(lanes)),
    }


# ── the one that mints ───────────────────────────────────────────────────────

#: The arithmetic a plan may ask for. A closed set, because `eval` over a plan the
#: model wrote is a remote code execution with extra steps, and because an operation
#: nobody named is an operation nobody checked the units of.
OPERATIONS: dict[str, Callable[[list[float]], float]] = {
    "sum": lambda xs: float(sum(xs)),
    "difference": lambda xs: float(xs[0] - sum(xs[1:])),
    "product": lambda xs: float(_product(xs)),
    "ratio": lambda xs: float(xs[0] / xs[1]),
    "mean": lambda xs: float(sum(xs) / len(xs)),
    "percent_of": lambda xs: float(100.0 * xs[0] / xs[1]),
    "excess_over": lambda xs: float(xs[0] - xs[1]),
}

_ARITY: dict[str, tuple[int, Optional[int]]] = {
    "sum": (1, None), "difference": (2, None), "product": (1, None),
    "ratio": (2, 2), "mean": (1, None), "percent_of": (2, 2), "excess_over": (2, 2),
}


def _product(xs: list[float]) -> float:
    out = 1.0
    for x in xs:
        out *= x
    return out


def op_arithmetic(*, operation: str, inputs: Iterable[Row], label: str,
                  unit: Optional[str] = None) -> evidence.EvidenceRef:
    """Compute over already-evidenced rows and mint `derived` evidence naming them.

    Every guard here is a refusal somebody would otherwise have to notice in prose:

      * an operation outside `OPERATIONS` — no `eval`, ever;
      * the wrong number of operands for it — `ratio` of one number is not a ratio;
      * a row with no `ref_id` — that row is not evidence, it is a number somebody
        typed, and a derivation resting on it is a fabrication wearing provenance;
      * a row whose `value` is not a number;
      * division by zero, named rather than raised as `ZeroDivisionError`;
      * mixed units, which is the one that silently produces a plausible wrong answer.

    Returns an `EvidenceRef`, not a float, so a caller cannot use the number without
    carrying where it came from.
    """
    if operation not in OPERATIONS:
        raise PureOperatorError(
            f"{operation!r} is not an arithmetic this platform performs; the set is "
            f"{sorted(OPERATIONS)}")

    rows = _rows(inputs, what="ARITHMETIC inputs")
    if not rows:
        raise PureOperatorError(
            "ARITHMETIC has no inputs — a derived number with no provenance is a "
            "fabrication")

    lo, hi = _ARITY[operation]
    if len(rows) < lo or (hi is not None and len(rows) > hi):
        want = f"{lo}" if hi == lo else f"at least {lo}" if hi is None else f"{lo}-{hi}"
        raise PureOperatorError(
            f"{operation} takes {want} operands, got {len(rows)}")

    values: list[float] = []
    refs: list[str] = []
    units: set[str] = set()
    for i, row in enumerate(rows):
        ref_id = row.get("ref_id")
        if not ref_id:
            raise PureOperatorError(
                f"ARITHMETIC input {i} carries no ref_id. It is not evidence, and a "
                "number derived from it would inherit a credibility nothing earned.")
        value = row.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise PureOperatorError(
                f"ARITHMETIC input {i} ({ref_id}) has no numeric value: {value!r}")
        values.append(float(value))
        refs.append(str(ref_id))
        if row.get("unit"):
            units.add(str(row["unit"]))

    if operation in ("sum", "difference", "mean", "excess_over") and len(units) > 1:
        # The failure mode this exists for: adding kWh/(m²a) to W/(m²K) produces a
        # number, and the number looks like an answer.
        raise PureOperatorError(
            f"{operation} over mixed units {sorted(units)} — the result would be a "
            "plausible wrong answer rather than an error")

    if operation in ("ratio", "percent_of") and values[1] == 0:
        raise PureOperatorError(f"{operation} by zero ({refs[1]})")

    result = OPERATIONS[operation](values)
    resolved_unit = unit if unit is not None else (
        units.pop() if len(units) == 1 and operation in
        ("sum", "difference", "mean", "excess_over") else None)

    return evidence.computed_ref(
        f"arithmetic.{operation}", label=label, inputs=refs,
        value=round(result, 6), unit=resolved_unit)


#: Operator name -> the callable that runs it. The solver dispatches on this, so an
#: operator declared pure in `operators.py` and missing here is a plan that validates
#: and then cannot run — `tests/test_pure_operators.py` holds the two in step.
DISPATCH: dict[str, Callable[..., Any]] = {
    "FILTER": op_filter,
    "COMPARE": op_compare,
    "GROUP": op_group,
    "RANK": op_rank,
    "ARITHMETIC": op_arithmetic,
    "SET_DIFFERENCE": op_set_difference,
    "CHECK_COMPLETENESS": op_check_completeness,
}

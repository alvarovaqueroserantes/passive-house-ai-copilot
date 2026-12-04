"""W3 — "my building is already built; what do I actually change?"

Ported from ``phpp-graph/phpp/change_plan.py``, whose premise is the one this
platform keeps running into and is worth quoting because it is the whole reason
this module exists:

    PHPP computes U-values from layer builds and component lookups, so we cannot
    write a U-value directly — we tell the engineer exactly which input to change.

That is the answer Test 2 needed and could not give.  Asked what could be
modified on a finished building, the model guessed lever names, burned its
budget discovering which ones existed, and returned a ranking with no numbers.
The nine-lever catalogue fixed the guessing; it did not fix the deeper problem,
which is that "the roof U-value" **is not a cell**.  On the real file:

    U-values!R109 = 0.2877 W/(m²K)   <- the roof U-value: a formula
    U-values!R99  = 100 mm           <- the insulation thickness: ALSO a formula (=G99)
    U-values!E99  = 'd-Insulation roof PIR'   <- a CONSTANT: the material picked
    Variants!G377 = 100                       <- what 'd' means in the active variant

So the honest plan names ``U-values!E99`` and the thickness cells that really are
constants, refuses ``U-values!R109`` and ``U-values!R99`` under D13, and says
*what physical thing to do* to each.

WHAT WAS PORTED, AND WHAT WAS NOT.  The original carried a nine-entry
``LEVER_MAP`` of hand-written named ranges and a ``write_back()`` that opened
openpyxl and wrote.  Neither is reproduced:

* The mapping is resolved against **this** workbook — ``resolve_input`` follows the
  real write chain, ``cell_verdict`` rules on whether a write may land, and the
  assemblies are discovered from the file's own ``U_Werte_Bauteil_<N>_*`` named
  ranges.  A hand-written coordinate is a claim about a file we have not opened;
  every coordinate here came out of the file in front of us.
* **There is no writer here.**  ``phpp_graph_eval`` owns the write path and a
  second one would be a second set of rules about what may be overwritten.  A step
  that a lever can execute carries that lever's name and ``write_via:
  "evaluate_change"``; everything else is ``write_via: "manual"``, which is the
  truthful answer for a component selection.

D13 is absolute: a formula cell is never named as the place to type a value.  When
the chain refuses, the refusal is a *result* — it comes back with the reason, the
cells that drive the value, and the writable inputs found in the same table row,
which on the roof assembly is exactly the material picker.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Optional

from . import phpp_graph_eval as _eval
from .tool_schemas import CELL_FIELDS
from .resolve_input import (
    _col_index,
    _col_letters,
    _formula,
    _nodes_of,
    _value,
    cell_verdict,
    split_coord,
)

#: Assembly-block named range that carries a component's human name.
_ASSEMBLY_NAME_RE = re.compile(r"^U_Werte_Bauteil_(\d+)_Bezeichnung$")

#: How each editable quantity moves the U-value.  ``U = 1/(Rsi+Rse+Σ d/λ)``:
#: thicker insulation lowers U (-1), a higher λ raises it (+1).  This is what
#: turns a user's "reduce the roof U-value" into "increase the thickness" —
#: prose in the original ``LEVER_MAP``, arithmetic here.
_POLARITY = {"thickness": -1, "conductivity": +1, "material": 0}

_REDUCE = ("reduce", "lower", "decrease", "cut", "less", "minimise", "minimize",
           "drop", "improve", "better", "down")
_INCREASE = ("increase", "raise", "more", "higher", "thicken", "boost", "up",
             "add")

#: Free text -> the ``phpp_graph_eval`` lever that can execute the change, when
#: one exists.  Matched on whole words against the intent, longest phrase first,
#: so "roof u-value" beats a bare "u-value".
_LEVER_ALIASES: tuple[tuple[str, str], ...] = (
    ("roof u", "roof_u"), ("roof insulation", "roof_u"), ("ceiling u", "roof_u"),
    ("wall u", "wall_u"), ("wall insulation", "wall_u"),
    ("external wall", "wall_u"),
    ("floor u", "floor_u"), ("floor slab", "floor_u"),
    ("slab insulation", "floor_u"), ("ground floor", "floor_u"),
    ("n50", "n50"), ("airtight", "n50"), ("air tight", "n50"),
    ("blower door", "n50"), ("pressure test", "n50"), ("infiltration", "n50"),
    ("heat recovery", "ventilation_hr_efficiency"),
    ("hrv", "ventilation_hr_efficiency"), ("mvhr", "ventilation_hr_efficiency"),
    ("overhang", "overhang_depth_m"), ("shading depth", "overhang_depth_m"),
    ("window u", "window_uw"), ("glazing u", "window_uw"),
    ("uw", "window_uw"), ("triple glaz", "window_uw"),
    ("g-value", "glazing_g"), ("g value", "glazing_g"),
    ("solar factor", "glazing_g"),
    ("window area", "window_area_scale"), ("glazing area", "window_area_scale"),
)

#: A `role` for the U-value levers, so the assembly search knows what to match.
_LEVER_ROLE = {"roof_u": "roof", "wall_u": "wall", "floor_u": "floor"}

_MAX_ROW_INPUTS = 6
_DEFAULT_LIMIT = 3
#: Columns scanned leftwards for a layer's selector cell.  On the measured roof
#: the block starts at ``L`` and the picker sits at ``E`` — seven columns, with
#: PHPP's lookup helpers ``F``/``G``/``I`` in between.
_SELECTOR_SCAN = 10
#: Ceiling on returned steps, so a workbook with many matching assemblies returns
#: a plan rather than an inventory.
_MAX_STEPS = 12


# ── intent ────────────────────────────────────────────────────────────────────

def parse_intent(text: str) -> dict:
    """``"reduce the roof U-value"`` -> direction, subject, and the lever if any."""
    raw = (text or "").strip()
    low = raw.lower()
    direction = None
    if any(w in low for w in _REDUCE):
        direction = "reduce"
    if any(w in low for w in _INCREASE) and direction is None:
        direction = "increase"

    lever = None
    for phrase, key in sorted(_LEVER_ALIASES, key=lambda p: -len(p[0])):
        if phrase in low:
            lever = key
            break
    return {"intent": raw, "direction": direction, "subject": raw, "lever": lever}


def _verb(direction: Optional[str], quantity: str) -> str:
    """The physical verb for ``quantity`` given the direction asked of the U-value."""
    polarity = _POLARITY.get(quantity, 0)
    if direction is None or polarity == 0:
        return "change"
    want_up = (direction == "reduce" and polarity < 0) or \
              (direction == "increase" and polarity > 0)
    return "increase" if want_up else "reduce"


# ── knowledge access ──────────────────────────────────────────────────────────

def _named_ranges(knowledge: Any) -> Mapping[str, Mapping[str, Any]]:
    nr = getattr(knowledge, "named_ranges", None)
    if nr is None and isinstance(knowledge, Mapping):
        nr = knowledge.get("named_ranges")
    return nr if isinstance(nr, Mapping) else {}


def _labels(knowledge: Any) -> Mapping[str, Any]:
    labels = getattr(knowledge, "labels", None)
    if labels is None and isinstance(knowledge, Mapping):
        labels = knowledge.get("labels")
    return labels if isinstance(labels, Mapping) else {}


def _validations_by_cell(knowledge: Any) -> dict[str, dict]:
    """``{coordinate: validation}`` — the legal-options surface for a picker cell."""
    vals = getattr(knowledge, "validations", None)
    if vals is None and isinstance(knowledge, Mapping):
        vals = knowledge.get("validations")
    out: dict[str, dict] = {}
    for entry in vals or []:
        if not isinstance(entry, Mapping):
            continue
        for coord in entry.get("cells") or []:
            out.setdefault(coord, dict(entry))
    return out


def _cells_of(knowledge: Any, name: str) -> list[str]:
    meta = _named_ranges(knowledge).get(name) or {}
    cells = meta.get("cells") or []
    return [c for c in cells if isinstance(c, str)]


def _row_of(coord: str) -> Optional[int]:
    _sheet, cell = split_coord(coord)
    m = re.fullmatch(r"([A-Z]{1,3})(\d+)", cell)
    return int(m.group(2)) if m else None


def _col_of(coord: str) -> Optional[int]:
    _sheet, cell = split_coord(coord)
    m = re.fullmatch(r"([A-Z]{1,3})(\d+)", cell)
    return _col_index(m.group(1)) if m else None


# ── the U-value assembly, read off the graph ──────────────────────────────────

def find_assemblies(graph: Any, knowledge: Any, role: str) -> list[dict]:
    """Assemblies on the ``U-values`` sheet whose own designation matches ``role``.

    Discovered from the file's ``U_Werte_Bauteil_<N>_Bezeichnung`` named ranges and
    the *cached string a user typed there* — "Roof TBC" is what identifies the roof,
    not the German name of the range.  Nothing about how many assemblies a workbook
    has, or where they sit, is assumed.
    """
    nodes = _nodes_of(graph)
    out: list[dict] = []
    for name in sorted(_named_ranges(knowledge)):
        m = _ASSEMBLY_NAME_RE.match(name)
        if not m:
            continue
        cells = _cells_of(knowledge, name)
        if not cells:
            continue
        designation = _value(nodes, cells[0])
        if not isinstance(designation, str) or not _eval._match_role(designation, role):
            continue
        out.append({"index": int(m.group(1)), "name": designation,
                    "sheet": split_coord(cells[0])[0], "designation_cell": cells[0]})
    return out


def read_layers(graph: Any, knowledge: Any, assembly: dict) -> list[dict]:
    """The assembly's layer table (description, λ, thickness) read from the graph.

    Same geometry rule as ``phpp_graph_eval._read_layers`` — ``_Teilflaechen`` gives
    the description + λ block, ``_Summe_Breite_Dicke`` the thickness column, and the
    λ columns are identified from the header row one row above, so the mapping
    survives localisation.  Read from the compiled graph rather than an open
    workbook, because a plan is answered from the persisted file_graph and must not
    require re-opening (or writing) the workbook to say what to change.
    """
    nodes = _nodes_of(graph)
    idx = assembly["index"]
    block = _cells_of(knowledge, f"U_Werte_Bauteil_{idx}_Teilflaechen")
    thick = _cells_of(knowledge, f"U_Werte_Bauteil_{idx}_Summe_Breite_Dicke")
    if not block or not thick:
        return []

    sheet = split_coord(block[0])[0]
    rows = sorted({r for r in (_row_of(c) for c in block) if r})
    cols = sorted({c for c in (_col_of(c) for c in block) if c})
    if not rows or not cols:
        return []
    thick_col = _col_of(thick[0])
    header_row = rows[0] - 1

    lam_cols = [c for c in cols
                if _eval._header_is_lambda(
                    _value(nodes, f"{sheet}!{_col_letters(c)}{header_row}"))]

    layers: list[dict] = []
    for row in rows:
        desc = _value(nodes, f"{sheet}!{_col_letters(cols[0])}{row}")
        lam, lam_cell = None, None
        for c in lam_cols:
            coord = f"{sheet}!{_col_letters(c)}{row}"
            v = _value(nodes, coord)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                if lam is None or v < lam:
                    lam, lam_cell = v, coord
        t_coord = f"{sheet}!{_col_letters(thick_col)}{row}" if thick_col else None
        d = _value(nodes, t_coord) if t_coord else None
        if desc or lam is not None or d not in (None, ""):
            layers.append({
                "desc": desc if isinstance(desc, str) else None,
                "lam": lam,
                "lam_cell": lam_cell,
                "d_mm": d if isinstance(d, (int, float)) and not isinstance(d, bool)
                        else None,
                "thickness_cell": t_coord,
                "row": row,
                "sheet": sheet,
                "first_col": cols[0],
                "last_col": max([c for c in ([thick_col] if thick_col else []) + cols]),
                "lam_cols": lam_cols,
                "thick_col": thick_col,
            })
    return layers


def _row_writables(graph: Any, knowledge: Any, layer: dict, *,
                   protection: Any = None, cap: int = _MAX_ROW_INPUTS) -> list[dict]:
    """Constant cells in this layer's row — what is actually typeable here.

    This is the step that turns a D13 refusal into an answer.  ``U-values!R99``
    holds ``=G99`` and cannot be written; ``U-values!E99`` holds the string
    ``'d-Insulation roof PIR'`` and is where the change is really made.

    Scope is the assembly's own block (its ``_Teilflaechen`` columns through the
    thickness column) **plus the nearest constant to the left of it** — which is the
    selector.  Scanning the whole row instead pulls in the material library at
    columns B/C, which sits on the same rows but belongs to a different table:
    a coordinate from the wrong table is worse than no coordinate.
    """
    nodes = _nodes_of(graph)
    labels = _labels(knowledge)
    validations = _validations_by_cell(knowledge)
    sheet, row = layer["sheet"], layer["row"]
    first, last = int(layer["first_col"]), int(layer["last_col"])

    # The selector: the nearest CONSTANT to the left of the block.  Formula cells
    # in between are PHPP's own lookup helpers (``U-values!G99`` mirrors the
    # library), so they are stepped over rather than treated as the boundary —
    # otherwise the roof's picker at ``E99`` is never reached.  Bounded, so the
    # scan cannot wander into the table to the left.
    columns = list(range(first, last + 1))
    for c in range(first - 1, max(0, first - 1 - _SELECTOR_SCAN), -1):
        coord = f"{sheet}!{_col_letters(c)}{row}"
        value = _value(nodes, coord)
        if value in (None, "") or _formula(nodes, coord) is not None:
            continue
        columns.insert(0, c)
        break

    lam_cols = set(layer.get("lam_cols") or ())
    thick_col = layer.get("thick_col")
    out: list[dict] = []
    for c in columns:
        coord = f"{sheet}!{_col_letters(c)}{row}"
        value = _value(nodes, coord)
        if value in (None, "") or _formula(nodes, coord) is not None:
            continue
        verdict = cell_verdict(graph, coord, protection=protection, labels=labels,
                               validation=validations.get(coord))
        if not verdict["writable"]:
            continue
        if c == thick_col:
            quantity = "thickness"
        elif c in lam_cols:
            quantity = "conductivity"
        elif isinstance(value, str):
            quantity = "material"
        else:
            quantity = "value"
        out.append({"coordinate": coord, "value": value, "quantity": quantity,
                    "label": labels.get(coord),
                    "validation": validations.get(coord)})
        if len(out) >= cap:
            break
    return out


# ── steps ─────────────────────────────────────────────────────────────────────

def _mechanism(verdict: dict, validation: Optional[dict]) -> str:
    if not verdict["writable"]:
        return "blocked"
    if validation and validation.get("type") == "list":
        return "component_selection"
    if verdict["write_target"] and verdict["write_target"] != verdict["coordinate"]:
        return "resolved_input"
    return "scalar_input"


def _step(graph: Any, knowledge: Any, coordinate: str, *, quantity: str,
          direction: Optional[str], action: str, protection: Any = None,
          lever: Optional[str] = None, context: Optional[dict] = None) -> dict:
    """One plan row: a ``CELL_FIELDS`` cell plus what to physically do to it."""
    labels = _labels(knowledge)
    validation = _validations_by_cell(knowledge).get(coordinate)
    verdict = cell_verdict(graph, coordinate, protection=protection, labels=labels,
                           validation=validation)
    resolution = verdict["resolution"]
    target = verdict["write_target"]

    writable = bool(verdict["writable"])
    write_at = coordinate if writable else None
    if not writable and target and resolution.get("status") == "resolved":
        # The shown cell mirrors an input elsewhere — that leaf is where a write
        # lands, and cell_verdict has already ruled it a real input.
        leaf = cell_verdict(graph, target, protection=protection, labels=labels,
                            validation=_validations_by_cell(knowledge).get(target))
        if leaf["writable"]:
            writable, write_at = True, target

    if write_at and write_at == target and verdict.get("target"):
        cell_row = dict(verdict["target"])
    else:
        cell_row = {field: verdict[field] for field in CELL_FIELDS}

    return {
        "coordinate": coordinate,
        "write_at": write_at,
        "writable": writable,
        "mechanism": _mechanism({**verdict, "writable": writable}, validation),
        "quantity": quantity,
        "verb": _verb(direction, quantity),
        "action": action,
        # The value the writer would be replacing: the leaf's when the write lands
        # on a resolved leaf, otherwise the value shown at the coordinate asked about.
        "current_value": (resolution.get("target_value")
                          if (target and write_at == target)
                          else verdict["value"]),
        "cell": cell_row,
        "lever": lever,
        "write_via": "evaluate_change" if lever else "manual",
        "refusal": None if writable else verdict["reason"],
        "driven_by": verdict["driven_by"] if not writable else [],
        "change_instead": verdict["change_instead"] if not writable else [],
        "context": context or {},
    }


def _assembly_steps(graph: Any, knowledge: Any, role: str, direction: Optional[str],
                    lever: Optional[str], protection: Any, limit: int) -> tuple[list[dict], list[str]]:
    """The layer-build route: what to do to an assembly to move its U-value."""
    steps: list[dict] = []
    notes: list[str] = []
    assemblies = find_assemblies(graph, knowledge, role)
    if not assemblies:
        notes.append(f"this workbook declares no U-values assembly whose name reads "
                     f"as a {role}")
        return steps, notes

    for assembly in assemblies[:limit]:
        layers = read_layers(graph, knowledge, assembly)
        insulation = _eval._find_insulation(layers) if layers else None
        if insulation is None:
            notes.append(f"assembly {assembly['name']!r} has no layer with both a "
                         f"thickness and a conductivity — nothing to size")
            continue
        context = {"assembly": assembly["name"],
                   "assembly_cell": assembly["designation_cell"],
                   "layer": insulation.get("desc"),
                   "layer_row": insulation.get("row"),
                   "thickness_mm": insulation.get("d_mm"),
                   "lambda_w_mk": insulation.get("lam")}
        verb = _verb(direction, "thickness")
        # Each step names the lever that does exactly that physical thing (test
        # 6, 2026-08-21): thickness → <role>_insulation_thickness_mm, λ →
        # <role>_insulation_lambda. The U-target lever (<role>_u) is the third
        # route and is named in the plan's summary, not on a cell.
        th_lever = f"{role}_insulation_thickness_mm"
        lam_lever = f"{role}_insulation_lambda"
        if insulation.get("thickness_cell"):
            steps.append(_step(
                graph, knowledge, insulation["thickness_cell"],
                quantity="thickness", direction=direction, protection=protection,
                lever=th_lever, context=context,
                action=(f"{verb.capitalize()} the thickness of the "
                        f"{insulation.get('desc') or 'insulation'} layer "
                        f"(currently {insulation.get('d_mm')} mm) in the "
                        f"{assembly['name']!r} assembly on the "
                        f"{assembly['sheet']} sheet.")))
        if insulation.get("lam_cell"):
            lam_verb = _verb(direction, "conductivity")
            steps.append(_step(
                graph, knowledge, insulation["lam_cell"],
                quantity="conductivity", direction=direction, protection=protection,
                lever=lam_lever, context=context,
                action=(f"{lam_verb.capitalize()} the conductivity λ of the "
                        f"{insulation.get('desc') or 'insulation'} layer "
                        f"(currently {insulation.get('lam')} W/(mK)) by specifying a "
                        f"better-performing material in the {assembly['name']!r} "
                        f"assembly.")))

        # A thickness step the resolver could not land (the Variants workbook's
        # 3-argument INDEX) is retried through the λ literal's neighbour — the
        # same value-verified inference the engine writes through, so the plan
        # never calls executable what the write will refuse, nor the reverse.
        for st in steps[-2:]:
            if st.get("quantity") == "thickness" and not st["writable"]:
                lam_step = next((x for x in steps[-2:] if x.get("quantity") == "conductivity"
                                 and x.get("writable") and x.get("write_at")), None)
                if lam_step:
                    from .resolve_input import infer_thickness_cell
                    nodes = getattr(graph, "nodes", None) or {}
                    guess = infer_thickness_cell(
                        lam_step["write_at"], insulation.get("d_mm"),
                        lambda c: (nodes.get(c) or {}).get("value"))
                    if guess and (nodes.get(guess) or {}).get("formula") is None:
                        st["writable"], st["write_at"], st["refusal"] = True, guess, None
                        st["shown_at"] = insulation["thickness_cell"]
                        st["mechanism"] = "variant_table_literal"
                        st["current_value"] = (nodes.get(guess) or {}).get("value")

        # Whatever the two cells above ruled, the row's own constants are where a
        # person types. On the measured roof this is the material picker.
        blocked = [s for s in steps[-2:] if not s["writable"]]
        if blocked:
            named = {s["write_at"] for s in steps if s["write_at"]}
            for entry in _row_writables(graph, knowledge, insulation,
                                        protection=protection):
                if entry["coordinate"] in named:
                    continue
                quantity = entry["quantity"]
                if quantity == "material":
                    action = (f"Select a different entry for "
                              f"{entry['label'] or 'this layer'} (currently "
                              f"{entry['value']!r}) in the {assembly['name']!r} "
                              f"assembly — the layer's thickness and λ follow the "
                              f"component chosen, they are not typed.")
                else:
                    action = (f"{_verb(direction, quantity).capitalize()} the "
                              f"{quantity} at {entry['coordinate']} (currently "
                              f"{entry['value']!r}) in the {assembly['name']!r} "
                              f"assembly.")
                steps.append(_step(
                    graph, knowledge, entry["coordinate"], quantity=quantity,
                    direction=direction, protection=protection, lever=None,
                    context=context, action=action))
    return steps, notes


def _named_range_steps(graph: Any, knowledge: Any, names: Iterable[str],
                       direction: Optional[str], lever: Optional[str],
                       protection: Any, limit: int) -> tuple[list[dict], list[str]]:
    steps: list[dict] = []
    notes: list[str] = []
    for name in names:
        cells = _cells_of(knowledge, name)
        if not cells:
            notes.append(f"this workbook declares no named range {name!r}")
            continue
        spec = _eval._LEVER_SPECS.get(lever or "", {})
        for coord in cells[:limit]:
            steps.append(_step(graph, knowledge, coord, quantity="value",
                               direction=direction, protection=protection,
                               lever=lever,
                               action=spec.get("action")
                               or f"Set {name} at {coord}.",
                               context={"named_range": name,
                                        "range_size": len(cells)}))
    return steps, notes


def _concept_steps(session: Any, graph: Any, knowledge: Any, subject: str,
                   direction: Optional[str], protection: Any,
                   limit: int) -> tuple[list[dict], list[str]]:
    """Fallback: let the concept index name candidates when no lever matched."""
    try:
        from .concept_index import locate_concept
        found = locate_concept(session, subject, limit=limit)
    except Exception as exc:  # noqa: BLE001 — no index is a degraded answer, not a crash
        return [], [f"concept lookup unavailable: {exc}"]
    steps: list[dict] = []
    for result in (found.get("results") or [])[:limit]:
        coord = result.get("coordinate")
        if not coord:
            continue
        steps.append(_step(graph, knowledge, coord, quantity="value",
                           direction=direction, protection=protection, lever=None,
                           action=(f"Change {result.get('label') or coord} "
                                   f"(matched on {result.get('matched_on') or 'name'})."),
                           context={"concept_match": result.get("name")
                                    or result.get("designation")}))
    return steps, []


# ── the tool ──────────────────────────────────────────────────────────────────

PREMISE = ("PHPP computes U-values from layer builds and component lookups, so a "
           "U-value cannot be written directly — what follows are the inputs that "
           "produce it.")


def change_plan(session: Any, intent: str, *, limit: int = _DEFAULT_LIMIT,
                protection: Any = None) -> dict:
    """Map a desired change onto the cells that must actually change in THIS file.

    ``session`` is a ``phpp_brain.BrainSession`` (anything with ``.graph`` and
    ``.knowledge``).  Returns::

        {"intent", "direction", "subject", "lever", "premise",
         "steps":   [{coordinate, write_at, writable, mechanism, quantity, verb,
                      action, current_value, cell (CELL_FIELDS), lever, write_via,
                      refusal, driven_by, change_instead, context}],
         "blocked": [ ... same shape, writable False ... ],
         "notes": [...], "evidence": {"lane": "file_graph"}}

    ``steps`` are the ones a person can act on; ``blocked`` are the cells that were
    considered and refused, carried rather than hidden so the reason (D13, usually)
    is visible.  Nothing here writes: a step whose ``lever`` is set can be executed
    through ``evaluate_change``, which owns the only write path.
    """
    graph = getattr(session, "graph", None)
    knowledge = getattr(session, "knowledge", None)
    if graph is None and hasattr(session, "nodes"):
        graph = session
    if graph is None:
        return {"error": "no compiled graph on this session", "steps": [],
                "blocked": [], "notes": []}
    if protection is None:
        path = getattr(session, "path", None) or getattr(session, "file_path", None)
        if path:
            try:
                from .resolve_input import protection_model
                protection = protection_model(path)
            except Exception:  # noqa: BLE001 — protection is optional context
                protection = None

    parsed = parse_intent(intent)
    lever = parsed["lever"]
    direction = parsed["direction"]
    spec = _eval._LEVER_SPECS.get(lever or "", {})
    notes: list[str] = []
    steps: list[dict] = []

    if lever and spec.get("kind") == "u_value":
        steps, notes = _assembly_steps(graph, knowledge, _LEVER_ROLE[lever],
                                       direction, lever, protection, limit)
    elif lever and spec.get("named_ranges"):
        steps, notes = _named_range_steps(graph, knowledge, spec["named_ranges"],
                                          direction, lever, protection, limit)
    elif lever:
        # A lever the catalogue itself declares un-writable (window_uw, glazing_g):
        # the change is a certified-component choice.  The concept index is NOT
        # consulted here — measured, it answers "window Uw" with error-message
        # strings off the Data sheet, and a plausible-looking wrong coordinate is
        # worse than the true statement that no scalar input backs this quantity.
        notes.append(spec.get("action") or "this lever is a component selection")
        notes.append("no scalar input backs this quantity in this workbook — it "
                     "follows from the component picked, so the change is made in "
                     "the component list, not by typing a number")
    else:
        steps, notes = _concept_steps(session, graph, knowledge, parsed["subject"],
                                      direction, protection, limit)

    actionable = [s for s in steps if s["writable"]][:_MAX_STEPS]
    blocked = [s for s in steps if not s["writable"]][:_MAX_STEPS]
    if not actionable and blocked:
        notes.append("every cell considered is computed by the workbook; D13 "
                     "forbids writing a constant over a formula, so the change has "
                     "to be made at the inputs listed under change_instead")

    return {
        "intent": parsed["intent"],
        "direction": direction,
        "subject": parsed["subject"],
        "lever": lever,
        "premise": PREMISE,
        "steps": actionable,
        "blocked": blocked,
        "notes": notes,
        "evidence": {"lane": "file_graph",
                     "note": "every coordinate and current value here was read "
                             "from this workbook's compiled graph"},
    }

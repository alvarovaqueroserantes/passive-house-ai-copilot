"""The lever vocabulary — a leaf contract module that imports nothing.

This is the one place that says what a *lever* is: the finite set of design
changes a caller may ask for, what each one WRITES, and the sentence the
platform shows when it cannot write it.  It deliberately imports nothing from
:mod:`app` (only ``typing``), so the dependency runs one way — contract →
openpyxl write strategies (:mod:`app.phpp_graph_eval`) → tool layer
(:mod:`app.toolkit`, :mod:`app.change_plan`) — and no consumer re-derives the
taxonomy from the shape of a dict.

**Why this is a contract and not a naming exercise.**  Two production defects,
both measured on the real EN V10.6 workbook, were the *description* of a lever
and its *execution* disagreeing while every gate stayed green:

* ``ventilation_hr_efficiency`` was declared ``kind: "scalar"`` against
  ``Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet``.  That name does not
  hold an efficiency in V10.6 — it resolves to ``Ventilation!K86:M86``, whose
  value is the text ``"1-Inside thermal envelope"``, i.e. where the unit SITS.
  Writing ``0.90`` there was accepted, reported ``applied`` with
  ``not_writable: []`` and a **verified** recalc, and returned heating
  +25.5 kWh/(m²a) and PER −94.0: impossible for a heat-recovery improvement,
  served as an exact number.  *A ``scalar`` lever whose named range resolves to
  text is a silent-corruption bug, not a bad input.*
* ``wall_u: 0.022`` was **described** as "the insulation layer's λ" and
  **executed** as a target U-value: the engine solved and wrote 175 → 600 mm of
  the same mineral wool while three answers said "λ → 0.022 (PIR)".  A true
  number on a false cause.

So the invariants below are the two halves of that sentence held together.
:func:`_validate` runs at import, so a malformed spec fails the import of this
module — measured: ``ValueError``, propagating out of the ``import`` statement,
at process start — instead of raising a ``KeyError`` in the middle of a user's
turn.  A deploy sees it; a caller never does.

**What this module cannot check, stated so nobody assumes otherwise.**  It has
no workbook, so it cannot ask a file what a cell holds; the general form of that
question is answered by ``tests/test_phpp_graph_eval.py::
test_no_numeric_lever_targets_a_cell_holding_text``, which is ``slow`` because
it needs the real file.  What is checkable here is the *recorded* half:
:data:`TEXT_VALUED_NAMED_RANGES` is a register of names measured to hold text,
and a numeric-write lever that reaches for one is refused at declaration time.
And no validator can decide that an English sentence is a true account of what
code does — :data:`_ACTION_MUST_NAME` only pins that the action names the
quantity its ``kind`` writes (λ / mm / a target U), which is precisely the
discriminator that was wrong in the ``wall_u`` case.
"""
from __future__ import annotations

from typing import Literal, Required, TypedDict, get_args

#: Every write semantics :func:`app.phpp_graph_eval._apply_changes` can action.
#: Adding a member here without adding its branch there is caught by
#: ``tests/test_lever_spec.py`` — the dispatch's final ``else`` is the *scalar*
#: path, so an unrecognised kind is silently executed as a scalar, which is the
#: exact failure mode this vocabulary exists to make impossible.
LeverKind = Literal[
    "scalar",
    "column",
    "area_scale",
    "climate",
    "component",
    "not_an_input",
    "u_value",
    "insulation_lambda",
    "insulation_thickness",
]

#: The nine members of :data:`LeverKind`, as a runtime value.
#: ``typing.get_args`` is the single source — the tuple is never retyped.
LEVER_KINDS: frozenset[str] = frozenset(get_args(LeverKind))

#: Kinds that write a NUMBER into a workbook cell.  ``climate`` is deliberately
#: absent: it shares the scalar write path but its value is a station *name*,
#: which is why it carries its own kind instead of an exemption.
NUMERIC_WRITE_KINDS: frozenset[str] = frozenset({"scalar", "column", "area_scale"})

#: Kinds that identify their target by ``role`` rather than by a defined name.
ROLE_KINDS: frozenset[str] = frozenset(
    {"u_value", "insulation_lambda", "insulation_thickness"})

#: Kinds that must name at least one defined range, because that is the only
#: thing they have to resolve a target from.
NAMED_RANGE_KINDS: frozenset[str] = frozenset(
    {"scalar", "column", "area_scale", "climate"})

#: The unenforced naming contract, enforced.  ``phpp_graph_eval`` builds lever
#: names by concatenation — ``f"{role}_u"``, ``f"{role}_insulation_thickness_mm"``,
#: ``f"{role}_insulation_lambda"`` — and a missing member is a ``KeyError``
#: raised inside a user's turn.  :func:`_validate` asserts all three exist for
#: every role in :data:`ROLE_KEYWORDS`.
DERIVED_LEVER_SUFFIXES: tuple[str, ...] = (
    "_u", "_insulation_lambda", "_insulation_thickness_mm")

#: Defined names MEASURED to resolve to a text-valued cell in PHPP V10.6.
#: Measured 2026-08-29 on ``testdata/phpp/PHPP_EN_V10.6_Variants_AKTUELL.xlsx``:
#: ``Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet`` → ``Ventilation!K86:M86``
#: → ``'1-Inside thermal envelope'``.  This is a REGISTER OF RECORDED FACTS, not
#: an oracle: it refuses the regression that shipped and any lever that reaches
#: for the same name, and it cannot know about a name nobody has measured.
TEXT_VALUED_NAMED_RANGES: frozenset[str] = frozenset({
    "Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet",
})

#: The token a lever's ``action`` must contain, per kind.  The ``wall_u``
#: incident was an action naming λ while the engine solved a thickness for a
#: target U; these three kinds are exactly the ones that incident split apart,
#: so each must say aloud which of the three quantities it writes.
_ACTION_MUST_NAME: dict[str, str] = {
    "u_value": "TARGET U",
    "insulation_lambda": "λ",
    "insulation_thickness": "mm",
}


class LeverSpec(TypedDict, total=False):
    """One lever's write specification.

    ``kind`` and ``action`` are required of every lever; the rest are required
    *by kind*, which is what :func:`_validate` checks.
    """

    kind: Required[LeverKind]
    #: The human-readable step, shown whenever the lever cannot be written.
    #: It must describe what this ``kind`` actually executes — see the module
    #: docstring's second incident.
    action: Required[str]
    #: Candidate defined-name names, tried in order; the first that exists in
    #: the workbook is used.  Empty on a ``not_an_input`` refusal.
    named_ranges: list[str]
    #: ``u_value`` / ``insulation_*``: which assembly this writes into.
    role: str
    #: ``component``: the workbook catalogue the value is validated against.
    option_list: str
    #: ``not_an_input``: the lever that DOES exist and does this job.
    instead: str
    #: ``component``: the catalogue's entries are formulas on this file, so the
    #: option string has to be evaluated rather than read.
    conditional_options: bool
    #: A noun phrase for the thing the lever selects, used in prose.
    description: str
    #: Informational: where the workbook's data validation for this lever lives.
    validation_cell: str
    #: Read by ``_apply_changes``' scalar branch (``transform == "fraction"``).
    #: **Carried by no lever today** — that branch and its ``_to_fraction`` helper
    #: are queued for deletion as their own revertable commit (plan §3.4 D2).
    #: It is declared here so the contract describes exactly what the executor
    #: reads: the two halves get removed together, or not at all.
    transform: str


#: Every key a spec may carry, from :class:`LeverSpec`.  A misspelled OPTIONAL
#: key is the quiet defect the required ones are already guarded against:
#: ``conditional_options`` mistyped does not raise — it silently drops the
#: certification selector out of the write ordering and out of the
#: evaluated-option path, and the turn still reports success.
LEVER_SPEC_KEYS: frozenset[str] = frozenset(LeverSpec.__annotations__)


# ── Lever → workbook write specification ───────────────────────────────────────
#
# Each lever maps to one or more *candidate* named-range names (German + English
# variants).  Only the first name that actually exists in the workbook is used.
# ``kind`` controls the write semantics; ``action`` is the human-readable string
# returned when a lever cannot be written.

# German → English keyword hints for U-value assembly role matching.
ROLE_KEYWORDS: dict[str, list[str]] = {
    "wall": ["wall", "wand", "mauer", "aussenwand", "fassade"],
    "roof": ["roof", "dach", "ceiling", "decke"],
    "floor": ["slab", "bodenplatte", "kellerdecke", "floor slab", "suspended"],
}

# Layer names that identify the thermal-insulation layer (complementary to the
# minimum-λ heuristic, which can be fooled by thin low-λ finishes like plaster).
INSULATION_HINTS: tuple[str, ...] = (
    "insulation", "dämm", "daemm", "damm", "isolation", "isolier", "pir", "eps",
    "xps", "mineral", "wool", "isover", "ecocell", "cellulose", "fibreglass",
    "fiberglass", "rockwool", "glasswool",
)

LEVER_SPECS: dict[str, LeverSpec] = {
    "n50": {
        "named_ranges": ["Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel"],
        "kind": "scalar",
        "action": "Set the pressure-test air change rate (n50) in 'Ventilation'.",
    },
    "overhang_depth_m": {
        "named_ranges": ["Verschattung_Tiefe_Ueberstand"],
        "kind": "column",
        "action": "Increase the horizontal overhang depth in 'Shading'.",
    },
    # ``ventilation_hr_efficiency`` was a scalar writing
    # ``Lueftung_Effektiver_Waermebereitstellungsgrad_Geraet``. That name does NOT
    # hold an efficiency in V10.6: it resolves to Ventilation!K86:M86, whose value
    # is the text ``"1-Inside thermal envelope"`` — where the unit SITS — and whose
    # chain runs K86 -> D86 -> Variants!E841. Writing 0.90 there was accepted,
    # reported ``applied`` with ``not_writable: []`` and a **verified** recalc, and
    # returned heating demand +25.5 kWh/(m²a) and PER -94.0: physically impossible
    # for a heat-recovery improvement, and the platform presented it as exact. That
    # is the one failure mode this platform must never have.
    #
    # The real effective efficiency is the OUTPUT ``Ventilation!L32``
    # (``Output_Effektiver_Waermebereitstellungsgrad``, 0.795 here), derived from
    # the certified unit — exactly like Uw from the glazing. So the efficiency is a
    # refusal and the unit is the lever.
    "ventilation_unit_component": {
        "kind": "component",
        "option_list": "PHPP_Komponenten_Liste_Waermerueckgewinnungsgeraet",
        "action": "Pick a certified ventilation unit from the workbook's unit list — "
                  "PHPP derives the effective heat-recovery efficiency from the "
                  "component record, so an efficiency cannot be typed in.",
    },
    "ventilation_hr_efficiency": {
        "named_ranges": [],
        "kind": "not_an_input",
        "instead": "ventilation_unit_component",
        "action": "Heat-recovery efficiency is a component lookup, not a cell anyone "
                  "writes: PHPP computes the effective rate from the certified "
                  "ventilation unit plus duct losses and the unit's location. Use "
                  "'ventilation_unit_component' and pass a unit name from this "
                  "workbook's own certified list.",
    },
    # ── insulation: three levers per element, each saying what it writes ──────
    #
    # Test 6 (2026-08-21) found that ``wall_u`` was described as "the insulation
    # layer's conductivity λ" while the engine solved a THICKNESS for a target
    # U: ``wall_u: 0.022`` wrote 175 → 600 mm of the same mineral wool and the
    # answer told the user "λ → 0.022 (PIR)". A true number on a false cause.
    # So the physical action is now the lever: λ (the material, thickness
    # unchanged), thickness in mm (add insulation, material unchanged), and the
    # U target (the engine solves the thickness, λ unchanged) — and every write
    # reports the cell, the old and the new value.
    "wall_u": {
        "kind": "u_value",
        "role": "wall",
        "action": "TARGET U-value in W/(m²K): the wall insulation thickness is solved "
                  "and written to reach it (λ unchanged). To change the material use "
                  "wall_insulation_lambda; to add a given thickness use "
                  "wall_insulation_thickness_mm.",
    },
    "roof_u": {
        "kind": "u_value",
        "role": "roof",
        "action": "TARGET U-value in W/(m²K): the roof insulation thickness is solved "
                  "and written to reach it (λ unchanged). See roof_insulation_lambda / "
                  "roof_insulation_thickness_mm for the explicit physical levers.",
    },
    "floor_u": {
        "kind": "u_value",
        "role": "floor",
        "action": "TARGET U-value in W/(m²K): the floor-slab insulation thickness is "
                  "solved and written to reach it (λ unchanged). See "
                  "floor_insulation_lambda / floor_insulation_thickness_mm.",
    },
    "wall_insulation_lambda": {
        "kind": "insulation_lambda", "role": "wall",
        "action": "Set the wall insulation layer's conductivity λ in W/(mK) — a "
                  "different material at the SAME thickness (e.g. 0.035 mineral wool "
                  "→ 0.022 PIR).",
    },
    "roof_insulation_lambda": {
        "kind": "insulation_lambda", "role": "roof",
        "action": "Set the roof insulation layer's conductivity λ in W/(mK) — a "
                  "different material at the SAME thickness.",
    },
    "floor_insulation_lambda": {
        "kind": "insulation_lambda", "role": "floor",
        "action": "Set the floor-slab insulation layer's conductivity λ in W/(mK) — a "
                  "different material at the SAME thickness.",
    },
    "wall_insulation_thickness_mm": {
        "kind": "insulation_thickness", "role": "wall",
        "action": "Set the wall insulation layer's thickness in mm — add insulation "
                  "of the SAME material (e.g. 175 → 300 mm).",
    },
    "roof_insulation_thickness_mm": {
        "kind": "insulation_thickness", "role": "roof",
        "action": "Set the roof insulation layer's thickness in mm — add insulation "
                  "of the SAME material.",
    },
    "floor_insulation_thickness_mm": {
        "kind": "insulation_thickness", "role": "floor",
        "action": "Set the floor-slab insulation layer's thickness in mm — add "
                  "insulation of the SAME material.",
    },
    # ── climate ────────────────────────────────────────────────────────────────
    #
    # PHPP resolves ONE of ~995 BODYE climate datasets through Klima_Standort
    # (Climate!D12), a plain input cell — no formula — behind a data-validation
    # list. Everything downstream moves with it: degree hours, solar radiation,
    # the ground model, the cooling limit. It is the single highest-leverage
    # categorical choice in the file and it was not a lever at all.
    #
    # `kind: "climate"` rather than `"scalar"` on purpose. The write path is the
    # same, but the value is a station NAME, and the class-wide guard added with
    # the ventilation fix asserts that no scalar/column/area_scale lever targets a
    # cell holding text. That guard is right and this lever is legitimately
    # categorical, so it gets its own kind instead of an exemption.
    "climate_dataset": {
        "named_ranges": ["Klima_Standort"],
        "kind": "climate",
        "validation_cell": "Climate!D12",
        "action": "Pick a climate data set from this workbook's own BODYE climate "
                  "list. The options are filtered by the country in Climate!D9, so "
                  "a station from another country needs that changed first.",
    },
    "summer_temp_increase_k": {
        "named_ranges": ["Klima_Temperaturerhoehung_Sommer"],
        "kind": "scalar",
        "action": "Raise the summer temperature applied to the climate data set [K] "
                  "— the usual way to test a warming scenario without changing "
                  "station.",
    },
    "climate_country": {
        "named_ranges": [],
        "kind": "not_an_input",
        "instead": "climate_dataset",
        "action": "The country (Climate!D9) only filters which stations the "
                  "Climate!D12 dropdown offers; it carries no climate data of its "
                  "own. Pass 'climate_dataset' with a station name.",
    },
    # ── categorical component picks ────────────────────────────────────────────
    #
    # A window's U-value is not a PHPP input.  Measured on the reference file:
    # ``Windows!U23`` (glazing) is ``=G23``, ``Windows!G23`` is an INDEX() into the
    # window-type table, and the type's glazing is a *validated pick* from
    # ``PHPP_Komponenten_Liste_Verglasung``.  You pick a certified component and
    # the U follows.  These two levers therefore take a **component name**, not a
    # number, and they are written into every cell this workbook validates against
    # that catalogue (see :func:`app.component_select.component_cells`).
    "glazing_component": {
        "kind": "component",
        "option_list": "PHPP_Komponenten_Liste_Verglasung",
        "action": "Pick a certified glazing from the workbook's glazing list — "
                  "PHPP derives Ug and g from the component record, so a U-value "
                  "cannot be typed in.",
    },
    "window_frame_component": {
        "kind": "component",
        "option_list": "PHPP_Komponenten_Liste_Fensterrahmen",
        "action": "Pick a certified window frame from the workbook's frame list — "
                  "PHPP derives Uf, frame width and Ψ-spacer from the component "
                  "record.",
    },
    # ``window_uw`` / ``glazing_g`` are *outcomes*, not inputs: nothing in PHPP
    # accepts them.  They stay in the vocabulary because callers (and the model)
    # reach for them, but they now refuse **constructively** — naming the
    # categorical lever that does exist instead of ending the conversation.
    "window_uw": {
        "named_ranges": [],
        "kind": "not_an_input",
        "instead": "glazing_component",
        "action": "Uw is a component lookup, not a cell anyone writes: PHPP "
                  "computes it from the glazing + frame chosen for each window "
                  "type in 'Windows' plus the installation Ψ. Use "
                  "'glazing_component' or 'window_frame_component' and pass a "
                  "component name from this workbook's own certified list.",
    },
    "glazing_g": {
        "named_ranges": [],
        "kind": "not_an_input",
        "instead": "glazing_component",
        "action": "The g-value is a component lookup, not a cell anyone writes: it "
                  "comes with the glazing record chosen in 'Windows'. Use "
                  "'glazing_component' and pass a glazing name from this "
                  "workbook's own certified list.",
    },
    "window_area_scale": {
        "named_ranges": ["Fenster_Rohbaumasze_Breite", "Fenster_Rohbaumasze_Hoehe"],
        "kind": "area_scale",
        "action": "Scale glazing width/height in 'Windows'.",
    },
    # ── the standard the file is checked against ───────────────────────────────
    #
    # Test 7 (2026-08-21, conversation 787d964f7cff) turn 3: "check it against the
    # EnerPHit component method instead of Classic". The limits in Verification
    # column K follow whichever standard the file selects — this file says 30/1/75
    # (BODYE Low Energy Building) — so the agent had no EnerPHit limit in the file at
    # all and answered from the corpus, then from memory. The selector is a plain
    # list-validated input behind ``Nachweis_Zertifizierungstyp``, and switching it
    # makes PHPP write its own EnerPHit limits (``docs/phpp-graph.md``).
    # Measured on the reference workbook, once the file is a
    # retrofit: T11 := "22-EnerPHit (Energy demand method)" moves Verification!K36
    # 30 → 25 and K43 stays 1; method 21 makes K36 read "-" (the component method
    # applies no heating-demand criterion) and AA18 TRUE.
    #
    # ``kind: "component"`` on purpose — it is a validated categorical pick and
    # every existing piece of machinery (the option enumerator, the refusal that
    # carries the vocabulary, the catalogue) already speaks that kind. It also
    # carries ``named_ranges``, which pins the write to the ONE cell the defined
    # name resolves to instead of every cell that shares the list.
    #
    # NOT a KPI lever: the selector's forward cone contains no KPI (§5(b) — "no KPI
    # value changes"). It changes what the file is CHECKED against, never what it
    # demands. An answer must say so.
    #
    # ``conditional_options`` marks the one list on this file whose entries are
    # FORMULAS. It buys two things (unit C2): a refusal that quotes the guard and
    # names the lever that unlocks it, and — when ``new_build_or_retrofit`` travels
    # in the same change-set — an option string evaluated from ``Data!A124/A125``'s
    # own formula, so "make it a retrofit AND check it against EnerPHit" is one
    # call. Measured 2026-08-23 through ``evaluate_designs``: method 22 → K36 = 25,
    # AA18 FALSE; method 21 → K36 = "-", AA18 TRUE; K43 = 1 and no KPI moves under
    # either. It is also why this lever is written LAST in ``_apply_changes``.
    "certification_standard": {
        "kind": "component",
        "option_list": "PHPP_Daten_Zertifizierungstyp",
        "named_ranges": ["Nachweis_Zertifizierungstyp"],
        "conditional_options": True,
        "description": "the certification standard the file is checked against "
                       "(PHPP picks the Verification limits from it)",
        "action": "Pick the certification standard from this workbook's own list "
                  "(Verification 'Planned energy standard'). It changes the limits "
                  "PHPP checks against, not the building — no KPI moves. The "
                  "EnerPHit options are offered only on a retrofit file: this "
                  "workbook computes them as blanks while 'New building / Retrofit' "
                  "says new building, so send 'new_build_or_retrofit': '2-Retrofit' "
                  "in the SAME change-set — that is what makes the option exist, "
                  "and it is a claim about the building the user has to have made.",
    },
    # The prerequisite the workbook itself states: Data!A124/A125 (the two EnerPHit
    # options) are ``=IF(Verification!AC9=1,"",...)`` and Verification!W11 reads
    # "EnerPHit is only possible for retrofits". Without this lever the refusal
    # above names a step the platform cannot take — and B2a left it namable but not
    # TAKEABLE, because a second what-if cannot be chained onto a recalculated copy
    # (openpyxl will not re-open a LibreOffice-produced workbook). Sending both in
    # one change-set is the route: this one is written first, and the EnerPHit
    # option is then derived from the file's own formula. Writing it re-labels the
    # project from new build to retrofit — a semantic claim about the building, so
    # it is only ever written when the user asks for it.
    "new_build_or_retrofit": {
        "kind": "component",
        "option_list": "PHPP_Daten_Neubau_Modernisierung",
        "named_ranges": ["Nachweis_Neubau_Modernisierung"],
        "description": "whether the file is verified as a new building or a retrofit "
                       "(PHPP offers the EnerPHit standards only for retrofits)",
        "action": "Say whether this project is verified as a new building or a "
                  "retrofit, using this workbook's own list. This is a claim about "
                  "the BUILDING, not a design change — only set it when the user "
                  "says the project is a retrofit.",
    },
}


# ── the contract, checked where it is declared ────────────────────────────────


def _validate(specs: dict[str, LeverSpec] | None = None) -> None:
    """Refuse a malformed vocabulary at IMPORT, not at recalculation.

    Every clause below is a defect that reached a real answer, or the structural
    precondition of one.  A violation raises ``ValueError`` out of this module's
    own body, so the first ``import app.lever_spec`` — which
    :mod:`app.phpp_graph_eval` performs at its own import — fails at process
    start, where a deploy can see it, rather than mid-turn where the caller sees
    a stack trace instead of a number.

    Passing ``specs`` runs the same clauses over a candidate table; the default
    is the live one.  It is called on this module at import.
    """
    table = LEVER_SPECS if specs is None else specs
    bad: list[str] = []

    for lever, spec in table.items():
        kind = spec.get("kind")

        # 0. Every key must be one a reader actually reads.  A misspelling here
        #    raises nothing and changes nothing — the lever just quietly loses
        #    the behaviour the key was meant to give it.
        unknown = sorted(set(spec) - LEVER_SPEC_KEYS)
        if unknown:
            bad.append(f"{lever}: unknown key(s) {unknown} — nothing reads them, "
                       f"so the spec says one thing and does another")

        # 1. The kind must be one the executor can action.  The dispatch's final
        #    ``else`` is the scalar path, so an unknown kind is not an error at
        #    runtime — it is silently WRITTEN AS A NUMBER.
        if kind not in LEVER_KINDS:
            bad.append(f"{lever}: kind {kind!r} is not one of {sorted(LEVER_KINDS)}")
            continue

        # 2. A lever that cannot be written must still say what the human does.
        action = spec.get("action")
        if not action or not str(action).strip():
            bad.append(f"{lever}: no action — a refusal with no next step is a "
                       f"dead end")

        # 3. Described == executed, for the three kinds the wall_u incident split
        #    apart.  This pins the quantity the sentence names, not its truth.
        token = _ACTION_MUST_NAME.get(str(kind))
        if token and action and token not in str(action):
            bad.append(f"{lever}: kind {kind!r} writes {token!r} but its action "
                       f"never says so — that divergence is the wall_u defect")

        # 4. A refusal must name a lever that exists, is reachable, and is not
        #    itself a refusal; and it must carry no write targets of its own.
        if kind == "not_an_input":
            alt = spec.get("instead")
            if not alt:
                bad.append(f"{lever}: refuses without naming an alternative")
            elif alt not in table:
                bad.append(f"{lever}: instead={alt!r}, which is not a lever")
            elif table[alt].get("kind") == "not_an_input":
                bad.append(f"{lever}: instead={alt!r}, which also refuses")
            if spec.get("named_ranges"):
                bad.append(f"{lever}: refuses but still carries write targets")

        # 5. A categorical pick with no catalogue makes the model invent a name.
        if kind == "component" and not spec.get("option_list"):
            bad.append(f"{lever}: component lever names no certified catalogue")

        # 6. A role-addressed lever must name a role the matcher knows.
        if kind in ROLE_KINDS and spec.get("role") not in ROLE_KEYWORDS:
            bad.append(f"{lever}: role {spec.get('role')!r} is not one of "
                       f"{sorted(ROLE_KEYWORDS)}")

        # 7. A name-addressed lever has nothing to resolve a target from without
        #    one.
        if kind in NAMED_RANGE_KINDS and not spec.get("named_ranges"):
            bad.append(f"{lever}: kind {kind!r} resolves its target from a "
                       f"defined name and names none")

        # 8. The ventilation defect, refused where it was declared.
        if kind in NUMERIC_WRITE_KINDS:
            for name in spec.get("named_ranges") or ():
                if name in TEXT_VALUED_NAMED_RANGES:
                    bad.append(
                        f"{lever}: kind {kind!r} writes a number, but {name} is "
                        f"recorded as resolving to a TEXT cell — accepting that "
                        f"write is silent corruption reported as verified")

    # 9. The naming contract the write path assumes by concatenation.
    for role in ROLE_KEYWORDS:
        for suffix in DERIVED_LEVER_SUFFIXES:
            if role + suffix not in table:
                bad.append(f"{role + suffix} is missing: the write path builds "
                           f"this name with an f-string and would KeyError "
                           f"inside a user's turn")

    if bad:
        raise ValueError(
            "app.lever_spec: the lever vocabulary is malformed — "
            + "; ".join(bad))


_validate()

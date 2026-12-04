"""S16-C3 — Certification submission REVIEW (not a verdict).

A BODYE-approved certifier does not want a pass/fail assertion from a design-stage
tool — they want to know, requirement by requirement, whether the evidence they'll
need is *in the workbook*, and if not, whether the platform even has a way to
produce it. That's what this module answers.

It reads directly from the uploaded workbook's own compiled formula graph
(``app.phpp_brain``) — never from the parked ISO 52016-1 engine
(``app.certification_pack`` / ``app.engine``), which computes numbers instead of
citing them. Every "evidenced" row below carries a real ``sheet!cell`` coordinate
and the value the graph holds there, resolved through this workbook's own
``defined_names`` (never a hard-coded coordinate that only works on one file).

Four statuses, deliberately not a fifth "pass/fail":
    evidenced               — a real cell + value backs this requirement
    defaulted                — present but not affirmatively entered (PHPP's
                                default was left standing, e.g. blank shading)
    missing                  — the workbook does not carry this evidence at all
    not_evaluable_by_platform — no embeddable certifier-accepted tool exists for
                                this; the honest answer names the standard and the
                                accepted external tools instead of fabricating a
                                number nobody could stand behind (ψ/χ FEM
                                validation is the primary example — there is no
                                certifier-accepted ψ solver embeddable here).

Criteria version: this repo has previously cited "BODYE Criteria v10c", which does
not resolve to a retrievable BODYE document as of 2026-08-18. **v10b (27 May 2022)**
is the retrievable criteria set — https://database.passivehouse.com — and is what
every requirement below is judged against. Every output states this explicitly so
a stale citation is never silently propagated.

Guardrails (see CLAUDE.md):
  - Never claims certification. Only a BODYE-approved certifier certifies a building.
  - n50 in the workbook is always a DESIGN TARGET here, never an as-built
    measurement — this module cannot and does not assert a real n50; it names
    the as-built blower-door test as a required, currently-missing artifact.
  - Every document/output carries DISCLAIMER verbatim.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from . import data as _data
from . import phpp_brain

log = logging.getLogger("arx.cert_review")

# ═══════════════════════════════════════════════════════════════════════════
# Constants — versioning, disclaimers, standards citations
# ═══════════════════════════════════════════════════════════════════════════

CRITERIA_VERSION = "BODYE Criteria v10c (20 Jan 2023, valid with PHPP 10)"
CRITERIA_VERSION_NOTE = (
    "Judged against BODYE 'Criteria for Buildings: Passive House - EnerPHit - BODYE "
    "Low Energy Building', Version 10c as of 20/01/2023 (131 pp.), which is "
    "ingested in this platform's corpus as "
    "'course_pdf:Passivhaus_Building_Certification_Criteria' and is therefore "
    "citable chunk-by-chunk rather than asserted. An earlier build of this file "
    "downgraded the string to v10b on the claim that v10c 'does not resolve to a "
    "retrievable BODYE document'; that claim was false — it came from a text search "
    "for the literal token 'v10c', which the PDF never uses, since its own footer "
    "reads 'Version 10c as of 20/01/2023' on 305 of its 413 chunks."
)
DISCLAIMER = (
    "This is a design-stage SUBMISSION REVIEW, not a Passive House certification "
    "and not a certification pre-check verdict. It never claims a design passes or "
    "fails PH criteria — it reports, requirement by requirement, whether this "
    "workbook carries evidence a certifier will ask for. Only a BODYE-approved "
    "certifier can certify a building. Where a number cannot be independently "
    "defended by this platform (e.g. ψ/χ FEM validation), that is reported as "
    "'not_evaluable_by_platform' naming the accepted standard and tool, not as a "
    "computed value."
)
PSI_STANDARDS = "ISO 10211 (detailed 2D/3D thermal-bridge calc) and ISO 14683 (linear thermal bridges, simplified)"
ACCEPTED_PSI_TOOLS = ["THERM", "Flixo", "HTflux", "Physibel (Trisco/Bisco)", "AnTherm"]
BLOWER_DOOR_STANDARD = "EN 13829 / ISO 9972 (blower-door test method); BODYE airtightness QA protocol"

STATUS_EVIDENCED = "evidenced"
STATUS_DEFAULTED = "defaulted"
STATUS_MISSING = "missing"
STATUS_NOT_EVALUABLE = "not_evaluable_by_platform"
_STATUSES = (STATUS_EVIDENCED, STATUS_DEFAULTED, STATUS_MISSING, STATUS_NOT_EVALUABLE)

PER_LIMITS_KWH_M2A = {"Classic": 60.0, "Plus": 45.0, "Premium": 30.0}

# The shipped-template default for the two Verification-sheet dropdowns (PHPP_EN_V10.6_Variants_Empty.xlsx). A workbook still holding these values has not made a deliberate certification-class claim.
_TEMPLATE_DEFAULT_CLASS = "10-Classic | PER (renewable)"
_TEMPLATE_DEFAULT_TYPE = "10-Passive House"

# ═══════════════════════════════════════════════════════════════════════════
# Graph / named-range helpers
# ═══════════════════════════════════════════════════════════════════════════


def _nr(knowledge: Any, name: str) -> Optional[dict]:
    return (getattr(knowledge, "named_ranges", None) or {}).get(name)


def _cells(knowledge: Any, name: str) -> list[str]:
    rec = _nr(knowledge, name)
    return list(rec["cells"]) if rec else []


def _val(graph: Any, coord: Optional[str]) -> Any:
    if not coord:
        return None
    node = (getattr(graph, "nodes", None) or {}).get(coord)
    return node.get("value") if node else None


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() in ("", "-"))


def _row_of(coord: str) -> Optional[int]:
    m = re.search(r"(\d+)$", coord)
    return int(m.group(1)) if m else None


def _evidence(coord: Optional[str], value: Any, label: Optional[str] = None) -> dict:
    return {"coordinate": coord, "value": value, "label": label}


def _req(id_: str, title: str, source: str, status: str, detail: str,
          evidence: Optional[list[dict]] = None, **extra: Any) -> dict:
    assert status in _STATUSES, status
    out = {
        "id": id_, "title": title, "criterion_source": source,
        "status": status, "detail": detail, "evidence": evidence or [],
    }
    out.update(extra)
    return out


# ═══════════════════════════════════════════════════════════════════════════
# Component resolution against the 1,441-record BODYE certified-component extract
# ═══════════════════════════════════════════════════════════════════════════

#: Shortest certified name that may be matched as a substring. The catalogue holds
#: names as short as "M7" and "HC", and matching those inside a longer string
#: manufactured certificate IDs for products that had none.
_MIN_FUZZY_CHARS = 6

_PHPP_CODE_PREFIX = re.compile(r"^\d{1,3}\w{0,4}-\s*")


def _resolve_component(store: Any, raw_name: Any) -> Optional[dict]:
    """Resolve a workbook-entered product name to a certified BODYE component record.

    Tries an exact case-insensitive name match first (highest confidence — PHPP's
    own component picklist often round-trips the certified name verbatim), then a
    substring match after stripping PHPP's internal "01ud-" style row-code prefix.
    Never invents a match: no candidate → ``resolved: False``.
    """
    if raw_name in (None, "") or not isinstance(raw_name, str):
        return None
    name = raw_name.strip()
    stripped = _PHPP_CODE_PREFIX.sub("", name).strip()
    components = getattr(store, "components", None) or []

    def norm(s: Any) -> str:
        return (s or "").strip().lower()

    for cand_name in (name, stripped):
        exact = [c for c in components if norm(c.get("name")) == norm(cand_name)]
        if exact:
            c = exact[0]
            return {"resolved": True, "confidence": "exact", "queried_name": name,
                    "pk": c.get("pk"), "cert_id": c.get("cert_id"), "name": c.get("name"),
                    "manufacturer": c.get("manufacturer"), "type": c.get("type")}

    # A substring match is only as good as the string. The certified catalogue holds
    # names as short as "M7", "HC" and "LWT", and matching those inside any longer
    # string manufactured certificate IDs: "01ud-Generic M7 wall panel" resolved to
    # certificate 1978 with a manufacturer attached. On a certification document that
    # is indefensible.
    #
    # What separates the good case from the bad one is discriminating power, not
    # fuzziness. A thirty-character certified name appearing verbatim inside the
    # typed value is strong evidence; a two-character one is a coincidence. So the
    # candidate must be long enough to mean something, and it must be the ONLY match
    # — two candidates is an ambiguity, and an ambiguity resolved arbitrarily is the
    # same fabrication in a different shape.
    if stripped and len(stripped) >= _MIN_FUZZY_CHARS:
        hits = [c for c in components
                if len(norm(c.get("name"))) >= _MIN_FUZZY_CHARS
                and (norm(c.get("name")) in norm(stripped)
                     or norm(stripped) in norm(c.get("name")))]
        if len(hits) == 1:
            c = hits[0]
            return {"resolved": True, "confidence": "fuzzy_substring", "queried_name": name,
                    "pk": c.get("pk"), "cert_id": c.get("cert_id"), "name": c.get("name"),
                    "manufacturer": c.get("manufacturer"), "type": c.get("type"),
                    "note": ("Matched by name, not by certificate ID. Confirm against the "
                             "BODYE database before submitting.")}
        if hits:
            # Several certified products share this name fragment. Offer them; pick none.
            return {"resolved": False, "queried_name": name,
                    "did_you_mean": [{"name": c.get("name"),
                                      "manufacturer": c.get("manufacturer"),
                                      "type": c.get("type")} for c in hits[:5]],
                    "note": ("Ambiguous — several certified components match this name "
                             "fragment. A name resembling a certified product is not a "
                             "certificate.")}

    return {"resolved": False, "queried_name": name}


# ═══════════════════════════════════════════════════════════════════════════
# Per-requirement checks
# ═══════════════════════════════════════════════════════════════════════════


def _check_tfa(graph: Any, knowledge: Any) -> dict:
    cells = _cells(knowledge, "Output_EBF")
    coord = cells[0] if cells else None
    value = _val(graph, coord)
    if coord is None:
        return _req("tfa", "Treated floor area (TFA / EBF) derivation",
                     f"{CRITERIA_VERSION} — TFA definition (PHPP Areas sheet)",
                     STATUS_MISSING,
                     "The 'Output_EBF' named range does not resolve in this workbook — "
                     "the graph has no TFA cell to cite.")
    if _blank(value) or (isinstance(value, (int, float)) and value <= 0):
        return _req("tfa", "Treated floor area (TFA / EBF) derivation",
                     f"{CRITERIA_VERSION} — TFA definition (PHPP Areas sheet)",
                     STATUS_MISSING,
                     f"Output_EBF ({coord}) = {value!r} — no rooms/areas have been entered, so no "
                     f"TFA has actually been derived yet (a template's zero default is not evidence).")
    own_cells = _cells(knowledge, "Flaechen_Flaecheneingabe_Eigene_Ermittlung_EBF")
    own_val = _val(graph, own_cells[0]) if own_cells else None
    rule_note = ("a custom/own TFA determination is flagged on the Areas sheet — PHPP's "
                 "standard room-by-room method was bypassed; a certifier will require the "
                 "manual justification for this override"
                 if not _blank(own_val) else
                 "derived by PHPP's standard room-by-room method (no custom-determination flag set)")
    return _req("tfa", "Treated floor area (TFA / EBF) derivation",
                f"{CRITERIA_VERSION} — TFA definition (PHPP Areas sheet)",
                STATUS_EVIDENCED, f"TFA = {value} m² ({coord}); {rule_note}.",
                evidence=[_evidence(coord, value, "Output_EBF")])


def _check_thermal_bridges(graph: Any, knowledge: Any) -> list[dict]:
    lab_cells = _cells(knowledge, "Flaechen_Waermebrueckeneingabe_Bezeichnung")
    psi_by_row = {_row_of(c): c for c in _cells(knowledge, "Flaechen_Waermebrueckeneingabe_Psi")}
    frsi_by_row = {_row_of(c): c for c in _cells(knowledge, "Flaechen_Waermebrueckeneingabe_fRsi")}
    len_by_row = {_row_of(c): c for c in _cells(knowledge, "Flaechen_Waermebrueckeneingabe_Ermittlung_Laenge")}
    bausys_by_row = {_row_of(c): c for c in _cells(knowledge, "Flaechen_Waermebrueckeneingabe_Bausystem")}

    junctions: list[dict] = []
    for lc in lab_cells:
        r = _row_of(lc)
        label = _val(graph, lc)
        if _blank(label):
            continue
        pc, fc, lnc, bc = psi_by_row.get(r), frsi_by_row.get(r), len_by_row.get(r), bausys_by_row.get(r)
        psi_v, frsi_v, len_v, bausys_v = _val(graph, pc), _val(graph, fc), _val(graph, lnc), _val(graph, bc)
        junctions.append({
            "row": r, "label": label,
            "psi": psi_v, "psi_coordinate": pc,
            "length_m": len_v, "length_coordinate": lnc,
            "fRsi": frsi_v, "fRsi_coordinate": fc,
            "certified_connector_link": bausys_v, "certified_connector_coordinate": bc,
        })

    n = len(junctions)
    psi_n = sum(1 for j in junctions if not _blank(j["psi"]))
    frsi_n = sum(1 for j in junctions if not _blank(j["fRsi"]))
    link_n = sum(1 for j in junctions if not _blank(j["certified_connector_link"]))

    if n == 0:
        schedule = _req("thermal_bridge_schedule", "Thermal-bridge (ψ) schedule",
                         f"{CRITERIA_VERSION} — thermal-bridge-free envelope; {PSI_STANDARDS}",
                         STATUS_MISSING,
                         "No labelled junction rows found in the Areas-sheet thermal-bridge table.")
    else:
        status = STATUS_EVIDENCED if psi_n == n else (STATUS_DEFAULTED if psi_n else STATUS_MISSING)
        schedule = _req(
            "thermal_bridge_schedule", "Thermal-bridge (ψ) schedule + fRsi + certified-connector link",
            f"{CRITERIA_VERSION} — thermal-bridge-free envelope; {PSI_STANDARDS}", status,
            f"{n} labelled junctions on the Areas sheet. ψ entered for {psi_n}/{n}; "
            f"fRsi (surface-temperature factor, hygiene check) entered for {frsi_n}/{n}; "
            f"certified-connector binding (Bausystem link) entered for {link_n}/{n}. "
            f"A junction with ψ entered but no certified-connector binding is a number typed "
            f"by the designer, not yet tied to a certified detail.",
            evidence=[_evidence(j["psi_coordinate"], j["psi"], j["label"]) for j in junctions][:20],
            junction_count=n, junctions=junctions[:30],
        )

    fem = _req(
        "thermal_bridge_fem_validation", "FEM/ISO validation behind each ψ value",
        PSI_STANDARDS, STATUS_NOT_EVALUABLE,
        "This platform has no embeddable certifier-accepted ψ solver. The ψ values above are "
        "the workbook's entered numbers — not an independently produced 2D/3D FEM result. A "
        f"certifier will require a named calculation per {PSI_STANDARDS} for every junction, "
        f"produced in one of: {', '.join(ACCEPTED_PSI_TOOLS)}. This is logged as a standing gap "
        "for every junction above, not an error to fix in this platform.",
    )
    return [schedule, fem]


def _check_windows(graph: Any, knowledge: Any, store: Any) -> list[dict]:
    def distinct_names(name: str) -> list[str]:
        vals = [_val(graph, c) for c in _cells(knowledge, name)]
        seen: list[str] = []
        for v in vals:
            if not _blank(v) and v not in seen:
                seen.append(v)
        return seen

    reqs: list[dict] = []
    for req_id, title, nr_name in (
        ("glazing_component", "Glazing resolvable to a certified component ID", "Fenster_Verglasung"),
        ("frame_component", "Window frame resolvable to a certified component ID", "Fenster_Rahmen"),
    ):
        names = distinct_names(nr_name)
        if not names:
            reqs.append(_req(req_id, title, f"{CRITERIA_VERSION} — certified-component evidence",
                              STATUS_MISSING, f"No values entered under '{nr_name}'."))
            continue
        resolved = [(n, _resolve_component(store, n)) for n in names]
        n_ok = sum(1 for _, r in resolved if r and r["resolved"])
        status = STATUS_EVIDENCED if n_ok == len(names) else (STATUS_DEFAULTED if n_ok else STATUS_MISSING)
        reqs.append(_req(
            req_id, title, f"{CRITERIA_VERSION} — certified-component evidence", status,
            f"{len(names)} distinct product name(s) entered; {n_ok}/{len(names)} resolve to a "
            f"certified record in the 1,441-component BODYE extract. Unresolved names are typed "
            f"strings this platform cannot verify against a certificate.",
            evidence=[_evidence(None, r.get("cert_id") or r.get("queried_name"), n) for n, r in resolved],
            resolutions=[r for _, r in resolved],
        ))

    # Ventilation unit: PHPP splits between a full 'compact unit' (heat pump + HRV,
    # resolved via Kompakt_Auswahl_Geraet) and a standalone HRV device
    # (Lueftung_Auswahl_Lueftungsgeraet). Check whichever this workbook uses.
    vent_names: list[str] = []
    for nr_name in ("Kompakt_Auswahl_Geraet", "Lueftung_Auswahl_Lueftungsgeraet"):
        vent_names.extend(distinct_names(nr_name))
    if not vent_names:
        reqs.append(_req("ventilation_component", "Ventilation/MVHR unit resolvable to a certified component ID",
                          f"{CRITERIA_VERSION} — certified-component evidence", STATUS_MISSING,
                          "No ventilation device selection found under either the compact-unit or "
                          "standalone-HRV named ranges."))
    else:
        resolved = [(n, _resolve_component(store, n)) for n in vent_names]
        n_ok = sum(1 for _, r in resolved if r and r["resolved"])
        status = STATUS_EVIDENCED if n_ok == len(vent_names) else (STATUS_DEFAULTED if n_ok else STATUS_MISSING)
        reqs.append(_req(
            "ventilation_component", "Ventilation/MVHR unit resolvable to a certified component ID",
            f"{CRITERIA_VERSION} — certified-component evidence", status,
            f"{len(vent_names)} distinct device name(s) entered; {n_ok}/{len(vent_names)} resolve "
            f"to a certified record in the BODYE extract.",
            evidence=[_evidence(None, r.get("cert_id") or r.get("queried_name"), n) for n, r in resolved],
            resolutions=[r for _, r in resolved],
        ))
    return reqs


def _check_ground(graph: Any, knowledge: Any) -> dict:
    zone_flags = []
    for suffix in ("", "2", "3"):
        for base in ("Erdreich_Art_BP_auf_Erdreich", "Erdreich_Art_aufgestaendert",
                     "Erdreich_Art_beheizter_Keller", "Erdreich_Art_unbeheizter_Keller"):
            cells = _cells(knowledge, f"{base}{suffix}")
            if not cells:
                continue
            v = _val(graph, cells[0])
            if not _blank(v):
                zone_flags.append({"zone": suffix or "1", "type": base.replace("Erdreich_Art_", ""),
                                    "coordinate": cells[0], "value": v})
    if not zone_flags:
        return _req("ground_configuration", "Ground sheet configuration (ISO 13370 boundary type)",
                     f"{CRITERIA_VERSION} — ground-coupled heat loss; ISO 13370",
                     STATUS_MISSING, "No ground-boundary-type checkbox is set on the Ground sheet "
                     "for any of the three configurable zones.")
    zones = sorted({f["zone"] for f in zone_flags})
    return _req(
        "ground_configuration", "Ground sheet configuration (ISO 13370 boundary type)",
        f"{CRITERIA_VERSION} — ground-coupled heat loss; ISO 13370", STATUS_EVIDENCED,
        f"Ground boundary type set for {len(zones)} zone(s): "
        + "; ".join(f"zone {f['zone']}={f['type']} ({f['coordinate']})" for f in zone_flags) + ".",
        evidence=[_evidence(f["coordinate"], f["value"], f"zone {f['zone']} {f['type']}") for f in zone_flags],
    )


def _check_shading(graph: Any, knowledge: Any) -> dict:
    counted = 0
    entered = 0
    sample: list[dict] = []
    for nr_name, label in (
        ("Verschattung_Entfernung_Hori", "horizon distance"),
        ("Verschattung_Abstand_Ueberstand", "overhang distance"),
        ("Verschattung_Abstand_Laibung", "reveal distance"),
    ):
        for c in _cells(knowledge, nr_name):
            v = _val(graph, c)
            counted += 1
            if not _blank(v):
                entered += 1
                if len(sample) < 10:
                    sample.append({"coordinate": c, "value": v, "label": label})
    if counted == 0:
        return _req("shading", "Shading factors entered (vs PHPP default)",
                     f"{CRITERIA_VERSION} — window solar gain / shading", STATUS_MISSING,
                     "Shading-distance named ranges do not resolve in this workbook.")
    if entered == 0:
        return _req("shading", "Shading factors entered (vs PHPP default)",
                     f"{CRITERIA_VERSION} — window solar gain / shading", STATUS_DEFAULTED,
                     f"None of {counted} shading-distance input cells (horizon/overhang/reveal, "
                     "across all windows) are populated — PHPP's default (no shading obstruction) "
                     "is standing, unconfirmed by the designer.")
    status = STATUS_EVIDENCED if entered == counted else STATUS_DEFAULTED
    return _req(
        "shading", "Shading factors entered (vs PHPP default)",
        f"{CRITERIA_VERSION} — window solar gain / shading", status,
        f"{entered}/{counted} shading-distance input cells populated across the Shading sheet's "
        f"per-window rows; the remainder rest on PHPP's default.",
        evidence=sample,
    )


def _check_n50(graph: Any, knowledge: Any) -> list[dict]:
    cells = _cells(knowledge, "Lueftung_Infiltrationsluftwechsel_Drucktestluftwechsel")
    coord = cells[0] if cells else None
    value = _val(graph, coord)
    target = _req(
        "n50_target", "n50 design target",
        f"{CRITERIA_VERSION} — airtightness ≤0.6 /h @ 50 Pa", STATUS_MISSING if _blank(value) else STATUS_EVIDENCED,
        (f"n50 design target = {value} /h ({coord}) — this is the value the workbook's ventilation "
         f"heat-loss calculation uses. It is a DESIGN TARGET, not a measurement."
         if not _blank(value) else "No n50 value found at the workbook's blower-door-input cell."),
        evidence=[_evidence(coord, value, "n50 design target")] if not _blank(value) else [],
    )
    as_built = _req(
        "n50_as_built", "As-built n50 (blower-door test result)",
        BLOWER_DOOR_STANDARD, STATUS_MISSING,
        "No as-built blower-door measurement is recorded anywhere this platform can read. Per "
        "hard guardrail, this review never asserts a real n50 from a design target — the "
        "certifier requires a post-construction blower-door test result per "
        f"{BLOWER_DOOR_STANDARD} before airtightness can be claimed compliant.",
    )
    return [target, as_built]


def _check_per(graph: Any, knowledge: Any, target_class: Optional[str]) -> dict:
    cells = _cells(knowledge, "Output_Primaerenergiekennwert")
    coord = cells[0] if cells else None
    value = _val(graph, coord)
    if _blank(value) or (isinstance(value, (int, float)) and value <= 0):
        return _req("per", "Primary Energy Renewable (PER) demand",
                     f"{CRITERIA_VERSION} — PER limits (Classic 60 / Plus 45 / Premium 30 kWh/(m²·a))",
                     STATUS_MISSING,
                     f"Output_Primaerenergiekennwert = {value!r} — with no building entered, PHPP's "
                     f"PER formula returns its zero/blank default, not a derived demand.")
    limit = PER_LIMITS_KWH_M2A.get(target_class or "Classic")
    return _req(
        "per", "Primary Energy Renewable (PER) demand",
        f"{CRITERIA_VERSION} — PER limits (Classic 60 / Plus 45 / Premium 30 kWh/(m²·a))",
        STATUS_EVIDENCED,
        f"PER = {value:.1f} kWh/(m²·a) ({coord})"
        + (f"; class-dependent limit for '{target_class}' = {limit} kWh/(m²·a)."
           if limit is not None else "; certification class not resolved, so no limit is applied here."),
        evidence=[_evidence(coord, value, "Output_Primaerenergiekennwert")],
    )


def _check_overheating(graph: Any, knowledge: Any) -> dict:
    cells = _cells(knowledge, "Output_Uebertemperaturhaeufigkeit")
    coord = cells[0] if cells else None
    value = _val(graph, coord)
    if _blank(value):
        return _req("overheating", "Overheating frequency (hours > 25 °C)",
                     f"{CRITERIA_VERSION} — overheating ≤10% of hours", STATUS_MISSING,
                     "Output_Uebertemperaturhaeufigkeit is blank.")
    return _req(
        "overheating", "Overheating frequency (hours > 25 °C)",
        f"{CRITERIA_VERSION} — overheating ≤10% of hours", STATUS_EVIDENCED,
        f"Overheating frequency = {value} ({coord}), as stored by the workbook's own cell — "
        f"confirm against the cell's number format (fraction vs already-percentage) before "
        f"quoting a % figure; this review reports the raw graph value only.",
        evidence=[_evidence(coord, value, "Output_Uebertemperaturhaeufigkeit")],
    )


def _check_certification_class(graph: Any, knowledge: Any) -> tuple[dict, Optional[str]]:
    class_cells = _cells(knowledge, "Nachweis_Klasse")
    type_cells = _cells(knowledge, "Nachweis_Zertifizierungstyp")
    id_cells = _cells(knowledge, "Nachweis_Zertifikats_ID")
    class_coord = class_cells[0] if class_cells else None
    type_coord = type_cells[0] if type_cells else None
    class_val = _val(graph, class_coord)
    type_val = _val(graph, type_coord)
    id_vals = [_val(graph, c) for c in id_cells]
    has_id = any(not _blank(v) for v in id_vals)

    target_class = None
    if isinstance(class_val, str):
        low = class_val.lower()
        for c in ("classic", "plus", "premium", "low energy", "enerphit"):
            if c in low:
                target_class = "Low Energy" if c == "low energy" else c.title()
                break

    if _blank(class_val) and _blank(type_val):
        req = _req("certification_class", "Certification class actually being claimed",
                    f"{CRITERIA_VERSION} — class-dependent limits", STATUS_MISSING,
                    "Neither Nachweis_Klasse nor Nachweis_Zertifizierungstyp carries a value.")
        return req, None

    # PHPP ships every fresh workbook (this template family) with the same two
    # dropdowns pre-selected. A value that still matches the shipped default is not
    # evidence of a deliberate claim — it's the factory default left standing.
    is_shipped_default = (class_val == _TEMPLATE_DEFAULT_CLASS and type_val == _TEMPLATE_DEFAULT_TYPE)
    status = STATUS_DEFAULTED if is_shipped_default else STATUS_EVIDENCED
    default_note = (" This matches the shipped-template default for both dropdowns — "
                     "nothing here shows a deliberate class was chosen for this project."
                     if is_shipped_default else
                     " This differs from the shipped-template default, so this workbook's "
                     "own class selection is genuine project evidence.")
    detail = (f"Verification-sheet class selector = '{class_val}' ({class_coord}); "
              f"certification-type selector = '{type_val}' ({type_coord}). "
              "These are the workbook's two class/type dropdowns; a certifier will confirm "
              "which one is the actually-submitted claim (Classic / Plus / Premium, EnerPHit "
              "with its climate-zone band, or BODYE Low Energy Building)." + default_note)
    req = _req(
        "certification_class", "Certification class actually being claimed",
        f"{CRITERIA_VERSION} — class-dependent limits", status, detail,
        evidence=([_evidence(class_coord, class_val, "Nachweis_Klasse"),
                   _evidence(type_coord, type_val, "Nachweis_Zertifizierungstyp")]
                  if status == STATUS_EVIDENCED else []),
        certificate_id_recorded=has_id,
    )
    return req, target_class


def _check_certificate_id(graph: Any, knowledge: Any) -> dict:
    id_cells = _cells(knowledge, "Nachweis_Zertifikats_ID")
    vals = [_val(graph, c) for c in id_cells]
    if not id_cells:
        return _req("certificate_id", "BODYE certificate ID (post-award)",
                     f"{CRITERIA_VERSION} — certification record", STATUS_MISSING,
                     "Nachweis_Zertifikats_ID does not resolve in this workbook.")
    if all(_blank(v) for v in vals):
        return _req("certificate_id", "BODYE certificate ID (post-award)",
                     f"{CRITERIA_VERSION} — certification record", STATUS_MISSING,
                     "No certificate ID recorded — expected at design stage, before BODYE award; "
                     "this is not a defect, it is evidence this design has not yet been certified.")
    return _req("certificate_id", "BODYE certificate ID (post-award)",
                 f"{CRITERIA_VERSION} — certification record", STATUS_EVIDENCED,
                 f"Certificate ID field populated: {vals}.",
                 evidence=[_evidence(c, v, "Nachweis_Zertifikats_ID") for c, v in zip(id_cells, vals)])


# ═══════════════════════════════════════════════════════════════════════════
# Public entry point
# ═══════════════════════════════════════════════════════════════════════════


def review_submission(file_path: str, file_id: Optional[str] = None) -> dict:
    """Produce the certifier submission-review gap report for one uploaded workbook.

    Reads the workbook's own compiled graph (never the parked ISO 52016-1 engine)
    so every 'evidenced' row cites a real cell in *this* file. Returns a bounded,
    JSON-serialisable dict — never raises on a missing/incomplete workbook, since
    "everything is missing" is itself the correct answer for an untouched template.
    """
    try:
        session = phpp_brain.get_session(file_path, file_id)
    except Exception as exc:  # noqa: BLE001
        log.warning("cert_review: could not compile %s: %s", file_path, exc)
        return {
            "criteria_version": CRITERIA_VERSION, "criteria_version_note": CRITERIA_VERSION_NOTE,
            "error": f"Could not compile this workbook's formula graph: {exc}",
            "requirements": [], "summary": {}, "disclaimer": DISCLAIMER,
        }

    graph, knowledge = session.graph, session.knowledge
    store = _data.get_store()

    requirements: list[dict] = [_check_tfa(graph, knowledge)]
    requirements += _check_thermal_bridges(graph, knowledge)
    requirements += _check_windows(graph, knowledge, store)
    requirements.append(_check_ground(graph, knowledge))
    requirements.append(_check_shading(graph, knowledge))
    requirements += _check_n50(graph, knowledge)
    cert_class_req, target_class = _check_certification_class(graph, knowledge)
    requirements.append(cert_class_req)
    requirements.append(_check_certificate_id(graph, knowledge))
    requirements.append(_check_per(graph, knowledge, target_class))
    requirements.append(_check_overheating(graph, knowledge))

    summary = {s: 0 for s in _STATUSES}
    for r in requirements:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    summary["total"] = len(requirements)

    # `summary` ABOVE `requirements`, and the order is a UI decision that nobody
    # was treating as one. Both surfaces that consume this payload read dict
    # INSERTION order: `brain._summarise` builds the model's collapsed line from
    # the first scalars, and the client slices the first 2,000 characters. With
    # `requirements[]` first — one entry per criterion, each carrying its
    # evidence — the counts a reader needs to see (how many evidenced, how many
    # missing) sat past the cut.
    #
    # `summary` is a dict, so it does NOT reach the collapsed line; the claim
    # here is only that it now reaches the client's slice. Saying more than that
    # would be the kind of unmeasured claim this file exists to avoid.
    return {
        "summary": summary,
        "criteria_version": CRITERIA_VERSION,
        "criteria_version_note": CRITERIA_VERSION_NOTE,
        "certification_class_claimed": target_class,
        "requirements": requirements,
        "disclaimer": DISCLAIMER,
    }

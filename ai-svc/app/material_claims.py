"""Versioned material publication: select trusted snapshots, never model facts.

This is a contract validator and deterministic renderer, not a general semantic
truth classifier. Free analysis remains explicitly unverified. Its numeric-token
guard is containment only; it cannot prove the meaning of arbitrary prose.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

MAX_TEXT = 65_536
MAX_ITEMS = 24
MAX_CLAIMS = 96
MAX_CATALOG = 2048
MAX_QUOTE = 16_000
MAX_RECOVERED_CLAIMS = 12
_REF = re.compile(r"^[a-z][0-9a-f]{8,15}$")
_CITATION = re.compile(r"\[([a-z][0-9a-f]{8,15})\]")
_DECIMAL = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_INPUT = re.compile(r"^([+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+))\s*([^\s].{0,39})?$")
_INPUT_UNITS = frozenset({
    "m", "m2", "m²", "m3", "m³", "mm", "cm", "km", "W", "kW", "W/K",
    "W/(m2K)", "W/(m²K)", "W/m2K", "W/m²K", "kWh", "kWh/a", "kWh/(m2a)",
    "kWh/(m²a)", "kWh/m²a", "kWh/m2a", "%", "°C", "K", "1/h", "h-1", "h⁻¹",
    "kg", "kg/m³", "kg/m3", "Pa", "EUR", "€", "1",
})
_PUBLICATION_KEYS = {"version", "status", "rendered_text", "claims", "unresolved",
                     "limitations", "content_hash"}
_STATUSES = {"validated", "partial", "blocked", "unverified"}
_WORKBOOK_LANES = {"file_graph", "exact_recalc", "derived"}
_BINDING_KEYS = ("owner", "project_id", "file_id", "workbook_hash", "scenario_id",
                 "calculation_id", "calculation_version", "tool")
_TEXT = {
    "en": {
        "blocked": "I could not validate the material statements in this answer. Please request the missing source or calculation.",
        "partial": "Only the statements below are supported by the recorded material contract.",
        "analysis": "Unverified analysis (not a validated material result)",
        "questions": "Unverified follow-up questions",
        "scenario": "scenario", "quotation": "Attributed source quotation",
        "supplied": "User-supplied input — not measured", "derived": "Deterministic derivation",
        "workbook_cached": "Workbook cached value", "workbook_recalculated": "Recalculated workbook value",
        "structured_reference": "Structured source attribute", "input": "User input",
        "recorded_project_statement": "Recorded project statement",
        "bodye_constant_limit": "Passive House constant applied by this platform — not from this workbook, and not a citation of the standard",
        "workbook_limit": "limit read from this workbook's own criteria cell",
        "limit": "Validation binds these statements to recorded evidence and identity; it is not certification or a general semantic truth check.",
        "narrative": "Free analysis and questions are unverified. Numeric-token screening does not establish the truth of arbitrary prose.",
        "source": "An attributed quotation reports what its source says, not whether it is an applicable normative requirement.",
        "legacy": "The original untyped material draft was withheld; only its cited, admissible source statements are shown.",
        "recovery": "The untyped draft could not be validated; these exact recalculation values were recovered directly from the workbook contract. Treat this as a partial answer and ask to continue for the narrative.",
        "plan": "Unverified proposed plan — intended actions and estimates, not measured outcomes.",
        "plan_limit": "Numerical proposals in this plan are not validated material claims. Existing citation checks still apply; executing an approved plan requires independent result validation.",
    },
    "es": {
        "blocked": "No he podido validar las afirmaciones materiales de esta respuesta. Solicita la fuente o el cálculo que falta.",
        "partial": "Solo las afirmaciones siguientes están respaldadas por el contrato material registrado.",
        "analysis": "Análisis no verificado (no es un resultado material validado)",
        "questions": "Preguntas de seguimiento no verificadas",
        "scenario": "escenario", "quotation": "Cita atribuida a la fuente",
        "supplied": "Dato aportado por el usuario — no medido", "derived": "Derivación determinista",
        "workbook_cached": "Valor almacenado en el libro", "workbook_recalculated": "Valor recalculado del libro",
        "structured_reference": "Atributo de una fuente estructurada", "input": "Dato del usuario",
        "recorded_project_statement": "Declaración registrada del proyecto",
        "bodye_constant_limit": "Constante Passivhaus aplicada por la plataforma — no procede de este libro ni es una cita de la norma",
        "workbook_limit": "límite leído de la celda de criterios del propio libro",
        "limit": "La validación vincula estas afirmaciones a la evidencia e identidad registradas; no es una certificación ni una verificación semántica general.",
        "narrative": "El análisis libre y las preguntas no están verificados. El filtro de cifras no demuestra la veracidad de cualquier texto.",
        "source": "Una cita atribuida reproduce lo que dice su fuente, no demuestra que sea un requisito normativo aplicable.",
        "legacy": "Se ha retenido el borrador material sin contrato; solo se muestran las afirmaciones admisibles de las fuentes citadas.",
        "recovery": "El borrador sin contrato no se pudo validar; estos valores de recálculo exacto se han recuperado directamente del contrato del workbook. Trátalo como una respuesta parcial y pide continuar para obtener la explicación.",
        "plan": "Plan propuesto no verificado — acciones y estimaciones previstas, no resultados medidos.",
        "plan_limit": "Las propuestas numéricas de este plan no son afirmaciones materiales validadas. Se mantienen las comprobaciones de citas; ejecutar el plan aprobado requiere validar sus resultados de forma independiente.",
    },
}


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _snapshot(row: dict) -> str:
    # Descriptor caching and the live/replay carry badge are presentation, not
    # evidence identity. Everything that can change a material fact stays bound.
    return _hash({key: value for key, value in row.items() if key not in {"material_claim", "carried"}})


def _number(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    raw = str(value).strip()
    if len(raw) > 128 or not _DECIMAL.fullmatch(raw):
        return None
    try:
        decimal = Decimal(raw)
        if not decimal.is_finite() or abs(decimal.adjusted()) > 100:
            return None
        if not decimal:
            return "0"
        rendered = format(decimal, "f")
        return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _bounded_string(value: Any, maximum: int = 512) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= maximum


def _binding(ref: dict, context: dict, workbook: bool) -> dict | None:
    supplied = ref.get("material_binding")
    if supplied is None:
        return None if workbook else {}
    if not isinstance(supplied, dict):
        return None
    if (not _bounded_string(supplied.get("owner")) or supplied.get("owner") != context.get("owner")
            or supplied.get("project_id") != context.get("project_id")):
        return None
    result = {key: supplied[key] for key in _BINDING_KEYS if key in supplied}
    if workbook:
        file_id = supplied.get("file_id")
        workbooks = context.get("workbooks")
        if (not _bounded_string(file_id) or not isinstance(workbooks, dict)
                or not _bounded_string(supplied.get("workbook_hash"), 128)
                or workbooks.get(file_id) != supplied.get("workbook_hash")
                or not _bounded_string(supplied.get("scenario_id"))):
            return None
        if ref.get("lane") in {"exact_recalc", "derived"} and any(
            not _bounded_string(supplied.get(key)) for key in ("calculation_id", "calculation_version")
        ):
            return None
    return result


def _identify(claim: dict) -> dict:
    return {"claim_id": "mc_" + _hash(claim)[:32], **claim}


#: `criteria_standards`' exactness vocabulary plus the fallback's own word.
_LIMIT_EXACTNESS = frozenset({"exact", "selector_dependent", "zone_dependent", "unknown",
                              "not_evaluable", "not_from_workbook"})
_LIMIT_ASSUMPTION = {
    "bodye_constant": (
        "Passive House Classic constant applied by this platform because the workbook "
        "states no limit for this criterion (limit_source: bodye_constant, "
        "limit_exactness: not_from_workbook). It is not from this workbook, and it is "
        "not a citation of the standard: only the corpus can cite the standard."),
    "workbook": (
        "Limit read from this workbook's own criteria cell (limit_source: workbook, "
        "limit_exactness: {exactness}). It is the file's figure, not a citation of the "
        "standard: only the corpus can cite the standard."),
}


def _limit_provenance(ref: dict) -> dict | None | bool:
    """A compliance limit's provenance, as the ref states it.

    ``None`` when the ref states none — every row minted before the field existed,
    which must publish byte-for-byte as it did or ``validate_stored_publication``
    stops verifying history. ``{"source", "exactness"}`` when it states a coherent
    one. ``False`` when the kind cannot carry what it claims — a BODYE constant on a
    workbook cell would be published with the file's authority, a "workbook" limit
    on a record would name no cell — and such a ref is refused, never published.
    Keyed on the typed field only, never on a label: a label is prose.
    """
    source, exactness = ref.get("limit_source"), ref.get("limit_exactness")
    if source is None and exactness is None:
        return None
    if source == "bodye_constant":
        if (ref.get("kind") != "record" or ref.get("lane") != "reference_data"
                or exactness != "not_from_workbook" or ref.get("coordinate")):
            return False
    elif source == "workbook":
        if (ref.get("kind") != "cell" or ref.get("lane") not in {"file_graph", "exact_recalc"}
                or exactness not in _LIMIT_EXACTNESS - {"not_from_workbook"}
                or not _bounded_string(ref.get("coordinate"))):
            return False
    else:
        return False
    return {"source": source, "exactness": exactness}


def descriptor_for_ref(ref: dict, context: dict) -> dict | None:
    """Describe one trusted source snapshot; no model field can relabel it.

    ``build_catalog`` additionally resolves computed-input dependencies and
    rejects conflicting legacy IDs. Use that catalog for publication decisions.
    """
    if not isinstance(ref, dict) or not isinstance(context, dict) or ref.get("material_binding_error"):
        return None
    rid, lane, kind, label = (ref.get(key) for key in ("ref_id", "lane", "kind", "label"))
    if not isinstance(rid, str) or not _REF.fullmatch(rid) or not _bounded_string(label, 4096):
        return None
    limit = _limit_provenance(ref)
    if limit is False:
        return None
    binding = _binding(ref, context, lane in _WORKBOOK_LANES)
    if binding is None:
        return None
    try:
        evidence_hash = _snapshot(ref)
    except (TypeError, ValueError, OverflowError):
        return None
    # Existing recalculation producers use field=before as a phase marker, not
    # the physical quantity. Before/after at one coordinate remain comparable.
    field = ref.get("field")
    quantity_field = field if isinstance(field, str) and field not in {"before", "after", "delta"} else None
    subject_key = quantity_field or ref.get("coordinate") or ref.get("label")
    if not _bounded_string(subject_key, 4096):
        return None
    claim: dict = {
        "subject": {"key": subject_key, "label": label},
        "evidence": [{"ref_id": rid, "snapshot_hash": evidence_hash}],
        "context": binding, "assumptions": [],
    }
    if _bounded_string(ref.get("coordinate")):
        claim["subject"]["coordinate"] = ref["coordinate"]
    if kind == "record":
        claim["subject"].update(dataset=ref.get("dataset"), record_id=ref.get("record_id"))
    if kind in {"passage", "document"} and lane in {"corpus", "web", "supplied_doc"}:
        quote = ref.get("text")
        if not _bounded_string(quote, MAX_QUOTE):
            return None
        claim.update(authority="source_quotation", quote=quote)
        if lane == "supplied_doc":
            claim["assumptions"].append("Supplied document quotation; not a measured or normative result.")
        return _identify(claim)
    if kind == "record" and lane == "project_context":
        # Brain C — an explicitly recorded project statement (a decision, an
        # assumption, a target the team stated). It is a QUALITATIVE claim about
        # WHAT THE PROJECT RECORDED, never what the workbook computes, so it is
        # published as an attributed quote and can NEVER carry a workbook, derived
        # or structured-reference authority: the recorded text is quoted, and a
        # numeric value is quoted too — never rendered with workbook/measured
        # exactness. The stated text travels in ``value`` (query_semantic_graph
        # carries the fact's own object there). Owner/project scope is enforced
        # here as well: a C ref carries no ``material_binding`` (the workbook lanes'
        # owner check), so it becomes citable only for the owner and project that
        # recorded it, and the claim keeps that identity so a stored publication
        # round-trips.
        if (ref.get("source_owner") != context.get("owner")
                or ref.get("project_id") != context.get("project_id")
                or not _bounded_string(context.get("owner"))
                or not _bounded_string(context.get("project_id"))):
            return None
        recorded = ref.get("value")
        if not isinstance(recorded, (str, int, float)) or isinstance(recorded, bool):
            return None
        quote = recorded if isinstance(recorded, str) else str(recorded)
        if not _bounded_string(quote, MAX_QUOTE):
            return None
        claim["context"] = {"owner": ref["source_owner"], "project_id": ref["project_id"]}
        claim.update(authority="recorded_project_statement", quote=quote)
        claim["assumptions"].append(
            "Recorded project statement; not a measured or normative result.")
        return _identify(claim)
    if kind == "cell" and lane in {"file_graph", "exact_recalc"}:
        authority = "workbook_recalculated" if lane == "exact_recalc" else "workbook_cached"
    elif kind == "record" and lane == "reference_data":
        if not _bounded_string(ref.get("dataset")) or not _bounded_string(ref.get("record_id")):
            return None
        authority = "structured_reference"
        if isinstance(ref.get("value"), dict):
            if limit:
                return None  # a limit is one number, never a composite record
            # Preserve actual catalogue records (including names/categories)
            # without pretending a composite object is one measured quantity.
            # Separately produced scalar attributes carry units and may be used
            # numerically; the whole record is an attributed, inert snapshot.
            try:
                quote = _canonical(ref["value"])
            except (TypeError, ValueError, RecursionError):
                return None
            if not ref["value"] or len(quote) > 16_000:
                return None
            claim.update(authority=authority, quote=quote)
            claim["assumptions"].append(
                "Structured source record; not a project measurement or proof of certification applicability.")
            return _identify(claim)
    elif kind == "computed" and lane == "derived":
        inputs = ref.get("inputs")
        if (not _bounded_string(ref.get("method"), 4096) or not isinstance(inputs, list)
                or not inputs or len(inputs) > MAX_CLAIMS
                or any(not isinstance(item, str) or not _REF.fullmatch(item) for item in inputs)):
            return None
        authority = "derived"
        claim["derivation"] = {"method": ref["method"], "input_ref_ids": inputs}
    else:
        return None
    value = _number(ref.get("value"))
    unit = ref.get("unit")
    if value is None or (unit is not None and not _bounded_string(unit, 128)):
        return None
    claim.update(authority=authority, value=value)
    if unit is not None:
        claim["unit"] = unit
    if limit:
        # Only on refs that state it (`_limit_provenance`), so no older claim moves.
        # The client's authority allowlist is unchanged: a BODYE constant stays a
        # `structured_reference` and the distinction travels in `limit`, in the
        # assumption and in the rendered words (`_render_claim`).
        claim["limit"] = limit
        claim["assumptions"].append(
            _LIMIT_ASSUMPTION[limit["source"]].format(exactness=limit["exactness"]))
    return _identify(claim)


def build_catalog(refs: list[dict], context: dict) -> dict[str, dict]:
    """Admit current snapshots without turning ambiguous IDs into facts."""
    rows: dict[str, dict] = {}
    conflicts: set[str] = set()
    for ref in refs[:MAX_CATALOG]:
        if not isinstance(ref, dict) or not isinstance(ref.get("ref_id"), str):
            continue
        rid = ref["ref_id"]
        try:
            if rid in rows and _snapshot(rows[rid]) != _snapshot(ref):
                conflicts.add(rid)
            else:
                rows[rid] = ref
        except (TypeError, ValueError):
            conflicts.add(rid)
    descriptors = {rid: descriptor_for_ref(row, context) for rid, row in rows.items() if rid not in conflicts}
    admitted = {rid: claim for rid, claim in descriptors.items() if claim is not None}
    # Fixed point: no derived chain may survive a missing/untrusted ancestor.
    while True:
        remove = {rid for rid, claim in admitted.items()
                  if any(inp not in admitted or "value" not in admitted[inp]
                         for inp in claim.get("derivation", {}).get("input_ref_ids", []))}
        if not remove:
            break
        for rid in remove:
            admitted.pop(rid)
    # A closed cycle is not a deterministic derivation, even with all IDs present.
    resolved: set[str] = set()
    while True:
        ready = {rid for rid, claim in admitted.items() if rid not in resolved
                 and all(inp in resolved for inp in claim.get("derivation", {}).get("input_ref_ids", []))}
        if not ready:
            break
        resolved.update(ready)
    return {claim["claim_id"]: claim for rid, claim in admitted.items() if rid in resolved}


def _escape(text: str) -> str:
    text = html.escape(text, quote=True)
    return re.sub(r"([\\`*_{}\[\]#+!|>])", r"\\\1", text)


def _render_claim(claim: dict, words: dict) -> str:
    label = _escape(claim["subject"]["label"])
    refs = " ".join(f"[{item['ref_id']}]" for item in claim["evidence"])
    authority = claim["authority"]
    if "quote" in claim and authority in {"source_quotation", "structured_reference",
                                          "recorded_project_statement"}:
        qualifier = (words["quotation"] if authority == "source_quotation"
                     else words["structured_reference"] if authority == "structured_reference"
                     else words["recorded_project_statement"])
        return f"- {qualifier} — {label}: “{_escape(claim['quote'])}” {refs}".rstrip()
    qualifier = words["supplied"] if authority == "supplied_input" else words.get(authority, words["derived"])
    limit = claim.get("limit") or {}
    if limit.get("source") == "bodye_constant":
        # Never "Structured source attribute": that reads as a BODYE dataset's own
        # figure, and this is a constant the platform applies in the file's absence.
        qualifier = words["bodye_constant_limit"]
    elif limit.get("source") == "workbook":
        qualifier += "; " + words["workbook_limit"]
        if limit.get("exactness") != "exact":
            # A closed vocabulary `_limit_provenance` already checked, printed as the
            # payload spells it so the reader can match the two.
            qualifier += f" ({limit['exactness']})"
    value = claim["value"]
    unit = _escape(claim.get("unit", ""))
    scenario = claim["context"].get("scenario_id")
    identity = f"; {words['scenario']}: {_escape(scenario)}" if scenario else ""
    derivation = claim.get("derivation", {})
    if derivation.get("operation"):
        formulas = {"sum": "sum(inputs)", "difference": "first − second",
                    "ratio": "first / second", "percent_change": "(second − first) / first × 100"}
        identity += "; " + _escape(formulas[derivation["operation"]])
        scenarios = claim["context"].get("scenario_ids", [])
        if scenarios:
            identity += "; " + words["scenario"] + ": " + ", ".join(_escape(item) for item in scenarios)
    elif derivation.get("method"):
        identity += "; " + _escape(derivation["method"])
    return f"- {label}: {value}{(' ' + unit) if unit else ''} — {qualifier}{identity} {refs}".rstrip()


def _derive(operation: str, inputs: list[dict]) -> dict | None:
    if operation not in {"sum", "difference", "ratio", "percent_change"}:
        return None
    if not 2 <= len(inputs) <= MAX_ITEMS or (operation != "sum" and len(inputs) != 2):
        return None
    if any("value" not in item or item["authority"] == "supplied_input" for item in inputs):
        return None
    if len({item["claim_id"] for item in inputs}) != len(inputs):
        return None
    first = inputs[0]
    if any(item["subject"]["key"] != first["subject"]["key"] or item.get("unit") != first.get("unit") for item in inputs):
        return None
    same_keys = ("owner", "project_id", "file_id", "workbook_hash", "calculation_id", "calculation_version")
    if any(any(item["context"].get(key) != first["context"].get(key) for key in same_keys) for item in inputs):
        return None
    scenarios = list(dict.fromkeys(item["context"].get("scenario_id") for item in inputs))
    if operation == "sum" and len(scenarios) != 1:
        return None
    locations: dict[tuple, str] = {}
    for item in inputs:
        subject = item["subject"]
        location = subject.get("coordinate") or (
            f"{subject['dataset']}:{subject['record_id']}" if subject.get("record_id") else None)
        if location is None:
            return None  # no independently identifiable addend/comparison quantity
        key = (location, item["context"].get("scenario_id"))
        if key in locations and (locations[key] != item["value"] or operation == "sum"):
            return None
        locations[key] = item["value"]
    try:
        numbers = [Decimal(item["value"]) for item in inputs]
        with localcontext() as decimal_context:
            decimal_context.prec = 40
            if operation == "sum":
                value = sum(numbers, Decimal(0))
            elif operation == "difference":
                value = numbers[0] - numbers[1]
            elif operation == "ratio":
                if not numbers[1]:
                    return None
                value = numbers[0] / numbers[1]
            else:
                if not numbers[0]:
                    return None
                value = (numbers[1] - numbers[0]) / numbers[0] * 100
        rendered = _number(value)
    except (InvalidOperation, ZeroDivisionError, OverflowError):
        return None
    if rendered is None:
        return None
    context = {key: first["context"][key] for key in same_keys if key in first["context"]}
    if len(scenarios) == 1 and scenarios[0]:
        context["scenario_id"] = scenarios[0]
    elif any(scenarios):
        context["scenario_ids"] = [item for item in scenarios if item]
    refs = {item["ref_id"]: item for claim in inputs for item in claim["evidence"]}
    label = operation + "(" + "; ".join(item["subject"]["label"] for item in inputs) + ")"
    if len(label) > 4096:
        return None
    claim = {
        "authority": "derived", "subject": {
            "key": first["subject"]["key"],
            "label": label,
        }, "value": rendered,
        "evidence": list(refs.values()), "context": context,
        "derivation": {"operation": operation, "input_claim_ids": [item["claim_id"] for item in inputs]},
        "assumptions": ["Arithmetic checks compatible recorded quantities; it does not establish physical applicability."],
    }
    unit = "1" if operation == "ratio" else "%" if operation == "percent_change" else first.get("unit")
    if unit is not None:
        claim["unit"] = unit
    return _identify(claim)


def _input_claim(quote: str, user_text: str) -> dict | None:
    if not _bounded_string(quote, 128) or quote not in user_text:
        return None
    match = _INPUT.fullmatch(quote.strip())
    if not match:
        return None
    value, unit = _number(match[1].replace(",", ".")), match[2]
    if value is None or (unit is not None and unit not in _INPUT_UNITS):
        return None
    # Substring identity alone could turn 120 into 20 or -5 into +5. Match a
    # complete numeric/unit token and preserve a unit immediately following it.
    complete = False
    for occurrence in re.finditer(re.escape(quote), user_text):
        start, end = occurrence.span()
        before, after = user_text[:start], user_text[end:]
        qualifiers = ("-", "+", "−", "–", "—", "<", ">", "≤", "≥", "±", "~", "≈")
        if before and (re.search(r"[\w.+,−-]$", before) or before.rstrip().endswith(qualifiers)):
            continue
        if after and re.match(r"(?:[\w/%²³^−–—<>≤≥±~≈-]|[.,]\d)", after):
            continue
        if unit is None and any(re.match(re.escape(known) + r"(?![\w/()²³^-])", after.lstrip())
                                for known in _INPUT_UNITS):
            continue
        complete = True
        break
    if not complete:
        return None
    claim = {"authority": "supplied_input", "subject": {"key": "supplied_input", "label": "User input"},
             "value": value, "quote": quote, "evidence": [], "context": {"source": "current_user_message"},
             "assumptions": ["Exact user-supplied text; not a measured or independently verified result."]}
    if unit is not None:
        claim["unit"] = unit
    return _identify(claim)


def _publication(status: str, text: str, claims: list, unresolved: list, limitations: list) -> dict:
    if len(text) > MAX_TEXT:
        status, text, claims = "blocked", "The material publication exceeds its safe size limit.", []
        unresolved = [{"code": "PUBLICATION_TOO_LARGE"}]
    value = {"version": 1, "status": status, "rendered_text": text, "claims": claims,
             "unresolved": unresolved, "limitations": limitations}
    return {**value, "content_hash": _hash(value)}


def _append_claim(claim: dict, catalog: dict, destination: dict) -> None:
    """Publish existing tool-derived inputs too, rather than just their IDs."""
    by_ref = {ev["ref_id"]: item for item in catalog.values() for ev in item["evidence"]}
    pending = [(claim, False)]
    while pending:
        current, expanded = pending.pop()
        if current["claim_id"] in destination:
            continue
        if expanded:
            destination[current["claim_id"]] = current
        else:
            pending.append((current, True))
            for rid in reversed(current.get("derivation", {}).get("input_ref_ids", [])):
                pending.append((by_ref[rid], False))


def _recover_exact_recalculation_claims(catalog: dict[str, dict], refs: list[dict]) -> list[dict]:
    """Select a small, deterministic set of exact workbook values for recovery.

    A long-running evaluation can finish after the model has emitted an untyped
    draft.  The old publication boundary then discarded the entire answer even
    though the ledger contained exact LibreOffice outputs.  Recovery is deliberately
    narrow: only ``workbook_recalculated`` claims are eligible, limits and input
    echoes are excluded, and the source ledger order is preserved.  This cannot
    manufacture a narrative or promote cached/derived/reference values.
    """
    position = {
        ref.get("ref_id"): index for index, ref in enumerate(refs)
        if isinstance(ref, dict) and isinstance(ref.get("ref_id"), str)
    }
    candidates: list[tuple[int, int, dict]] = []
    for claim in catalog.values():
        if claim.get("authority") != "workbook_recalculated":
            continue
        label = str((claim.get("subject") or {}).get("label") or "")
        lowered = label.lower()
        if "limit" in lowered or "input " in lowered:
            continue
        refs_for_claim = claim.get("evidence") or []
        first = min((position.get(item.get("ref_id"), len(position)) for item in refs_for_claim),
                    default=len(position))
        # Prefer the principal post-change outputs, then before-change values,
        # and finally any other exact scalar that survived the descriptor gate.
        priority = (0 if "after the change" in lowered else
                    1 if "before the change" in lowered else 2)
        candidates.append((priority, first, claim))
    candidates.sort(key=lambda item: (item[0], item[1], item[2]["claim_id"]))
    return [claim for _, _, claim in candidates[:MAX_RECOVERED_CLAIMS]]


def _json_pairs(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def finalize_answer(candidate: str, refs: list[dict], context: dict, user_text: str,
                    locale: str, control_kind: str | None = None) -> dict:
    """Finalize every answer without another provider call or model-authority leak."""
    words = _TEXT["es" if locale == "es" else "en"]
    limitations = [words["limit"]]
    unresolved: list[dict] = []
    claims: dict[str, dict] = {}
    commentary: list[str] = []
    if not isinstance(candidate, str) or len(candidate) > MAX_TEXT:
        return _publication("blocked", words["blocked"], [], [{"code": "INVALID_ENVELOPE"}], limitations)
    if control_kind == "knowledge_confirmation":
        return _publication("unverified", candidate, [], [], limitations)
    if control_kind == "legacy_plain":
        return _publication("unverified", candidate, [], [], limitations)
    if control_kind == "legacy":
        if re.search(r"\d", candidate) or _CITATION.search(candidate) or "[?]" in candidate:
            return _publication("unverified", candidate, [], [], limitations)
        return _publication("unverified", f"{words['analysis']}\n\n{_escape(candidate)}", [], [],
                            limitations + [words["narrative"]])
    if control_kind == "plan":
        return _publication("unverified", candidate, [], [],
                            limitations + [words["plan_limit"]])
    if control_kind == "integrity_blocked":
        return _publication("blocked", candidate or words["blocked"], [], [{"code": "INTEGRITY_CHECK_FAILED"}], limitations)
    catalog = build_catalog(refs, context)
    raw = candidate.strip()
    if raw.startswith("```json") and raw.endswith("```"):
        raw = raw[7:-3].strip()
    proposal = None
    if raw.startswith(("{", "[", "```")):
        try:
            proposal = json.loads(raw, object_pairs_hook=_json_pairs,
                                  parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite")))
            if (not isinstance(proposal, dict) or set(proposal) - {"platform_result", "items", "analysis", "questions"}
                    or type(proposal.get("platform_result")) is not int or proposal["platform_result"] != 1
                    or not isinstance(proposal.get("items"), list) or len(proposal["items"]) > MAX_ITEMS
                    or ("analysis" in proposal and not isinstance(proposal["analysis"], str))
                    or ("questions" in proposal and (not isinstance(proposal["questions"], list)
                        or len(proposal["questions"]) > MAX_ITEMS or any(not isinstance(q, str) for q in proposal["questions"])))):
                raise ValueError("invalid contract")
        except (ValueError, TypeError, RecursionError):
            return _publication("blocked", words["blocked"], [], [{"code": "INVALID_ENVELOPE"}], limitations)
    if proposal is None:
        cited = set(_CITATION.findall(raw))
        if re.search(r"\d", raw) or cited or "[?]" in raw:
            unresolved.append({"code": "UNTYPED_CANDIDATE_WITHHELD"})
            for claim in catalog.values():
                if any(item["ref_id"] in cited for item in claim["evidence"]):
                    _append_claim(claim, catalog, claims)
            limitations.append(words["legacy"])
        elif raw:
            limitations.append(words["narrative"])
            return _publication("unverified", f"{words['analysis']}\n\n{_escape(raw)}", [], [], limitations)
    else:
        for index, item in enumerate(proposal["items"]):
            if not isinstance(item, dict):
                unresolved.append({"code": "INVALID_ITEM", "index": index})
                continue
            kind = item.get("kind")
            expected = {"kind", "claim_id"} if kind == "fact" else {"kind", "operation", "input_claim_ids"} if kind == "derive" else {"kind", "quote"} if kind == "input" else set()
            if not expected or set(item) != expected:
                unresolved.append({"code": "INVALID_ITEM", "index": index})
                continue
            if kind == "fact":
                claim = catalog.get(item["claim_id"]) if isinstance(item["claim_id"], str) else None
                if claim is None:
                    unresolved.append({"code": "UNKNOWN_CLAIM", "index": index})
                    continue
            elif kind == "input":
                claim = _input_claim(item["quote"], user_text) if isinstance(item["quote"], str) else None
                if claim is None:
                    unresolved.append({"code": "INVALID_INPUT", "index": index})
                    continue
            else:
                ids = item["input_claim_ids"]
                inputs = [catalog.get(cid) for cid in ids] if isinstance(ids, list) and len(ids) <= MAX_ITEMS and all(isinstance(cid, str) for cid in ids) else []
                claim = _derive(item["operation"], inputs) if isinstance(item["operation"], str) and inputs and all(inputs) else None
                if claim is None:
                    unresolved.append({"code": "INVALID_DERIVATION", "index": index})
                    continue
                for source in inputs:
                    _append_claim(source, catalog, claims)
            _append_claim(claim, catalog, claims)
        for key in ("analysis", "questions"):
            texts = [proposal[key]] if key == "analysis" and key in proposal else proposal.get("questions", []) if key == "questions" else []
            safe = []
            for value in texts:
                if not value.strip():
                    continue
                if re.search(r"\d", value) or _CITATION.search(value) or "[?]" in value:
                    unresolved.append({"code": "UNVERIFIED_NUMERIC_TEXT"})
                else:
                    safe.append(_escape(value))
            if safe:
                commentary.append(words[key] + "\n\n" + "\n".join(safe))
        if commentary or proposal.get("analysis") or proposal.get("questions"):
            limitations.append(words["narrative"])
    values = list(claims.values())
    if len(values) > MAX_CLAIMS:
        return _publication("blocked", words["blocked"], [], [{"code": "TOO_MANY_CLAIMS"}], limitations)
    if any(claim["authority"] == "source_quotation" for claim in values):
        limitations.append(words["source"])
    if values:
        status = "partial" if unresolved or commentary else "validated"
        chunks = ([words["partial"]] if status == "partial" else []) + [_render_claim(claim, words) for claim in values] + commentary
        return _publication(status, "\n\n".join(chunks), values, unresolved, limitations)
    if commentary:
        return _publication("unverified", "\n\n".join(commentary), [], unresolved, limitations)
    # A timed-out or provider-truncated answer may be plain text even though a
    # completed evaluate_change already put exact recalculation refs in the
    # ledger.  Do not turn that ledger into an unsolicited dump for ordinary
    # cached reads (the legacy safety contract remains blocked there); recover
    # only a small, ordered set of exact workbook values and label the result as
    # partial so the reader knows the narrative still needs a follow-up.
    if "UNTYPED_CANDIDATE_WITHHELD" in {item.get("code") for item in unresolved}:
        recovered = _recover_exact_recalculation_claims(catalog, refs)
        if recovered:
            limitations.append(words["recovery"])
            text = "\n\n".join(
                [words["partial"]] + [_render_claim(claim, words) for claim in recovered]
            )
            return _publication("partial", text, recovered, unresolved, limitations)
    return _publication("blocked", words["blocked"], [], unresolved or [{"code": "EMPTY_RESULT"}], limitations)


def validate_stored_publication(value: Any, rendered_text: str, ledger: list[dict]) -> dict | None:
    """Read old rows safely; never upgrade a corrupt/stale publication on replay.

    The hash detects record corruption, not a hostile database writer (it is not
    a signature). Historical bindings are checked against their recorded ledger,
    not today's workbook, so a previous calculation stays visibly historical.
    """
    try:
        if (not isinstance(value, dict) or set(value) != _PUBLICATION_KEYS
                or type(value["version"]) is not int or value["version"] != 1
                or value["status"] not in _STATUSES or value["rendered_text"] != rendered_text
                or not isinstance(rendered_text, str) or len(rendered_text) > MAX_TEXT
                or not isinstance(value["claims"], list) or len(value["claims"]) > MAX_CLAIMS
                or not isinstance(value["unresolved"], list) or len(value["unresolved"]) > MAX_ITEMS * 3
                or not isinstance(value["limitations"], list) or any(not isinstance(item, str) for item in value["limitations"])
                or value["content_hash"] != _hash({key: item for key, item in value.items() if key != "content_hash"})):
            return None
        for issue in value["unresolved"]:
            if (not isinstance(issue, dict) or set(issue) - {"code", "index"}
                    or not _bounded_string(issue.get("code"), 128)
                    or ("index" in issue and (type(issue["index"]) is not int or issue["index"] < 0))):
                return None
        rows = {row["ref_id"]: row for row in ledger if isinstance(row, dict) and isinstance(row.get("ref_id"), str)}
        verified: dict[str, dict] = {}
        for claim in value["claims"]:
            if not isinstance(claim, dict) or not isinstance(claim.get("claim_id"), str) or claim["claim_id"] in verified:
                return None
            authority = claim.get("authority")
            derivation = claim.get("derivation", {})
            if authority == "supplied_input":
                expected = _input_claim(claim.get("quote", ""), claim.get("quote", ""))
            elif isinstance(derivation, dict) and "operation" in derivation:
                ids = derivation.get("input_claim_ids", [])
                inputs = [verified.get(cid) for cid in ids]
                expected = _derive(derivation["operation"], inputs) if inputs and all(inputs) else None
            else:
                ev = claim.get("evidence")
                if not isinstance(ev, list) or len(ev) != 1 or not isinstance(ev[0], dict):
                    return None
                row = rows.get(ev[0].get("ref_id"))
                binding = claim.get("context", {})
                context = {"owner": binding.get("owner"), "project_id": binding.get("project_id"),
                           "workbooks": {binding.get("file_id"): binding.get("workbook_hash")}}
                expected = build_catalog(ledger, context).get(claim["claim_id"]) if row else None
            if expected != claim:
                return None
            verified[claim["claim_id"]] = claim
        if value["status"] == "validated" and (not verified or value["unresolved"]):
            return None
        if value["status"] in {"blocked", "unverified"} and verified:
            return None
        return value
    except (KeyError, TypeError, ValueError, InvalidOperation, RecursionError, AttributeError):
        return None

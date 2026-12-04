"""Tool schemas and the shared payload shapes the model sees.

Separated from ``app/toolkit.py`` so that the *contract* and the *implementation*
have different owners.  A tool's JSON schema is read by the model on every round
and is the thing downstream work agrees on before any of it is written; the
executor is code one person edits at a time.  Keeping them in one file meant every
unit that wanted to declare a tool had to queue behind whoever held ``toolkit.py``.

``CELL_FIELDS`` below is the single row shape shared by every tool that talks
about a cell.  It exists as data rather than prose because four tools emit it and
they must not drift.
"""
from __future__ import annotations

from .settings import settings

# ── the shared Cell shape ─────────────────────────────────────────────────────
#
# One row, every tool and module that talks about a cell: ``find_levers`` and
# ``trace_impact`` emit it through ``app/toolkit.py``, ``change_plan`` emits it per
# plan step, and ``resolve_input._cell_row`` / ``variants`` build it and assert it
# field-for-field.  (An earlier version of this comment named ``locate_concept``,
# which lives in ``app/concept_index.py`` and is not a registered tool.)
# Two fields carry the hard-won rulings and are in the contract from day one,
# because retrofitting them means auditing every caller:
#
#   `protection`      "enforced" only when the sheet actually asserts
#                     <sheetProtection sheet="1">.  An .xlsx re-save of an .xlsm
#                     silently drops that attribute, so the same workbook can
#                     arrive with its permissions erased — the reader has to be
#                     told which of the two they are looking at.
#   `resolved_under`  the values the write target was resolved *under*.  A PHPP
#                     address is a chain through INDEX/MATCH selectors, so a
#                     target is only valid while `Variants!E8`/`E9` hold what they
#                     held when it was resolved.  Recording them is what lets a
#                     later write refuse instead of writing to the wrong column.
#
CELL_FIELDS: tuple[str, ...] = (
    "coordinate", "sheet", "label", "designation", "value", "formula",
    "protection",      # enforced | declared_only
    "editable",        # input | override | locked
    "write_target", "resolved_under", "shown_at", "input_behind",
    "validation",      # {type, source: inline|named_range, options}
    "precision",       # exact | table | joined
    "reached_via",
)

PROTECTION_STATES = ("enforced", "declared_only")
EDITABLE_STATES = ("input", "override", "locked")
PRECISION_STATES = ("exact", "table", "joined")


def _schema(name: str, description: str, properties: dict,
            required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
            },
        },
    }


# The description is the only part of this argument the model ever reads, and the
# old one — "Workbook path. Omit to use the loaded file." — read as an invitation
# to supply any path at all. It was, until Wave 0: `toolkit._file_path` let the
# model's string outrank the owner-scoped path `main._grounding` had resolved.
# `app/fs_policy` now refuses anything outside the caller's own grounded set, so
# this text is here to stop the model spending a round discovering that. The
# parameter itself stays — removing it would change the tool contract, which is a
# later wave's business, and several call paths still pass a legitimate path.
_FILE_ARG = {"file_path": {"type": "string",
                           "description": "Leave this out. Every tool already opens "
                                          "the workbook this conversation is grounded "
                                          "in. Only a path this conversation was given "
                                          "is accepted — a guessed or remembered path "
                                          "is refused, not read."}}

SEMANTIC_GRAPH_PARAMETERS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "query_type": {"type": "string", "enum": [
            "concept_profile", "related_concepts", "binding_status", "project_context"]},
        "concept_id": {"type": "string", "description": "Curated id such as phpp.heating_demand."},
        "limit": {"type": "integer", "minimum": 1, "maximum": 25},
    },
    "required": ["query_type"],
}

EXECUTE_COGNITIVE_PLAN_PARAMETERS = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "intent": {"type": "string", "enum": [
            "explanation", "compliance", "cross_source", "project_context",
            "optimization"]},
        "concept_id": {"type": "string", "description": "Curated PHPP concept id; defaults to heating demand."},
        "changes": {"type": "object", "additionalProperties": True,
                    "description": "Required for optimization; a lever-to-value map passed to exact recalculation."},
        "confirm_relabel": {"type": "boolean"},
        "relates_to": {"type": "string", "description": "Optional reviewed concept relation for corpus-query expansion."},
    },
    "required": ["intent"],
}

TOOLS: list[dict] = [
    _schema("read_file",
            "Brief yourself on the loaded PHPP workbook: its KPI values, sheet "
            "structure, size and structural integrity. Call this first for any "
            "question about the file.",
            {**_FILE_ARG}),
    _schema("explain_number",
            "Trace why ONE cell or KPI has the value it has, by walking the "
            "workbook's own formula graph backwards to the input cells. Use it for "
            "'where does this single number come from'. For 'what are the main "
            "contributors', 'why is X so high' or 'break X down' call kpi_breakdown "
            "instead: this tool walks one cell at a time, and reading a contributor "
            "table with it costs ten calls.",
            {**_FILE_ARG,
             "coordinate": {"type": "string", "description": "e.g. 'Verification!I36'"},
             "kpi": {"type": "string", "description": "KPI key, if the coordinate is unknown"},
             "depth": {"type": "integer", "description": "Levels upstream (1-12, default 6)"}}),
    _schema("kpi_breakdown",
            "Return the WHOLE contributor table behind a KPI in ONE call: every "
            "element that sums to it, with label, value, unit, share of the total, "
            "and the driving inputs behind each row (its area, its U-value, the "
            "factors). Call this — NOT explain_number — for 'what are the main "
            "contributors', 'why is X so high', 'what drives X', 'break X down'. "
            "explain_number walks one cell backwards; this returns the whole table "
            "and replaces ten of them.",
            {**_FILE_ARG,
             "kpi": {"type": "string",
                     "description": "KPI key, e.g. 'specific_heating_demand'"},
             "coordinate": {"type": "string",
                            "description": "e.g. 'Verification!I36', if the KPI key "
                                           "is unknown"},
             "max_groups": {"type": "integer",
                            "description": "Tables to return (1-4, default 4)"},
             "max_rows": {"type": "integer",
                          "description": "Rows per table (1-12, default 12)"}}),
    _schema("find_levers",
            "List the input cells in THIS file that can actually move a given "
            "KPI, derived from the dependency graph. Cells outside the result "
            "provably cannot affect the KPI.",
            {**_FILE_ARG,
             "kpi": {"type": "string"},
             "coordinate": {"type": "string"},
             "limit": {"type": "integer"}}),
    _schema("trace_impact",
            "Trace FORWARD through the workbook's formula graph: what does changing "
            "this input reach? Returns the KPIs it feeds, how many cells change and "
            "on which sheets. Call this FIRST for any 'what happens if I change X', "
            "'what does X affect', 'what depends on X' or 'is X worth changing' "
            "question — it is a proof from the graph, it takes milliseconds and it "
            "needs no recalculation. It says WHICH things move, never by how much: "
            "for the new number call evaluate_change afterwards.",
            {**_FILE_ARG,
             "coordinate": {"type": "string", "description": "e.g. 'Ventilation!M23'"},
             "named_range": {"type": "string",
                             "description": "A PHPP defined name, if the coordinate is unknown"},
             "lever": {"type": "string",
                       "description": "An evaluate_change lever, e.g. 'n50', 'wall_u', "
                                      "'ventilation_hr_efficiency'"},
             "limit": {"type": "integer", "description": "Sheet rows to return (1-25, default 12)"}}),
    _schema("audit_file",
            "Check the workbook for circular references, crashed cells, "
            "unresolved names and rule violations.",
            {**_FILE_ARG}),
    _schema("change_plan",
            "Answer 'what do I actually change, and where?'. A PHPP U-value is NOT "
            "an input — it is computed from a layer build and a certified-component "
            "lookup — so this maps the intent onto the real writable cells in THIS "
            "workbook, gives the physical action for each, and refuses any formula "
            "cell with the reason. Call it before evaluate_change for any 'my "
            "building is built, what can I modify' question; a step's `lever` is "
            "what evaluate_change then takes.",
            {**_FILE_ARG,
             "intent": {"type": "string",
                        "description": "e.g. 'reduce the roof U-value', "
                                       "'improve airtightness'"},
             "limit": {"type": "integer",
                       "description": "Assemblies/cells considered (1-5, default 3)"}},
            ["intent"]),
    _schema("list_component_options",
            "Enumerate the component choices a cell in THIS workbook legally "
            "accepts, and name the list they come from. A window U-value is not a "
            "PHPP input — you pick a certified component and the U follows — so a "
            "glazing, a frame or any list-validated pick is chosen this way. Call "
            "this BEFORE evaluate_change for a categorical change and pass one of "
            "the returned strings back verbatim: a near-miss name is legal Excel "
            "and silently removes the component from the model, so it is refused. "
            "This costs milliseconds; guessing the name costs a 45-second "
            "recalculation that writes nothing.",
            {**_FILE_ARG,
             # Naming only two of them read as a closed list, and test 7
             # (2026-08-21) shows the cost: iteration 4 wanted the ventilation
             # catalogue, hesitated because `ventilation_unit_component` was not
             # named here, and fell back to passing a coordinate. It works — 199
             # certified units — and so does any lever whose current value is a
             # catalogue pick.
             "lever": {"type": "string",
                       "description": "The catalogue to enumerate: "
                                      "'glazing_component', "
                                      "'window_frame_component', "
                                      "'ventilation_unit_component' or "
                                      "'certification_standard' (the PH/EnerPHit/"
                                      "LEB/Other pick at Verification!T11) — any "
                                      "lever whose current value is a catalogue "
                                      "pick; or pass coordinate."},
             "coordinate": {"type": "string",
                            "description": "Alternative to `lever`: any "
                                           "list-validated cell, e.g. 'Windows!F23'."},
             "limit": {"type": "integer",
                       "description": "Options to return (1-60, default 30)"}}),
    _schema("evaluate_change",
            "Apply changes to a copy of the workbook, recalculate it with "
            "LibreOffice, and read back the exact KPIs. The only source of "
            "what-if numbers — never estimate one yourself, and this is the tool "
            "to reach for: propose_change runs this same measurement underneath "
            "and only adds a read-before-write anchor on one cell you have "
            "already read. This is the most expensive tool on the surface (~45s): "
            "decide with change_plan / trace_impact that the lever is right "
            "BEFORE spending it. The result "
            "also carries `verdicts` — this file's own standard, Passive House, "
            "EnerPHit (energy-demand) and EnerPHit (component method), read from "
            "the RECALCULATED copy's own criteria tables, never invented — and "
            "`element_u`, the roof/wall/floor/window U-values the change produced "
            "(quote `cell`/`before`/`after` only when not None; otherwise read the "
            "per-assembly list and its note).",
            {**_FILE_ARG,
             "changes": {"type": "object",
                         "description": "{lever: value}. Value semantics BY KIND, and they are not guessable: scalar levers take a number ({\"n50\": 0.4}). Insulation has THREE explicit levers per element (wall/roof/floor): <role>_insulation_lambda takes the layer's conductivity λ in W/(mK) — a different material at the same thickness ({\"wall_insulation_lambda\": 0.022}); <role>_insulation_thickness_mm takes mm — more of the same material ({\"roof_insulation_thickness_mm\": 250}); <role>_u takes a TARGET U-value in W/(m²K) and the platform solves and writes the thickness to reach it, λ unchanged ({\"wall_u\": 0.15}). Never pass a λ to <role>_u: 0.022 there is a U target and models ~1.5 m of insulation. Every applied lever reports the cell, old and new value in write_details. component and climate levers take a NAME verbatim from list_component_options, never from memory."},
             "confirm_relabel": {"type": "boolean",
                                 "description": "Required (true) for a `changes` "
                                                "containing 'new_build_or_retrofit' — "
                                                "only when the user explicitly asked "
                                                "to treat the building as a retrofit "
                                                "(or back to a new building). Without "
                                                "it, that change is refused: it "
                                                "re-labels the building's "
                                                "certification pathway, not the "
                                                "design."}},
            ["changes"]),
    _schema("check_compliance",
            "Compare the file's KPI values against a Passive House standard's "
            "criteria and report per-criterion pass/fail with margins, the "
            "binding constraint and the file's own selected standard/climate "
            "zone. Pass `standard` to check against one DIFFERENT from what this "
            "file itself targets (e.g. \"check it against EnerPHit component "
            "method instead\") — every standard's numbers are read from this "
            "workbook's own criteria tables (Verification!AL:BT), never a BODYE "
            "constant this platform invents.",
            {**_FILE_ARG,
             "standard": {"type": "string",
                          "enum": ["file", "passive_house", "enerphit",
                                  "enerphit_component", "bodye_low_energy_building"],
                          "description": "'file' (default): the standard THIS "
                                         "workbook's own selector (Verification!T11) "
                                         "currently targets, read from the active "
                                         "column beside each KPI. 'passive_house' / "
                                         "'bodye_low_energy_building': that standard's "
                                         "own criteria matrix, read regardless of "
                                         "T11. 'enerphit': the EnerPHit ENERGY-"
                                         "DEMAND method (heating demand included, "
                                         "read from the zone-indexed table). "
                                         "'enerphit_component': the EnerPHit "
                                         "COMPONENT method — no heating-demand/-load "
                                         "criterion, plus the building-component "
                                         "U-value/SRI/efficiency table."}}),
    _schema("review_certification_submission",
            "Report whether this workbook carries the evidence a BODYE certifier "
            "will ask for, requirement by requirement: is the treated floor area "
            "derived rather than typed, are thermal bridges evidenced, do the "
            "named components resolve to real BODYE certificates, is a certification "
            "class claimed. Use this for 'is this ready to submit', 'what would a "
            "certifier reject', 'what is missing from this submission'. It is NOT "
            "check_compliance: that asks whether the numbers meet the limits, this "
            "asks whether the submission is defensible. A workbook can pass every "
            "KPI and still be unsubmittable. Never presents its output as a "
            "certification or a pre-check verdict.",
            {**_FILE_ARG}),
    _schema("locate_concept",
            "Turn a WORD into coordinates in this workbook. Give it a concept the "
            "user used — 'airtightness', 'shading', 'ventilation unit', 'thermal "
            "bridge' — and it returns the cells and named ranges that mean it, "
            "ranked so cells that can actually move a KPI come first. Use it "
            "BEFORE guessing a lever name or a coordinate: the lever vocabulary is "
            "a short closed list, and a concept that is not in it still exists in "
            "the file. This is how you go from what someone said to something you "
            "can read, trace or change. For an exact structural filter — a sheet, "
            "a taxonomy, a label substring — call find_cells; search_nodes mints "
            "no citable ref, so a value you intend to quote comes from one of "
            "these two.",
            {**_FILE_ARG,
             "query": {"type": "string",
                       "description": "The concept in the user's own words."},
             "limit": {"type": "integer",
                       "description": "Rows to return (default 10, max 25)."}},
            ["query"]),
    _schema("sweep_changes",
            "Measure SEVERAL what-ifs in one call and rank them by what they "
            "actually do. Pass a list of change-sets; each is applied to its own "
            "copy, all are recalculated against ONE verification gate, and every "
            "row comes back with exact deltas. Use this the moment you have more "
            "than one candidate — find_levers tells you what CAN move a KPI, this "
            "tells you which of them DOES and by how much. Call it EARLY — it is the dearest tool in the turn, and once the budget is spent on exploring there is no room left to measure. Three variants per call — writes run in parallel processes; a second call is cheaper still because the gate stays warm. "
            # Test 7 (2026-08-21), iteration 3: a 60 s sweep of three SINGLE
            # levers, each measured against the baseline, when the question was
            # what each adds on top of the package already measured — so the
            # answer it wanted was not in the numbers it paid for.
            "Each change-set is applied to a fresh copy of the uploaded file, never to a previous variant: to measure an increment ON TOP of a package, repeat the package's levers in every change-set.",
            {**_FILE_ARG,
             "variants": {"type": "array",
                          "description": "Up to 3 change-sets, each {lever: value} "
                                         "exactly as evaluate_change takes — the "
                                         "same value semantics apply: "
                                         "<role>_insulation_lambda takes λ, "
                                         "<role>_insulation_thickness_mm takes mm, "
                                         "<role>_u takes a TARGET U-value; components "
                                         "take catalogue names verbatim. Rows carry "
                                         "`after` (the recalculated KPI values), "
                                         "`write_details`, `verdicts` (this file's "
                                         "own standard, Passive House, EnerPHit "
                                         "energy-demand and EnerPHit component "
                                         "method, from THIS variant's own recalc) "
                                         "and `element_u` (the U-values the change "
                                         "produced).",
                          "items": {"type": "object"}},
             "confirm_relabel": {"type": "boolean",
                                 "description": "Required (true) if ANY variant "
                                                "contains 'new_build_or_retrofit' — "
                                                "only when the user explicitly asked "
                                                "to treat the building as a retrofit "
                                                "(or back to a new building). Without "
                                                "it, the WHOLE sweep is refused: it "
                                                "re-labels the building's "
                                                "certification pathway, not the "
                                                "design."}},
            ["variants"]),
    _schema("find_cells",
            "Filter this workbook's cells by WHAT THEY ARE: sheet, taxonomy "
            "(LEAF_INPUT | INTERMEDIATE | TARGET_KPI), label text, named-range "
            "text, whether they hold a value. Exact and structural, where "
            "locate_concept is fuzzy and semantic — use that one to turn a word "
            "into coordinates, this one to enumerate what exists. Results are "
            "ranked so cells that can move a KPI come first. Give at least one "
            "filter. search_nodes scans the same graph for a substring and mints "
            "NO citable ref, so a cell you will quote has to come from here or "
            "from locate_concept.",
            {**_FILE_ARG,
             "sheet": {"type": "string", "description": "Exact sheet name, e.g. 'Ventilation'."},
             "taxonomy": {"type": "string", "enum": ["LEAF_INPUT", "INTERMEDIATE", "TARGET_KPI"]},
             "label_contains": {"type": "string"},
             "named_range_contains": {"type": "string"},
             "has_value": {"type": "boolean"},
             "limit": {"type": "integer", "description": "Rows (default 20, max 50)."}}),
    # Both sides carried no description at all, which is how `file_b` came to be a
    # free-form path the model could name any file with. The parameters and the
    # `required` list are untouched — only what the model is told about them.
    _schema("compare_files",
            "Diff two PHPP workbooks cell by cell, including formula changes. Both "
            "sides must be workbooks THIS conversation is grounded in; any other "
            "path is refused.",
            {"file_a": {"type": "string",
                        "description": "Omit for the loaded workbook."},
             "file_b": {"type": "string",
                        "description": "The other workbook of this conversation. Not "
                                       "a path you guessed — those are refused."}},
            ["file_b"]),
    _schema("search_knowledge",
            "Search the Passive House reference corpus: BODYE criteria and their "
            "definitions, PHPP methodology, building-physics guidance. Use this "
            "WHENEVER the answer depends on what the standard says rather than on "
            "what this file says — a Passive House limit or criterion and where it "
            "comes from, why PHPP computes a quantity the way it does, what a term "
            "or method means, what counts as accepted practice. This is the ONLY "
            "tool that can source the standard: file tools apply limits but cannot "
            "cite them, search_agent_knowledge holds untrusted saved web pages "
            "with no authority over it, and answering from memory instead is an "
            "unsourced claim. It reads the corpus and never this workbook; for a "
            "definition PLUS this file's own value in one call, use "
            "anchor_quantity.",
            {"query": {"type": "string"},
             "k": {"type": "integer"},
             "source": {"type": "string"}},
            ["query"]),
    _schema("anchor_quantity",
            "Anchor a workbook quantity (a KPI like 'n50', 'TFA' or 'Uw', or a "
            "PHPP defined name) in BOTH brains at once: resolves it to the named "
            "range(s) / KPI cell and their values in THIS file, retrieves how the "
            "Passive House standard DEFINES it from the reference corpus, and joins "
            "the two lanes — `passage_anchors` says which of the file's own names "
            "appear verbatim in each passage, and `consistency` is one pre-computed "
            "sentence (file value vs the standard's criterion). Read the corpus "
            "half's `verdict` (grounded | weak | none): anything but `grounded` "
            "means nearest neighbours rather than an answer, and no limit may be "
            "stated from them. Call this when a "
            "question asks what a quantity IS and whether THIS file's value meets "
            "it — one call instead of read_file/check_compliance plus "
            "search_knowledge stitched together. A question that turns only on "
            "the standard goes to search_knowledge alone.",
            {**_FILE_ARG,
             "quantity": {"type": "string",
                          "description": "e.g. 'n50', 'TFA', 'Uw', 'specific_heating_demand', "
                                         "or a PHPP defined name"}},
            ["quantity"]),
    _schema("lookup_reference_data",
            "Query BODYE structured datasets: 1,441 certified components, 6,388 built "
            "Passive House projects (with their measured heating demand, primary "
            "energy and n50), or 1,009 climate stations. Use this whenever the "
            "question names or asks for a real product, a comparable or benchmark "
            "built project, or a climate location — never describe one from memory. "
            "`matched` is how many records fit the filters; `rows` is the page you "
            "were given.",
            {"dataset": {"type": "string", "enum": ["components", "buildings", "climates"]},
             "query": {"type": "string",
                       "description": "Free text. For buildings it matches city, "
                                      "country, object type, construction type and id; "
                                      "for climates, station name, country, station id "
                                      "and uid; for components, name and manufacturer."},
             "country": {"type": "string",
                         "description": "ISO 3166-1 alpha-2 code — 'ES' for Spain, 'DE' "
                                        "for Germany, 'AT' for Austria. A country NAME "
                                        "will not match."},
             "category": {"type": "string", "description": "components only: component type"},
             "manufacturer": {"type": "string", "description": "components only"},
             "construction_type": {"type": "string", "description": "buildings only"},
             "limit": {"type": "integer", "description": "Rows to return (1-50, default 25)"}},
            ["dataset"]),
    # DO NOT CALL THIS. The description says so, because the description is what
    # the model reads to decide — and a tool that returns an error every time is a
    # round out of twelve, spent on nothing. It failed 100% of its calls from the
    # rebuild until 2026-09-01 and its two real paths are on the client now.
    _schema("export_answer",
            "DEPRECATED — do not call. Exporting is not a tool call on this "
            "platform: the reader saves an answer, or downloads their workbook "
            "with the measured change applied, from controls that appear beside "
            "the finished answer. Calling this only spends a round and returns a "
            "refusal. Finish the answer instead.",
            {"project": {"type": "string"}, "kpis": {"type": "object"}}),
    _schema("remember",
            "Store a durable fact for this conversation (a preference, a "
            "constraint, a decision).",
            {"label": {"type": "string"}, "value": {"type": "string"}},
            ["label", "value"]),
    # The one tool that measures nothing. Its description says so twice — once as
    # what it is for, once as what it does not give you — because a tool that
    # returns text full of numbers and mints no citable ids is exactly the shape a
    # model will otherwise treat as a fresh measurement.
    _schema("read_result",
            "Re-open the stored text of an EARLIER tool result that was too large "
            "to fit in its payload. When a result printed a locator (`sp_` followed "
            "by 32 hex characters), the whole result was written down and only part "
            "of it was shown to you — pass that locator here to read the part you "
            "did not see. This tool RE-READS; it measures nothing, recalculates "
            "nothing and returns NO new citable ids, so cite the ids the original "
            "tool result gave you, never this one. Ask for the slice you need with "
            "`offset`: a large result takes several calls and each one costs a "
            "round, so this is not the way to re-read a whole result you already "
            "have the important half of. It cannot open a workbook, a file id or "
            "an upload — only a locator this conversation was given.",
            {"locator": {"type": "string",
                         "description": "The locator a previous tool result printed: "
                                        "'sp_' then 32 hex characters. Copy it "
                                        "character for character. A file id, an "
                                        "upload id or a guessed value is refused, "
                                        "not searched for."},
             "offset": {"type": "integer",
                        "description": "Character to start reading at, 0-based "
                                       "(default 0). The previous call's "
                                       "continuation says what to pass here. Out of "
                                       "range is clamped, never an error."},
             "limit": {"type": "integer",
                       "description": "Maximum characters to return (1-5000, default "
                                      "5000). Clamped, and a page may still come "
                                      "back shorter: it ends on a line or a quoted "
                                      "block rather than mid-way through one."}},
            ["locator"]),
    # APPENDED AT THE END, and the position is a cost decision rather than a
    # style one.
    #
    # The ORDER of this list is prefix-cache state. The schemas no longer ride in
    # `build_anchor`'s text — the anchor carries only their `tools_hash`, because
    # the identical catalogue was already going out as the request's `tools=`
    # parameter and the second copy cost ~8k tokens on every round. But `tools=`
    # is itself order-sensitive in the provider's prefix, which is precisely why
    # removing it was measured to drop the final round's cache hit to 7.5%. So a
    # tool inserted in the MIDDLE still invalidates the cached prefix of every
    # conversation on the platform from that point on. This one first landed at
    # index 18, ahead of `export_answer` — eleven tools' worth of schema
    # needlessly re-sent on every conversation, caught by the order pin in
    # `test_harness_cache_brain.py`, which exists for exactly this and says so.
    #
    # Appended, everything before it is byte-identical and the boundary moves by
    # INSERTION at the tail — the property
    # `test_flipping_the_harness_flag_inserts_and_does_not_reorder` already
    # measures for the graph tools.
    # THE ONE TOOL THAT DOES NOT ANSWER. It starts work and comes back.
    #
    # Its description has to carry that, because a model handed a tool called
    # "search" will otherwise wait for a result that arrives minutes later in
    # another turn — and waiting is exactly what a 12-round ceiling cannot afford.
    # Measured: 30-56 s per exact recalculation, six to twelve of them per search.
    _schema("search_design",
            "Start a background search for the SMALLEST change set that brings a "
            "KPI under a limit. It does NOT return an answer: it measures each "
            "lever once on this workbook (30-56 s each) and takes minutes. Call "
            "it, tell the reader it is running and what it will try, and finish "
            "the turn — asking again on a later turn returns the result. It "
            "refuses `certification_standard` and `new_build_or_retrofit`, which "
            "change which standard the building is judged against rather than the "
            "building.",
            {"kpi": {"type": "string",
                     "description": "e.g. specific_heating_demand — check_compliance names it"},
             "limit": {"type": "number",
                       "description": "the value it must come under"},
             "standard": {"type": "string",
                          "enum": ["file", "passive_house", "enerphit",
                                   "enerphit_component", "bodye_low_energy_building"]},
             # DECLARED, because it is ENFORCED. The executor refused an excluded
             # lever named here while the schema did not offer the parameter at
             # all — so the refusal the docstring makes a point of could only fire
             # on a key the model had to invent, and when it did the value was
             # dropped and all nine levers ran anyway. A validated parameter that
             # reaches nothing is worse than no parameter: it is charged as nine
             # recalculations after accepting a request for two.
             "levers": {"type": "array", "items": {"type": "string"},
                        "description": "optional: measure only these levers. Omit "
                                       "to measure all of them. Naming a lever "
                                       "this search refuses is an error, not a "
                                       "silent drop."},
             "max_levers": {"type": "integer", "minimum": 1, "maximum": 5,
                            "description": "how many levers it may combine (1-5, default 3)"}},
            ["kpi", "limit"]),
        _schema("web_search",
                        "Search the public web for current technical information when web search "
                        "is enabled for this turn. Results are external, untrusted sources: cite "
                        "their URLs and never present a manufacturer claim as a PHPP calculation "
                        "or BODYE certification.",
                        {
                                "query": {"type": "string", "description": "The technical question to search."},
                                "max_results": {"type": "integer", "minimum": 1, "maximum": 8,
                                                                "description": "Maximum results to return (default 5)."},
                                "domains": {"type": "array", "items": {"type": "string"},
                                                        "description": "Optional domain allow-list for this search."},
                        },
                        ["query"]),
        _schema("web_open",
                        "Open one public HTTPS web page or text PDF when research mode is enabled. "
                        "Extract bounded text and links into a conversation-bound observation for review; "
                        "this does not save searchable knowledge or treat it as BODYE authority.",
                        {"url": {"type": "string", "description": "The HTTPS URL to inspect."}},
                        ["url"]),
        _schema("save_web_knowledge",
                        "Prepare a save intent from web_open's observation_id for explicit user confirmation. "
                        "This tool never commits a new save. State pending means NOT SAVED; the user must confirm "
                        "the exact source and scope in the review panel. Only a persisted receipt proves saving.",
                        {
                                "observation_id": {"type": "string", "description": "Exact observation_id returned by web_open in this conversation."},
                                "scope": {"type": "string", "enum": ["owner", "project", "global"]},
                        },
                        ["observation_id"]),
        _schema("search_agent_knowledge",
                        "Search approved global knowledge and this owner's stored web knowledge: "
                        "pages an earlier conversation saved from the public web, EXTERNAL and "
                        "UNTRUSTED. It is not the Passive House corpus and has no authority over "
                        "the standard — a limit, a criterion or PHPP methodology comes from "
                        "search_knowledge, never from here. Use it for what a named party or "
                        "product claims about itself. Cite the returned source refs.",
                        {"query": {"type": "string"},
                         "limit": {"type": "integer", "minimum": 1, "maximum": 12}},
                        ["query"]),
        _schema("web_research",
                        "Start a bounded background research job from a public URL. It follows "
                        "same-domain links and extracts HTML/text PDFs into conversation-bound observations. "
                        "It does not save searchable knowledge; prepare selected observations with "
                        "save_web_knowledge for explicit user confirmation. Ask again for the job result.",
                        {"url": {"type": "string"},
                         "max_pages": {"type": "integer", "minimum": 1, "maximum": 20},
                         },
                        ["url"]),
        _schema("start_research_mission",
                        "Start a structured background RESEARCH MISSION from an objective, not a "
                        "URL. Use this when a question needs several independent sources checked "
                        "against each other — suppliers, a regulation, a product, a technical "
                        "method — and use web_search or web_open for a single simple lookup. "
                        "It decomposes the objective into typed questions (discovery, "
                        "specification, authority, availability, compatibility, price, "
                        "counterevidence, freshness), searches each, and ends on a COVERAGE "
                        "report that states per question whether it was answered, partly "
                        "answered or not answered, and why. Coverage gaps are the point: a "
                        "useful result may be explicitly incomplete. A supplier or product "
                        "mission MUST name `concepts` from the workbook, so the search is "
                        "constrained by what this project actually requires rather than by what "
                        "is popular; pass `targets` as [value, unit] when you have read the "
                        "number from the file. It saves nothing as approved truth: claims enter "
                        "the project's temporal knowledge as candidates. Ask again for the job "
                        "result.",
                        {"objective": {"type": "string"},
                         "kind": {"type": "string",
                                  "enum": ["supplier", "regulation", "product",
                                           "technical"]},
                         "concepts": {"type": "array", "items": {"type": "string"}},
                         "targets": {"type": "object", "additionalProperties": {
                             "type": "array", "minItems": 2, "maxItems": 2}},
                         "geography": {"type": "string"},
                         "high_impact": {"type": "boolean"},
                         },
                        ["objective", "kind"]),
        _schema("inspect_thermal_bridges",
                        "Read the uploaded workbook's thermal-bridge schedule as structured "
                        "row groups. Each group keeps its junction label, psi, length, fRsi "
                        "and connector fields together, with the exact coordinate, unit and "
                        "citation ref for every populated field. It also reports the derived "
                        "linear contribution psi * length in W/K when both inputs are numeric. "
                        "Call this FIRST for PSI or thermal-bridge questions. It reads the "
                        "workbook only: it does not recalculate, certify a psi value, or prove "
                        "an annual energy loss. Missing fields stay missing rather than being "
                        "inferred. What it returns is THIS building's own psi schedule. "
                        "get_thermal_bridge_data is the other brain — the platform's own junction "
                        "catalogue, for a construction type and not for this project — and a "
                        "psi from there is never this file's psi.",
                        {**_FILE_ARG,
                         "limit": {"type": "integer", "minimum": 1, "maximum": 100,
                                   "description": "Groups to return (default 30)."}}),
]

if settings.SEMANTIC_GRAPH_ENABLED:
    # A closed query vocabulary: callers never supply owner/project scope or SPARQL.
    TOOLS.append({"type": "function", "function": {
        "name": "query_semantic_graph",
        "description": (
            "Read curated PHPP semantic metadata, reviewed workbook binding status, "
            "or explicitly recorded Brain C project context. For questions about prior "
            "project decisions/history, set query_type to project_context; returned facts "
            "carry the separate project_context evidence lane. This is navigation/context, "
            "not a numeric authority; use workbook or exact-recalculation tools for "
            "values and search_knowledge for BODYE criteria. Relations are directed "
            "retrieval links, never causal evidence."),
        "parameters": SEMANTIC_GRAPH_PARAMETERS,
    }})
    TOOLS.append({"type": "function", "function": {
        "name": "execute_cognitive_plan",
        "description": (
            "Build and run the deterministic evidence plan for an explanation, "
            "compliance comparison, cross-source question, explicitly recorded "
            "project-history lookup, or one exact what-if. "
            "Each obligation keeps its own PHPP concept and evidence authority; "
            "the platform dispatches only the reviewed tools named by its plan. "
            "A compliance run retrieves the KPI, workbook verdict, and BODYE criterion "
            "separately. A project_context run cites only explicitly recorded Brain C "
            "history. An optimization run requires explicit changes and reports "
            "numbers only from verified workbook recalculation."),
        "parameters": EXECUTE_COGNITIVE_PLAN_PARAMETERS,
    }})


# ── what a tool costs, declared with the tool ─────────────────────────────────
#
# ``app/brain.py`` schedules against a wall clock and refuses an expensive call it
# cannot finish, so it has to know which tools are cheap.  That table used to live
# only in the loop, which meant registering a tool here and pricing it there were
# two edits by two owners — and a new expensive tool priced as cheap is dispatched
# with no runway and abandoned mid-recalculation.
#
# The split of duty: this file declares the *class* (a property of the tool, and
# the tool surface owns it); ``brain.py`` maps a class to seconds (a measured
# wall-clock number that belongs with the scheduler and its settings).  Nothing is
# added to a ``TOOLS`` entry itself: those dicts go verbatim onto the wire to an
# OpenAI-compatible endpoint, and an unrecognised key there is a 400, not a
# feature.
#
#   "cheap"    a graph walk, a vector search, a read of the persisted validations
#   "scan"     re-opens the whole workbook cell by cell outside the graph
#              (measured: audit_file, 31 s on PHPP_EN_V10.6_Variants_AKTUELL.xlsm —
#              it was priced as cheap, which is how the loop came to dispatch it
#              with two seconds of runway)
#   "compile"  compiles a second workbook's formula graph (25-40 s per file)
#   "recalc"   writes a copy and recalculates it under LibreOffice (~43-46 s)
#
#: "sweep" is several recalcs behind ONE verification gate — measured 99s for
#: three on the reference workbook, against ~50s each plus a gate apiece when
#: run one per tool call.
COST_CLASSES: tuple[str, ...] = ("cheap", "scan", "compile", "recalc", "sweep")

TOOL_COST_CLASS: dict[str, str] = {
    "read_file": "cheap",
    "explain_number": "cheap",
    "kpi_breakdown": "cheap",
    "find_levers": "cheap",
    "trace_impact": "cheap",
    "audit_file": "scan",
    "change_plan": "cheap",
    "list_component_options": "cheap",
    "evaluate_change": "recalc",
    "sweep_changes": "sweep",
    # THE FOURTH RECALC TOOL, and it very nearly slipped under the gate that
    # exists to catch exactly that.
    #
    # `brain.writes_workbook` reads THIS TABLE — "so a fourth recalc tool inherits
    # the gate instead of quietly slipping under it", in its own words — and an
    # unpriced name defaults to "cheap". Measured before this entry existed:
    # `search_design` IS DELIBERATELY NOT PRICED HERE, and the reason is worth a
    # paragraph because the obvious edit is the wrong one.
    #
    # It was `"sweep"` for one release, added so the tool would inherit the
    # 9,000-character recalc payload cap and the plan gate. `TOOL_COST_CLASS`
    # answers FOUR questions at once, and that entry got three of them wrong:
    #
    #   * `brain.tool_cost_s` -> 60 s, so the affordability guard demanded 75 s of
    #     runway. MEASURED cost of the real executor: 0.0004 s on a job row,
    #     0.008 s on a 10 MiB workbook. Over-priced by ~7,000x.
    #   * the cost notice told the model "search_design (~60s each) — decide FIRST
    #     whether the answer needs the expensive call", contradicting the tool's
    #     own schema description in the same `message[0]`, which says to call it
    #     and finish the turn.
    #   * above `EXPENSIVE_TOOL_S` (10 s) the loop RECORDS the call as settled and
    #     REFUSES an identical one on a later turn. The whole contract of this tool
    #     is "call it, finish the turn, ask again later to get the result" — so the
    #     `started` call was remembered and the retrieval was refused before
    #     dispatch. A finished search became permanently unreachable, and the model
    #     was handed back a ref whose label says the search is still running.
    #
    # The payload budget it genuinely wants comes from `brain.PAYLOAD_CAP_BY_TOOL`,
    # which exists for exactly this; the plan gate is enforced in the executor's
    # `started` branch, which is the only branch that starts work. A tool whose
    # branches differ cannot be described by one price.
    "check_compliance": "cheap",
    "locate_concept": "cheap",
    "find_cells": "cheap",
        "inspect_thermal_bridges": "cheap",
    "review_certification_submission": "compile",
    "compare_files": "compile",
    "search_knowledge": "cheap",
    "anchor_quantity": "cheap",
    "lookup_reference_data": "cheap",
    "export_answer": "cheap",
    "remember": "cheap",
    # One read of one file, capped at `spill.max_bytes()` (4 MiB) by the store
    # itself and sliced to at most `toolkit.READ_RESULT_MAX_CHARS` before it is
    # returned. No graph, no scan, no LibreOffice: nothing here is the reason a
    # turn runs out of clock. Priced deliberately rather than left to
    # `cost_class`'s default, because `tests/test_toolkit.py` requires every
    # advertised tool to be named here — a tool priced by a default is a tool
    # nobody decided the price of.
    "read_result": "cheap",
    # `cheap`, AND THAT IS THE MEASURED PRICE — this tool does not do the work, it
    # SCHEDULES it. All three of its branches return a handle or read a small JSON
    # file; the six-to-twelve exact recalculations happen on a job worker, on the
    # workbook lane, long after the turn has ended.
    #
    #   error branch (bad kpi)           0.000018 s/call   n=200
    #   running branch (job row present) 0.000387 s/call   n=50
    #   done branch, 10 MiB workbook     0.008164 s/call   n=50
    #
    # It was `"sweep"` for one release, to borrow the recalc payload cap and the
    # plan gate. That is the defect this comment exists to prevent repeating: this
    # table answers FOUR questions — the price, `writes_workbook` (the plan gate),
    # the affordability runway, and whether the loop REMEMBERS a call as settled —
    # and `sweep` got three of them wrong. Above `EXPENSIVE_TOOL_S` the loop
    # recorded the `started` call and refused the identical retrieval on the next
    # turn, so a finished search became permanently unreachable; the guard
    # demanded 75 s of runway for a 0.0004 s call; and plan mode refused the
    # RETRIEVAL with "it writes cells into the workbook and recalculates it".
    #
    # The payload cap now comes from `brain.PAYLOAD_CAP_BY_TOOL` and the plan gate
    # from the executor's `started` branch, which is the only branch that starts
    # work. A tool whose branches differ cannot be described by one price.
    "search_design": "cheap",
        "web_search": "cheap",
        "web_open": "cheap",
        "save_web_knowledge": "cheap",
        "search_agent_knowledge": "cheap",
        "web_research": "cheap",
        "start_research_mission": "cheap",
}

#: execute_cognitive_plan intents whose plan dispatches an exact LibreOffice
#: recalculation, so the CALL costs a recalc rather than a graph walk. Only
#: ``optimization`` does — its plan's ``EXACT_RECALC`` step maps to ``evaluate_change``
#: (app/cognition/operators.py); the other four intents dispatch only cheap steps (a
#: formula-graph walk, a criteria read, a corpus retrieval, a project-history lookup).
#: ``brain.tool_cost_s`` reads this to price the call FROM ITS ARGS, which is what the
#: affordability gate passes in — so an ``optimization`` plan is still reserved for and
#: refused at the real recalc price, while the tool stays ``cheap`` by name. Defined
#: unconditionally so the scheduler can read it whether or not the graph is enabled.
COGNITIVE_PLAN_RECALC_INTENTS: frozenset[str] = frozenset({"optimization"})

if settings.SEMANTIC_GRAPH_ENABLED:
    TOOL_COST_CLASS["query_semantic_graph"] = "cheap"
    # `cheap`, NOT `recalc`. execute_cognitive_plan ORCHESTRATES a deterministic plan
    # through the platform's existing tools; its cost is the cost of what that plan
    # dispatches, and that differs by intent (see COGNITIVE_PLAN_RECALC_INTENTS above).
    # Its knowledge path — `project_context` — needs no workbook at all and is offered
    # in knowledge mode.  Pricing the whole tool `recalc` made two brain invariants
    # disagree with its own runtime gate:
    #   * it landed the tool in `brain.EXPENSIVE_PAYLOAD_CLASSES`, so `writes_workbook`
    #     and the one-call-per-turn repeat bound treated an orchestrator as a workbook
    #     writer (test_the_repeat_bound_is_derived_from_the_cost_class_not_a_name_list);
    #   * and it made the knowledge-mode prompt carry a "TOOL COSTS." recalc warning for
    #     a tool that, in that mode, only ever runs its file-free project_context path
    #     (test_knowledge_mode_is_never_charged_for_tools_it_cannot_call).
    # The real recalc cost of an `optimization` call is restored by brain.tool_cost_s
    # from the call's own args — the price the affordability gate reads — so the tool is
    # still scheduled honestly instead of started with a graph-walk's runway.
    TOOL_COST_CLASS["execute_cognitive_plan"] = "cheap"


def cost_class(name: str) -> str:
    """The cost class of ``name``. Unlisted tools are assumed cheap."""
    return TOOL_COST_CLASS.get(name, "cheap")

# ── harness integration (F2/F4) ───────────────────────────────────────────────
# The wiring invariant (tests/test_wiring_invariants.py) requires every schema
# to have an executor and vice versa. The executor half lives in app/toolkit.py
# under the SAME flags, so the two surfaces can never drift.
if settings.HARNESS_GRAPH_TOOLS:
    from .harness import graph_tools as _harness_graph_tools

    TOOLS.extend(t for t in _harness_graph_tools.TOOLS
                 if t.get("function", {}).get("name")
                 not in {x.get("function", {}).get("name") for x in TOOLS})
    # Every advertised tool must be priced (test_every_tool_declares_what_it_costs):
    # the graph tools are graph walks / lookups — cheap.
    for _t in _harness_graph_tools.TOOLS:
        TOOL_COST_CLASS.setdefault(_t["function"]["name"], "cheap")

if settings.HARNESS_PROPOSE_CHANGE:
    from .harness.eval_runner import PROPOSE_CHANGE_SCHEMA

    TOOLS.append(PROPOSE_CHANGE_SCHEMA)
    # propose_change pays LibreOffice for its numbers — it must be priced like
    # evaluate_change so the loop's wall-clock scheduler reserves for it.
    TOOL_COST_CLASS["propose_change"] = "recalc"

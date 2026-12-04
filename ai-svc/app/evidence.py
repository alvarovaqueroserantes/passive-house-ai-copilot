"""The Evidence Ledger — the typed provenance record every tool result carries.

The platform's contract with the user is that any number it shows can be opened
and traced.  That is only enforceable if provenance is a *typed value* produced
by the tools themselves, rather than prose the model writes afterwards.  Every
tool returns ``{"data": ..., "evidence": [EvidenceRef, ...]}``; the synthesis
layer may only cite refs that appear in the ledger.

Five kinds, discriminated by ``kind``:

``cell``      a coordinate in the user's own workbook  (source lane A/B)
``passage``   a chunk of the reference corpus          (source lane C)
``record``    a row of the BODYE structured datasets     (source lane D)
``document``  a quote from a document the user supplied (source lane E)
``computed``  a value this platform derived, naming the inputs it derived it from

``computed`` is the honest escape hatch: it is the only kind that does not point
at something pre-existing, so it must name its ``inputs`` (other refs) and the
``method`` used.  A computed ref with no inputs is a fabrication and is rejected.

``document`` is the *untrusted* kind.  A supplier datasheet, a quote or a
declaration of performance is a real source and belongs in the ledger — half the
numbers in a real design session come from one — but it reaches us through text
extraction, which guesses.  So a document ref carries the verbatim ``text`` it was
read from and a ``page``, and until a human confirms it, it may be shown and
quoted but may never feed a computation or a write.  ``computed_ref`` rejects an
unconfirmed document input outright: the moment an OCR guess becomes an input to a
derived number, the number looks exactly as traceable as a real one.

**The third fabrication, and where it is caught (O3).**  ``computed_ref`` can
reject zero inputs, and it can reject an unconfirmed document input it is handed
as an *object*.  It cannot reject an input ``ref_id`` that names nothing at all —
at construction time it has no ledger to resolve against.  That check lives here
instead, at the two moments a ledger exists: ``Ledger.add`` refuses the batch, and
``unresolved_computed_inputs`` reports faults over a *persisted* ``ledger_json``,
which is the copy that outlives the turn and the only one a reviewer can open
afterwards.  A derived number naming an input nobody can open is traceable in
appearance only — worse than an untraced one, because it reads as checked.

**Where it runs on a real turn.**  ``brain._admit_refs``, through the reporting
door, at both moments a ref can become citable: when a tool result is admitted to
the turn's ledger, and when a result that outlived its turn lands in the carry
(``brain._land_background``).  Enforcing only the first would leave the rule
holding for a fast call and open for a slow one — and a recalculation is the slow
one.  ``Ledger`` is the specification of the rule rather than a caller of it; its
own docstring says why, and which test forbids the two from drifting.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Literal, Optional

Lane = Literal["file_graph", "exact_recalc", "corpus", "reference_data", "derived",
               "supplied_doc", "web", "causal_analysis", "project_context"]


@dataclass(frozen=True)
class EvidenceRef:
    """One citable fact. ``ref_id`` is content-derived, so identical facts dedupe."""

    kind: Literal["cell", "passage", "record", "computed", "document", "estimate"]
    lane: Lane
    label: str
    # cell
    coordinate: Optional[str] = None
    sheet: Optional[str] = None
    formula: Optional[str] = None
    named_range: Optional[str] = None
    # passage
    document: Optional[str] = None
    section: Optional[str] = None
    score: Optional[float] = None
    text: Optional[str] = None
    # web source provenance
    url: Optional[str] = None
    canonical_url: Optional[str] = None
    domain: Optional[str] = None
    retrieved_at: Optional[str] = None
    source_type: Optional[str] = None
    terms_status: Optional[str] = None
    content_hash: Optional[str] = None
    #: The permission the quoted text is held under, carried from the corpus chunk.
    #:
    #: It travels WITH the quote or it does not travel at all. `SOURCES.md` governs
    #: how licensed material may be surfaced, and until now the only thing that
    #: knew a passage was from the licensed PHPP manual rather than a free
    #: Passipedia article was the retrieval row — which is discarded once the refs
    #: are built. Everything downstream, the answer and the UI included, saw the
    #: same undifferentiated quote.
    #:
    #: Not in `ref_id`'s seed: two readings of one passage are one fact whatever
    #: label they carry, and adding it would have renumbered every passage ref that
    #: already exists.
    licence: Optional[str] = None
    # record
    dataset: Optional[str] = None
    record_id: Optional[str] = None
    # Brain C — an explicitly recorded project fact, kept separate from web,
    # corpus, reference data, supplied documents and workbook evidence.
    source_owner: Optional[str] = None
    project_id: Optional[str] = None
    author: Optional[str] = None
    valid_from: Optional[str] = None
    valid_to: Optional[str] = None
    recorded_at: Optional[str] = None
    approval_state: Optional[str] = None
    source_episode: Optional[str] = None
    # document
    page: Optional[int] = None
    confirmed: Optional[bool] = None
    # computed
    method: Optional[str] = None
    inputs: tuple[str, ...] = ()
    # estimate — `DOC 07 §6`'s causal lane. Eight fields are required of a causal ref
    # and two of them already existed: `method` above and `value` below. These are the
    # other six.
    #
    # They exist so that a causal estimate cannot be published in the shape of a
    # measurement. `DOC 07 §7`: a user may see a PHPP what-if and a causal
    # intervention, *pero nunca con el mismo wording de exactitud* — and the
    # difference has to be carried by the ref, because the wording is downstream of it.
    model_id: Optional[str] = None
    data_version: Optional[str] = None
    estimand: Optional[str] = None
    confidence_interval: Optional[tuple[float, float]] = None
    assumptions_ref: Optional[str] = None
    #: What the refutation found. `DOC 07 §9` makes this mandatory for any causal
    #: result a tool shows, and `not_robust` is a value it may hold: *no esconder el
    #: análisis; mostrar que el efecto no es estable.*
    refutation_summary: Optional[str] = None
    # any kind
    value: Any = None
    unit: Optional[str] = None
    group_id: Optional[str] = None
    field: Optional[str] = None
    #: Where a compliance LIMIT came from, carried on the ref that publishes it.
    #:
    #: ``"workbook"`` — the workbook's own criteria cell (a ``cell`` ref only);
    #: ``"bodye_constant"`` — a Passive House constant this platform applies because
    #: the workbook states none (a ``record`` ref only, never a cell, so it can
    #: never be published with a workbook's authority). ``limit_exactness`` is the
    #: row's own vocabulary (``exact``, ``selector_dependent``, …,
    #: ``not_from_workbook``). Both travelled in the compliance payload and never
    #: on the ref, so the one place an answer's figure is checked and published —
    #: the ledger — could not tell the two apart (live eval, 2026-09-30).
    #:
    #: Not in `ref_id`'s seed, for the reason `licence` is not: adding it would
    #: renumber every limit ref that already exists.
    limit_source: Optional[str] = None
    limit_exactness: Optional[str] = None

    @property
    def ref_id(self) -> str:
        seed = "|".join(
            str(x) for x in (self.kind, self.lane, self.coordinate, self.document,
                             self.section, self.dataset, self.record_id,
                             self.method, self.label)
        )
        if self.group_id is not None or self.field is not None:
            seed += f"|g{self.group_id}|f{self.field}"
        # Appended only when set, so adding the document kind did not renumber every
        # ref id that already existed.
        if self.page is not None:
            seed += f"|p{self.page}"
        # A causal estimate's identity is its model, its data version and its
        # estimand: two estimates of the same effect from different cohorts are
        # different facts and must not dedupe. Appended only for this kind, which
        # nothing produced before F14, so no existing ref id moves.
        if self.kind == "estimate":
            seed += f"|m{self.model_id}|d{self.data_version}|e{self.estimand}"
        if self.lane == "project_context":
            seed += (f"|o{self.source_owner}|p{self.project_id}|a{self.author}"
                     f"|vf{self.valid_from}|vt{self.valid_to}|r{self.recorded_at}"
                     f"|s{self.source_episode}")
        if self.kind == "passage" and self.lane == "web":
            if self.canonical_url:
                seed += f"|u{self.canonical_url}"
            if self.content_hash:
                seed += f"|h{self.content_hash}"
        # THE QUOTE IS THE FACT, for this kind and only this kind.
        #
        # For a cell ref the coordinate identifies the fact and the text is a
        # rendering of it; two reads of `Verification!I36` ARE one fact and should
        # dedupe. For a document ref it is the other way round — ``document_ref``'s
        # own docstring says the quote is mandatory because "a number lifted out of a
        # PDF without the sentence it came from cannot be checked by the person it is
        # shown to". So the sentence is what distinguishes two readings, and leaving
        # it out of the seed made them one entry.
        #
        # Measured before this line existed: `document_ref("datasheet.pdf",
        # label="Ug", page=3, ...)` with "Ug = 0.52 (current spec)" and with
        # "Ug = 1.10 (superseded)" both minted `da076ecbe8c`, and `Ledger.add`'s
        # `setdefault` kept the first and dropped the second IN SILENCE. On a
        # platform whose whole claim is that a number is traceable to what it was
        # read from, losing the superseded figure without a word is the worst
        # available outcome — worse than an error, because nothing says it happened.
        #
        # Appended conditionally, for exactly the reason `page` above is: no other
        # kind's id may move. Hashed rather than inlined so a long quote does not
        # make the seed unbounded.
        if self.kind == "document" and self.text:
            seed += f"|t{hashlib.sha1(self.text.encode()).hexdigest()[:16]}"
        return f"{self.kind[0]}{hashlib.sha1(seed.encode()).hexdigest()[:10]}"

    def to_dict(self) -> dict:
        d = {k: v for k, v in asdict(self).items() if v not in (None, (), [])}
        d["ref_id"] = self.ref_id
        d["inputs"] = list(self.inputs)
        if not d["inputs"]:
            d.pop("inputs")
        return d


def cell_ref(coordinate: str, *, label: str, value: Any = None, sheet: str | None = None,
             formula: str | None = None, named_range: str | None = None,
             unit: str | None = None, exact: bool = False,
             group_id: str | None = None, field: str | None = None,
             limit_source: str | None = None,
             limit_exactness: str | None = None) -> EvidenceRef:
    """A cell in the user's workbook. ``exact=True`` marks a recalculated value.

    ``limit_source`` may only be ``"workbook"`` here: a cell is the workbook's, and
    a platform constant minted as one would be published as the file's own figure.
    """
    if limit_source not in (None, "workbook"):
        raise ValueError(
            f"a cell ref cannot carry limit_source={limit_source!r} — a limit that is "
            "not the workbook's own is a record_ref, never a workbook cell")
    return EvidenceRef(
        kind="cell",
        lane="exact_recalc" if exact else "file_graph",
        label=label, coordinate=coordinate, sheet=sheet, formula=formula,
        named_range=named_range, value=value, unit=unit,
        group_id=group_id, field=field,
        limit_source=limit_source, limit_exactness=limit_exactness,
    )


def passage_ref(document: str, *, label: str, section: str | None = None,
                text: str | None = None, score: float | None = None,
                licence: str | None = None) -> EvidenceRef:
    """A retrieved chunk of the reference corpus.

    ``licence`` is the corpus chunk's own label (``bodye-licensed-internal``,
    ``mosart-licensed-internal``, ``public``, ``passipedia-free``, ``internal``).
    Optional in the signature and expected in practice: every row ``rag.search``
    returns carries one, and a ref built without it shows a quote whose permission
    the reader cannot see.
    """
    return EvidenceRef(
        kind="passage", lane="corpus", label=label, document=document,
        section=section, text=text, score=score, licence=licence,
    )


def web_ref(url: str, *, label: str, text: str | None = None,
            canonical_url: str | None = None, domain: str | None = None,
            retrieved_at: str | None = None, source_type: str | None = None,
            terms_status: str | None = None, content_hash: str | None = None,
            document: str | None = None, section: str | None = None,
            value: Any = None, unit: str | None = None) -> EvidenceRef:
    """A citable external-web result, kept separate from the BODYE corpus lane."""
    return EvidenceRef(
        kind="passage", lane="web", label=label, document=document,
        section=section, text=text, url=url, canonical_url=canonical_url or url,
        domain=domain, retrieved_at=retrieved_at, source_type=source_type,
        terms_status=terms_status, content_hash=content_hash,
        value=value, unit=unit,
    )


def record_ref(dataset: str, record_id: str, *, label: str,
               value: Any = None, unit: str | None = None,
               limit_source: str | None = None,
               limit_exactness: str | None = None) -> EvidenceRef:
    """A row of the BODYE structured datasets (components, buildings, climates).

    ``limit_source`` may only be ``"bodye_constant"`` here, and then only with
    ``limit_exactness="not_from_workbook"``: a record is never the workbook's own
    criteria cell, and a constant that claimed any other exactness would be
    claiming to have been read from the file.
    """
    if limit_source not in (None, "bodye_constant"):
        raise ValueError(
            f"a record ref cannot carry limit_source={limit_source!r} — the "
            "workbook's own limit is a cell_ref at its criteria cell")
    if limit_source == "bodye_constant" and limit_exactness != "not_from_workbook":
        raise ValueError(
            "a bodye_constant limit is by definition not_from_workbook; "
            f"got limit_exactness={limit_exactness!r}")
    return EvidenceRef(
        kind="record", lane="reference_data", label=label,
        dataset=dataset, record_id=record_id, value=value, unit=unit,
        limit_source=limit_source, limit_exactness=limit_exactness,
    )


#: The dataset every Passive House fallback limit is minted under — the constant
#: ``toolkit._PH_CRITERIA`` supplies where the workbook states no limit. Named here
#: for the READER below. ``toolkit.py`` keeps the literal at both of its mint sites
#: on purpose: ``tests/test_web_limit_publication_fixture.py`` (PR #204) counts
#: those two literals, and the string is how a saved ledger is recognised, so a
#: producer and this reader naming it differently would be a silent miss, not an
#: error.
BODYE_CONSTANT_DATASET = "platform BODYE Classic fallback limits"


def normalise_stored_ref(row: Any) -> Any:
    """A persisted BODYE-constant limit ref, with the provenance its era did not write.

    From 9569135 (2026-09-18) until #197, ``read_file`` minted the fallback limit as
    a record under :data:`BODYE_CONSTANT_DATASET` with no ``limit_source`` and no
    ``limit_exactness``. Saved conversations keep those rows in
    ``messages.ledger_json``, and the carry is rebuilt from them. Neither field is
    in the id seed, so the rows kept their ids and stay citable — and that is the
    defect: the typed row every reader gets does not say the figure is the
    platform's, neither the file's own limit nor a citation of the standard, and
    the claim a carried ref advertises is the one ``material_claims`` builds from
    that row — a plain structured reference, with no ``limit``. A new answer citing
    it published a platform constant as reference data.

    A carried ref reaches the model through the carry notice (``brain._ref_line``),
    which prints the limit provenance ``_compact_ref`` shows — one rule,
    ``brain._shown_limit_provenance``. Normalising changes two things on that
    line: the provenance it prints, and the ``claim_id``, which now selects the
    descriptor carrying
    ``limit={"source": "bodye_constant", "exactness": "not_from_workbook"}``, so an
    answer citing it is published, and worded, as a BODYE constant.

    So the provenance is restored ON READ, never by rewriting the row. The stored
    ledger is customer data and a record of what an answer was allowed to cite
    then; an UPDATE or a migration over it is a human checkpoint, and would also
    break every stored publication built from it (see the caller in
    ``conversations._row_to_message``).

    Returns a NEW dict carrying ``limit_source="bodye_constant"`` and
    ``limit_exactness="not_from_workbook"`` when ``row`` is a ``record`` in the
    ``reference_data`` lane of this dataset stating no ``limit_source``; otherwise
    ``row`` itself, the same object. Never mutates, never touches ``ref_id``, and
    never re-derives it: ``claim_binding.bind_result`` re-keys a bound row to a
    digest of every field it had, so a stored id is not reproducible from the
    fields — and it is the id the saved answer's text cites.
    """
    if (not isinstance(row, dict) or row.get("kind") != "record"
            or row.get("lane") != "reference_data"
            or row.get("dataset") != BODYE_CONSTANT_DATASET
            or row.get("limit_source") is not None):
        return row
    return {**row, "limit_source": "bodye_constant", "limit_exactness": "not_from_workbook"}


def project_context_ref(record_id: str, *, label: str, value: Any,
                        source_owner: str, project_id: str, author: str,
                        valid_from: str, valid_to: str | None,
                        recorded_at: str, approval_state: str,
                        source_episode: str) -> EvidenceRef:
    """A registered Brain C fact with owner, project, author and bitemporal source."""
    required = {
        "record_id": record_id, "source_owner": source_owner,
        "project_id": project_id, "author": author,
        "valid_from": valid_from, "recorded_at": recorded_at,
        "approval_state": approval_state, "source_episode": source_episode,
    }
    missing = [name for name, item in required.items() if not str(item or "").strip()]
    if missing:
        raise ValueError(
            "project-context evidence requires explicit provenance fields: "
            + ", ".join(missing))
    if source_owner != author:
        raise ValueError("project-context author must match the authenticated owner")
    return EvidenceRef(
        kind="record", lane="project_context", label=label,
        dataset="project_history", record_id=record_id,
        source_owner=source_owner, project_id=project_id, author=author,
        valid_from=valid_from, valid_to=valid_to, recorded_at=recorded_at,
        approval_state=approval_state, source_episode=source_episode, value=value,
    )


def document_ref(document: str, *, label: str, text: str, page: int | None = None,
                 value: Any = None, unit: str | None = None,
                 confirmed: bool = False) -> EvidenceRef:
    """A quote from a document the user supplied.

    ``text`` is the verbatim extracted string the claim was read from, and it is
    mandatory: a number lifted out of a PDF without the sentence it came from
    cannot be checked by the person it is shown to.  ``confirmed`` stays False
    until a human agrees the reading is right, and until then this ref cannot feed
    a computation (see ``computed_ref``) or a write.
    """
    if not text or not text.strip():
        raise ValueError(
            f"document evidence '{document}' carries no quote — an extracted number "
            "without the text it came from cannot be verified by the reader"
        )
    return EvidenceRef(
        kind="document", lane="supplied_doc", label=label, document=document,
        text=text, page=page, value=value, unit=unit, confirmed=confirmed,
    )


def computed_ref(method: str, *, label: str, inputs: Iterable[EvidenceRef | str],
                 value: Any = None, unit: str | None = None,
                 group_id: str | None = None, field: str | None = None) -> EvidenceRef:
    """A value this platform derived. Must name the refs it was derived from."""
    unconfirmed = [i.document or i.label for i in inputs
                   if isinstance(i, EvidenceRef) and i.kind == "document"
                   and not i.confirmed]
    if unconfirmed:
        raise ValueError(
            f"computed evidence '{method}' derives from unconfirmed document "
            f"evidence ({', '.join(unconfirmed)}) — an extracted reading must be "
            "confirmed before a number can rest on it, or the guess inherits the "
            "credibility of a traced value"
        )
    ids = tuple(i.ref_id if isinstance(i, EvidenceRef) else str(i) for i in inputs)
    if not ids:
        raise ValueError(
            f"computed evidence '{method}' has no inputs — a derived number with no "
            "provenance is a fabrication"
        )
    return EvidenceRef(
        kind="computed", lane="derived", label=label, method=method,
        inputs=ids, value=value, unit=unit, group_id=group_id, field=field,
    )


def causal_ref(*, label: str, method: str, model_id: str, data_version: str,
               estimand: str, effect: Any, refutation_summary: str,
               confidence_interval: Optional[tuple[float, float]] = None,
               assumptions_ref: Optional[str] = None,
               unit: str | None = None) -> EvidenceRef:
    """A causal estimate. `DOC 07 §6`'s lane, and it cannot be minted without a refutation.

    This is the **world causal claim** of `DOC 07 §0` — *intervening on A affects Y
    under identified assumptions* — and it is deliberately not `derived` and not
    `exact_recalc`:

      * **not `derived`** (`§6`: *no mezclar con `derived` del workbook*). A derived
        number is arithmetic over admitted evidence and carries its input refs; a
        causal effect is an estimate over a cohort and carries a model.
      * **not `exact_recalc`** (`§7`). A PHPP what-if writes a cell and asks
        LibreOffice; a causal intervention assumes a structural model and estimates a
        distribution. *Un usuario puede ver ambos, pero nunca con el mismo wording de
        exactitud.*

    Four refusals, and the first is the one that matters most:

      * **no refutation, no ref** (`§9`): any causal result a tool shows must carry its
        falsification, and `not_robust` is a legitimate value — *no esconder el
        análisis; mostrar que el efecto no es estable.* A ref with no refutation would
        be an effect published as though nobody had tried to break it;
      * no model id: `§3` forbids an LLM inventing a DAG and publishing the result as
        fact, and a ref with no model has no DAG anybody reviewed;
      * no data version: `§13` requires provenance, and an effect without the cohort
        it came from cannot be reproduced or retracted;
      * no estimand: `§5`'s pipeline identifies one before estimating, and a number
        with no estimand is not an answer to a stated question.
    """
    if not refutation_summary.strip():
        raise ValueError(
            "causal evidence with no refutation summary — `DOC 07 §9` requires the "
            "falsification alongside any causal result a tool shows, and "
            "`not_robust` is a value it may carry rather than a reason to omit it")
    if not model_id.strip():
        raise ValueError(
            "causal evidence with no model id — `DOC 07 §3` forbids publishing a "
            "result from a DAG nobody declared")
    if not data_version.strip():
        raise ValueError(
            "causal evidence with no data version — an effect without the cohort it "
            "came from cannot be reproduced or retracted")
    if not estimand.strip():
        raise ValueError(
            "causal evidence with no estimand — `DOC 07 §5` identifies one before "
            "estimating, and a number with no estimand answers no stated question")
    return EvidenceRef(
        kind="estimate", lane="causal_analysis", label=label, method=method,
        model_id=model_id, data_version=data_version, estimand=estimand,
        value=effect, unit=unit, confidence_interval=confidence_interval,
        assumptions_ref=assumptions_ref, refutation_summary=refutation_summary,
    )


# ── O3: a computed ref's inputs must resolve in the ledger it is published with ─
#
# Two entry points, ONE implementation. ``Ledger.add`` raises before it mutates;
# ``unresolved_computed_inputs`` returns findings over the persisted rows. They
# share ``_input_faults`` deliberately — a live check and a durable check that
# disagree are worse than either alone, because the disagreement is invisible.
# ``tests/test_ledger_admission.py::test_the_two_doors_cannot_drift`` is what
# holds them in step, over a table rather than an example.


def _as_row(ref: dict | EvidenceRef) -> dict:
    """One ref in the wire shape, whichever end of the lifecycle it arrived from.

    The live ledger holds ``EvidenceRef`` objects; ``ledger_json`` holds the dicts
    ``to_dict`` produced. Normalising here is what lets one checker serve both.
    """
    if isinstance(ref, EvidenceRef):
        return ref.to_dict()
    return dict(ref or {})


def _resolvable_index(items: Iterable[Any]) -> dict[str, dict]:
    """``ref_id`` -> row, for everything a citation may resolve against.

    An item may be a ref, a persisted row, or a bare ``ref_id`` string. A bare id
    indexes to ``{}``: it resolves, but its contents are unknown, so the
    confirmation half of the check cannot run on it and deliberately does not
    guess. Rows always win over bare ids for the same key.
    """
    index: dict[str, dict] = {}
    for item in items:
        if item is None:
            continue
        if isinstance(item, str):
            index.setdefault(item, {})
            continue
        row = _as_row(item)
        rid = row.get("ref_id")
        if rid:
            index[str(rid)] = row
    return index


def _input_faults(rows: Iterable[dict], index: dict[str, dict]) -> list[dict]:
    """Every way a computed row in ``rows`` fails to rest on ``index``."""
    faults: list[dict] = []
    for row in rows:
        if row.get("kind") != "computed":
            continue
        missing: list[str] = []
        unconfirmed: list[str] = []
        for raw in row.get("inputs") or ():
            rid = str(raw)
            if rid not in index:
                missing.append(rid)
                continue
            source = index[rid]
            # The half ``computed_ref`` cannot reach. Its guard is object-level,
            # so a caller that already reduced its inputs to ids — which is
            # exactly what ``Ledger.add`` hands back — passes an unconfirmed
            # reading straight through it (pinned in tests/test_evidence.py).
            # Here the id resolves to the ref, so the state is readable.
            if source.get("kind") == "document" and not source.get("confirmed"):
                unconfirmed.append(rid)
        if missing or unconfirmed:
            faults.append({
                "ref_id": row.get("ref_id"),
                "method": row.get("method"),
                "label": row.get("label"),
                "missing": missing,
                "unconfirmed": unconfirmed,
            })
    return faults


def unresolved_computed_inputs(
    ledger: Iterable[dict | EvidenceRef],
    *,
    also_resolvable: Iterable[Any] = (),
) -> list[dict]:
    """Faults in a ledger as published — the check for the copy that is stored.

    ``ledger`` is ``ledger_json`` (or anything of that shape). ``also_resolvable``
    is what else this answer was allowed to cite: the conversation's ``carry_json``
    from earlier turns, as rows or as bare ids. Without it a legitimate
    cross-turn citation reads as a fabrication, which is the false positive this
    check would otherwise mint on every carried derivation.

    Returns findings rather than raising, and that asymmetry with ``Ledger.add``
    is the point: at the storage boundary the turn is already over and the answer
    has already reached the user, so the honest move is to record and count — the
    discipline O2 states for its own counter — not to destroy the record of what
    happened. The caller decides whether that is a log line or a gate.
    """
    rows = [_as_row(r) for r in ledger]
    index = _resolvable_index(list(also_resolvable) + rows)
    return _input_faults(rows, index)


def _fault_message(faults: list[dict]) -> str:
    parts: list[str] = []
    for f in faults:
        bits: list[str] = []
        if f["missing"]:
            bits.append("names input(s) that resolve to nothing: "
                        + ", ".join(f["missing"]))
        if f["unconfirmed"]:
            bits.append("rests on unconfirmed document evidence: "
                        + ", ".join(f["unconfirmed"]))
        parts.append(f"computed evidence '{f['method']}' ({f['ref_id']}) "
                     + " and ".join(bits))
    return ("; ".join(parts) + " — a derived number whose inputs cannot be opened "
            "is traceable in appearance only")


@dataclass
class Ledger:
    """Ordered, de-duplicated collection of refs accumulated across a turn.

    **THIS CLASS IS THE EXECUTABLE SPECIFICATION OF O3, AND THAT IS WHY IT HAS NO
    PRODUCTION IMPORTER.** Read this before deciding it is dead code.

    Its *checking* half is live. ``_input_faults`` is the one rule, and this class
    and ``unresolved_computed_inputs`` are two doors onto it over the same index.
    The enforcement path on a real turn is ``brain._admit_refs`` — the loop, at
    tool-result admission and at ``brain._land_background`` for a result that
    lands after its turn — and it goes through the *reporting* door, because it
    needs one verdict per ref rather than one per batch and it must never raise
    into a turn a reader is waiting on.

    Its *container* half is deliberately not wired, and wiring it would cost more
    than it bought. The loop holds WIRE ROWS (``dict``) and so does every one of
    its consumers — ``events.evidence``, ``events.done``, ``brain.remember_refs``,
    ``_value_mismatches``, ``_CitationScrub``. Storing ``EvidenceRef`` objects
    instead would put a re-derivation of the platform's most load-bearing payload
    on the hot path and hand ``done`` a re-rendered ledger instead of the bytes
    the tool produced — against this repository's own rule that you never build
    an object the production path cannot produce.

    So what this class is for is the STATEMENT of the rule: batch-atomic and
    raising, which is the correct semantics for a caller publishing a transaction
    and the stricter of the two verdicts. That is only a defensible arrangement
    if drift between the doors is impossible, which is what
    ``tests/test_ledger_admission.py::test_the_two_doors_cannot_drift`` exists
    for: over a table of the cases where they could plausibly diverge, it pins
    that ``Ledger(carried=X).add(*batch)`` raises exactly when
    ``unresolved_computed_inputs(batch, also_resolvable=X)`` is non-empty, that
    the two name the same refs, and that whatever the loop admits both doors then
    accept. Weaken either side — take the carry out of the index here, take the
    fixed-point iteration out of the loop — and that test goes red, naming the
    case.
    """

    _refs: dict[str, EvidenceRef] = field(default_factory=dict)
    #: What an earlier turn already published and this one may still cite — the
    #: conversation's ``carry_json``, as rows or bare ids. Empty is the honest
    #: default for a fresh turn; a ledger given no carry refuses a carried input,
    #: which is correct for a ledger that genuinely stands alone.
    carried: tuple[Any, ...] = ()

    def add(self, *refs: EvidenceRef | None) -> list[str]:
        incoming = [r for r in refs if r is not None]
        # Checked BEFORE anything is stored, so a refused batch leaves the ledger
        # exactly as it was. A half-added batch would be the worse outcome: the
        # caller sees an exception and the ledger still carries part of what
        # raised it.
        self._assert_inputs_resolve(incoming)
        out = []
        for r in incoming:
            self._refs.setdefault(r.ref_id, r)
            out.append(r.ref_id)
        return out

    def _assert_inputs_resolve(self, incoming: list[EvidenceRef]) -> None:
        """O3 on the live ledger. Raises; see the module docstring for why.

        This raises where ``unresolved_computed_inputs`` reports, for two reasons
        that are not caution: ``computed_ref`` already raises on the other two
        fabrications, so a third that merely logged would make the module's
        contract depend on which fabrication you committed; and the check is
        exact id membership, so unlike O2's value matching it has no tolerance
        rule and therefore no false-positive class to measure first.

        Inputs may arrive in the same call as the ref that names them, in any
        order, so the batch itself is part of what resolves — otherwise
        ``ledger.add(*result_refs)`` would refuse a perfectly ordered tool result
        for the order the tool happened to list it in.
        """
        computed = [r for r in incoming if r.kind == "computed"]
        if not computed:
            return
        index = _resolvable_index(
            list(self.carried) + list(self._refs.values()) + list(incoming))
        faults = _input_faults([r.to_dict() for r in computed], index)
        if faults:
            raise ValueError(_fault_message(faults))

    def extend(self, refs: Iterable[EvidenceRef | None]) -> list[str]:
        return self.add(*refs)

    def get(self, ref_id: str) -> Optional[EvidenceRef]:
        return self._refs.get(ref_id)

    def __contains__(self, ref_id: object) -> bool:
        return ref_id in self._refs

    def __len__(self) -> int:
        return len(self._refs)

    def to_list(self) -> list[dict]:
        return [r.to_dict() for r in self._refs.values()]

    def by_lane(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for r in self._refs.values():
            counts[r.lane] = counts.get(r.lane, 0) + 1
        return counts


def result(data: Any, evidence: Iterable[EvidenceRef | None] = ()) -> dict:
    """Standard tool return shape: payload plus the refs that justify it."""
    refs = [r for r in evidence if r is not None]
    return {"data": data, "evidence": [r.to_dict() for r in refs]}


# ── T4: one failure vocabulary ────────────────────────────────────────────────
#
# ``/ops/turns`` reports ``tool_failures`` as a bare count because a failure is a
# sentence and sentences do not group. A code does. ``app/harness/patch_engine.py``
# proved the shape on its eight patch-path codes and ``app/fs_policy.py`` minted
# two more, so this tuple is the UNION rather than a third list —
# ``tests/test_evidence.py`` fails if either of those modules grows a code that is
# not in it, which turns the drift into a gate failure at test time instead of a
# ``ValueError`` on a production failure path.

ERROR_CODES: tuple[str, ...] = (
    # The eight the platform already has recorded facts for (CLAUDE.md).
    "RECALC_UNVERIFIED",    # the recalc did not verify — the numbers are not quotable
    "BROKEN_WRITE_SLOT",    # one component slot breaks the model; re-measure without it
    "NOT_AN_INPUT",         # derived by PHPP, not a cell anyone writes
    "SESSION_EVICTED",      # PLATFORM_PHPP_MAX_SESSIONS=1 — the workbook was swapped out
    "GRAPH_NOT_COMPILED",   # the compile is still running (measured at 88 s)
    "LIBREOFFICE_BUSY",     # soffice recalcs contend; there is one
    "TOOL_TIMEOUT",         # the call ran past its budget
    "OWNER_SCOPE",          # app/fs_policy.py — another owner's upload
    # app/fs_policy.py's other refusal. Same sentence to the model, different
    # code, because "somebody tried to read another tenant's workbook" has to be
    # attributable in telemetry (fs_policy.py's own docstring).
    "FS_SANDBOX_DENIED",
    # app/harness/patch_engine.py's patch-path vocabulary, verbatim.
    "UNKNOWN_TARGET",
    "AMBIGUOUS_TARGET",
    "UNWRITABLE_ATTR",
    "ANCHOR_MISMATCH",
    "VALUE_INVALID",
    "NOT_OBSERVED",
    "WRITE_FAILED",
    "UNSUPPORTED_PATH",
    "WEB_DISABLED",
    "WEB_UNAVAILABLE",
    "PSI_EVIDENCE_INVALID",
    "PSI_CATALOGUE_UNAVAILABLE",
    "PSI_ROUTE_PREREQUISITE",
    # ── the layout the coordinate map is written against (W4.9) ───────────────
    #
    # The platform's 110 fixed coordinates are the ENGLISH v10.6 sheet's. On a
    # German-language or v10.4 workbook `check_compliance` and `kpi_breakdown`
    # found no cells and reported "this workbook does not expose the KPI cells
    # needed" — which reads as "your file is incomplete" rather than "this is a
    # layout we do not map". Attributable because the two are different problems
    # and only one of them is the user's to fix.
    "UNSUPPORTED_LAYOUT",
    # ── the spilled-result vocabulary (Wave 2 / T3) ───────────────────────────
    #
    # ``toolkit.read_result`` re-opens a tool result that did not fit its payload
    # and was written down whole beside it. Every way that read comes back empty
    # — a locator that is not one, a locator that names nothing, a locator that
    # belongs to another owner, a locator whose spill the sweep has collected —
    # is ONE fact to the model (*the stored text is not available to you*) and
    # one action fixes all four, so they share one code.
    #
    # It is a NEW code because the two that already fit the shape do not fit the
    # REMEDY. ``OWNER_SCOPE`` and ``FS_SANDBOX_DENIED`` both answer "name a file
    # from this conversation's own attachments" — advice a locator holder cannot
    # act on, because a locator is not a file and there is no attachment to name.
    # Re-using either would have put an unfollowable instruction on the one
    # failure path whose entire purpose is to recover a measurement that has
    # already been paid for.
    "RESULT_UNAVAILABLE",
    "RECALC_PROCESS_FAILED",
    "TEMP_STORAGE_EXHAUSTED",
    "SEMANTIC_GRAPH_DISABLED",
    "PROJECT_SCOPE_REQUIRED",
    "SEMANTIC_QUERY_REFUSED",
    "WORKBOOK_IDENTITY_UNAVAILABLE",
    "COGNITIVE_PLAN_REFUSED",
)

#: One remedy per code, for the MODEL BOUNDARY ONLY. ``error`` does not append it
#: and must not: the stored message stays machine-oriented so telemetry groups on
#: what happened, and the dispatcher appends the remedy on the way to the model
#: (T4's rule, from the harness's ``remediateFsError``). The seven patch-path codes
#: that ``patch_engine._DEFAULT_REMEDIES`` also carries are word for word its own
#: (compared 2026-08-28: 7 shared keys, 7 identical strings); ``VALUE_INVALID`` has
#: no entry there and gains its first one here.
REMEDIES: dict[str, str] = {
    "RECALC_UNVERIFIED": "the recalc did not verify — do not quote these numbers; "
                         "re-run the change on its own",
    "BROKEN_WRITE_SLOT": "one write slot breaks this workbook — re-measure without it "
                         "and say which slot was left unchanged",
    "NOT_AN_INPUT": "this value is derived, not an input — use the component lever "
                    "the refusal names",
    "SESSION_EVICTED": "the workbook was evicted to keep one session in memory — "
                       "re-attach the file and retry",
    "GRAPH_NOT_COMPILED": "the workbook graph is still compiling — retry in a moment",
    "LIBREOFFICE_BUSY": "a recalculation is already running — wait for it rather than "
                        "starting a second",
    "TOOL_TIMEOUT": "narrow the call (fewer variants, one lever) and retry",
    "OWNER_SCOPE": "name a file from this conversation's own attachments",
    "FS_SANDBOX_DENIED": "name a file from this conversation's own attachments",
    "UNKNOWN_TARGET": "check the coordinate with search_nodes or trace_cell",
    "AMBIGUOUS_TARGET": "pass a single coordinate (Sheet!A1), not a range",
    "UNWRITABLE_ATTR":
        "this attribute is derived, not an input — pick a writable lever",
    "ANCHOR_MISMATCH":
        "re-read the node, then retry with the current value as expect_old",
    "VALUE_INVALID": "the value is out of range or the wrong type for this attribute",
    "NOT_OBSERVED": "read the node first, then retry",
    "WRITE_FAILED": "the recalc did not verify — see the truncated error",
    "UNSUPPORTED_PATH":
        "use a supported patch class (SET_LEVER / UPDATE_NODE on a lever)",
    # ACTIONABLE BY THE USER, and that is the distinction from "no cells found".
    # Re-saving the project in the English v10.6 workbook is a thing they can do;
    # "your workbook does not expose the KPI cells" is not.
    # `read_file` used to be named here as a tool that survives an unmapped
    # layout. It does not: its KPI block IS the coordinate map, and as of W6.2 it
    # refuses with this same code rather than returning `kpis: []` with
    # `error: None`. A remedy pointing at a tool that can only refuse is a dead
    # end dressed as a way forward — see `toolkit.MAP_FREE_TOOLS`, which is the
    # one list the two toolkit refusals render from.
    "UNSUPPORTED_LAYOUT":
        "this workbook's layout is not the English PHPP v10.6 the coordinate map "
        "is written against — re-save the project in that workbook, or ask for "
        "audit_file and the graph tools, which do not need the map",
    # ACTIONABLE, which is the whole reason this code is not OWNER_SCOPE. Both
    # halves are things the holder of a locator can actually do: check the string
    # it copied, and — if the stored copy really is gone — pay for the measurement
    # again rather than quoting a number it cannot open.
    "RESULT_UNAVAILABLE":
        "copy the locator exactly as the tool result printed it; if it has expired, "
        "re-run the tool that produced it",
    "RECALC_PROCESS_FAILED":
        "the recalculation process failed; do not repeat the same change blindly — "
        "inspect the recalc error and retry one smaller change",
    "TEMP_STORAGE_EXHAUSTED":
        "the recalculation ran out of temporary disk space; clear stale recalc files "
        "or increase the temporary volume before retrying",
    "SEMANTIC_GRAPH_DISABLED":
        "use the established workbook and knowledge tools until the semantic graph route is enabled",
    "PROJECT_SCOPE_REQUIRED":
        "open this request inside an authenticated project before reading project context",
    "SEMANTIC_QUERY_REFUSED":
        "use a listed semantic query type and a concept id from the curated PHPP vocabulary",
    "WORKBOOK_IDENTITY_UNAVAILABLE":
        "select the authenticated workbook in this project before requesting workbook evidence",
    "COGNITIVE_PLAN_REFUSED":
        "retry with a supported intent and concepts from the curated PHPP vocabulary",
    "WEB_DISABLED": "enable web search for this turn before requesting external sources",
    "WEB_UNAVAILABLE": "configure or restore the approved web-search provider, then retry",
    "PSI_EVIDENCE_INVALID": "retry the workbook inspection; do not quote an ungrouped PSI value",
    "PSI_CATALOGUE_UNAVAILABLE": "use the workbook PSI schedule or configure the junction catalogue, then retry",
    "PSI_ROUTE_PREREQUISITE": "inspect the workbook PSI groups before searching for compatible suppliers",
}


def error(message: str, *, guidance: str | None = None, code: str | None = None,
          name: str = "") -> dict:
    """Standard tool failure. Never carries evidence — there is nothing to cite.

    ``message`` and ``guidance`` are unchanged in shape and meaning. Counted the
    day this landed, ``app/`` held 75 calls to this function (toolkit 49,
    graph_tools 19, eval_runner 3, brain 2, energy_balance 2) and not one passed
    either new argument, so every one of them still gets a byte-identical dict.
    That is why T4 could land as an addition rather than a migration; the count
    moves as call sites are classified, the property does not.

    ``code`` adds ``info: {"name": name, "code": code}`` — the harness's
    ``{message, info: {name, code}}`` shape, and the frozen contract for this
    wave. ``name`` is the FAILING TOOL's name: it is what ``brain._FailureLog``
    already keys its attempts on and what ``/ops/turns`` has to group by, and
    unlike an exception class it is fillable on every failure — most of these
    returns have no exception behind them at all. It defaults to ``""`` because
    the tool usually does not know its own registered name; the dispatcher does,
    and is the layer that stamps it.

    An unrecognised ``code`` raises. That is a real risk taken deliberately — a
    raise on a failure path turns a handled refusal into an unhandled 500 — and
    it is bounded two ways: no existing call site passes ``code``, so nothing can
    start raising by standing still, and ``tests/test_evidence.py`` pins the two
    other modules that mint codes against this tuple so a new code fails the gate
    rather than a request. A code that can be misspelled silently is a grouping
    key that quietly lies, which is the defect T4 exists to remove.
    """
    out: dict[str, Any] = {"data": None, "evidence": [], "error": message}
    if guidance:
        out["guidance"] = guidance
    if code is not None:
        if code not in ERROR_CODES:
            raise ValueError(
                f"unknown error code {code!r} — one vocabulary, and it is "
                f"evidence.ERROR_CODES ({', '.join(ERROR_CODES)})"
            )
        out["info"] = {"name": name, "code": code}
    return out


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)

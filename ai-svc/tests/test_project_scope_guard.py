"""A whole source can be project-scoped, and the per-chunk predicate cannot see it.

The per-chunk guard (U22, 2026-08-17) needs two corroborating identity signals
before refusing, because any one of them is a false positive in legitimate
reference material. That is right for a source that is mostly generic and
occasionally brushes past a real identity, and wrong for a source that IS one
identifiable client's project file: there, a chunk with no signals only means
that paragraph did not repeat the name.

Measured 2026-09-11: the Margerita ingest produces 258 chunks; the per-chunk
guard refused 11 and admitted 247, seventeen of which carried a non-reference
email address (nine personal @gmail.com accounts). `ingest_all.py` already told
the reader this source contributed nothing "by producing documents whose CHUNKS
the project-scope guard refuses". It did not. `PROJECT_SCOPED_SOURCES` makes that
sentence true, and these tests keep it true.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from data.rag import build_corpus  # noqa: E402

SCOPED = "Margerita PHPP Certification Project (Example City, NL)"

#: Text with not a single identity signal: no email, no address, no role label.
INNOCUOUS = "The glazing unit achieves Ug 0.70 W/(m2K) with a warm-edge spacer."


def test_a_scoped_source_is_refused_even_with_nothing_incriminating_in_it():
    """The point of the source-level rule. This chunk would sail through the
    per-chunk predicate, and it is still one client's project file."""
    rec = {"source": SCOPED, "text": INNOCUOUS}
    assert build_corpus._is_project_scoped(rec) == ["project_scoped_source"]


def test_an_ordinary_source_with_the_same_text_is_admitted():
    rec = {"source": "Passipedia", "text": INNOCUOUS}
    assert build_corpus._is_project_scoped(rec) == []


def test_one_signal_alone_still_does_not_refuse_an_ordinary_source():
    """The two-signal rule is deliberate: a course PDF quoting a manufacturer's
    contact address must not be refused. Tightening it here would be a
    regression, not an improvement."""
    rec = {"source": "Passipedia",
           "text": "Questions to sales@example.com about the spacer."}
    assert build_corpus._project_scope_signals(rec) == ["non_reference_email"]
    assert build_corpus._is_project_scoped(rec) == []


def test_two_signals_still_refuse_an_ordinary_source():
    rec = {"source": "Passipedia",
           "text": ("Client: Jan de Vries agreed the change.\n"
                    "Reply to jan.devries@example.com for the revised offer.")}
    assert len(build_corpus._is_project_scoped(rec)) >= 2


def test_a_public_licence_is_still_exempt():
    """The certified-buildings extract is MEANT to carry real project identity;
    that is the product. The source-level rule must not have broken it."""
    rec = {"source": "BODYE certified buildings", "licence": "public",
           "text": ("Client: Jan de Vries, Hoofdstraat 12. "
                    "Contact jan@example.com.")}
    assert build_corpus._is_project_scoped(rec) == []


def test_the_scoped_source_name_matches_the_ingest_module_exactly():
    """The guard is a string comparison, so a rename in the ingest module would
    silently unprotect the source while every other test still passed. This is
    the assertion that makes the rename loud."""
    from data.rag import ingest_margerita_project

    assert ingest_margerita_project.SOURCE_NAME in \
        build_corpus.PROJECT_SCOPED_SOURCES


def test_every_scoped_source_refuses_every_chunk_it_produces():
    """Whatever is on the list, nothing labelled with it may reach the corpus."""
    for source in build_corpus.PROJECT_SCOPED_SOURCES:
        records, refused, _ = build_corpus.chunk_docs([{
            "doc_id": "d1", "title": "T", "source": source,
            "licence": "internal", "text": INNOCUOUS * 40,
        }])
        assert records == []
        assert sum(len(v) for v in refused.values()) >= 1


# ── Brain C project-scope: a recorded statement is owner- and project-bound ─────
#
# A project_context ref carries no ``material_binding`` (the workbook lanes' owner
# check), so the publication boundary enforces scope on its own provenance fields.
# A recorded statement is citable only for the owner AND project that recorded it.


def _project_statement(*, owner="alice", project="proj-a"):
    from app import evidence
    return evidence.project_context_ref(
        "fact-1", label="decisions_log: n50 target 0.45 1/h",
        value="n50 target 0.45 1/h", source_owner=owner, project_id=project,
        author=owner, valid_from="2026-09-01", valid_to=None,
        recorded_at="2026-09-02", approval_state="candidate_external",
        source_episode="ep-1").to_dict()


def test_a_recorded_project_statement_is_scoped_to_its_owner_and_project():
    """G-C1.5 — another owner, or the same owner on another project, sees no C ref.

    Break-on-purpose: drop the owner/project check in the ``project_context``
    branch of ``material_claims.descriptor_for_ref`` and the mismatch cases below
    start producing claims — this test goes red.
    """
    from app.material_claims import build_catalog, descriptor_for_ref

    row = _project_statement(owner="alice", project="proj-a")

    # The owner and project that recorded it CAN cite it.
    own = {"owner": "alice", "project_id": "proj-a", "workbooks": {}}
    claim = descriptor_for_ref(row, own)
    assert claim is not None
    assert claim["authority"] == "recorded_project_statement"

    # Another owner cannot; the same owner on another project cannot.
    assert descriptor_for_ref(
        row, {"owner": "bob", "project_id": "proj-a", "workbooks": {}}) is None
    assert descriptor_for_ref(
        row, {"owner": "alice", "project_id": "proj-b", "workbooks": {}}) is None

    # And the material catalog excludes it entirely for the wrong owner.
    assert build_catalog([row], {"owner": "bob", "project_id": "proj-a",
                                 "workbooks": {}}) == {}

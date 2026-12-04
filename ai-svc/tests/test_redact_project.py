"""Redaction of a project-scoped source, and why patterns alone were not enough.

`build_corpus.PROJECT_SCOPED_SOURCES` refuses the Margerita source outright,
correctly: it is one identifiable client's project file, the U22 incident of
2026-08-17. But 128 of the 247 chunks the per-chunk guard would have admitted
were specifications, drawings and DesignPH checklists, and 117 of those carried
no identity signal at all. `redact_project` exists to get that material out from
under the identity.

THE FINDING THESE TESTS EXIST TO PIN. A first version redacted by pattern only
and got the guard to report zero signals across all 258 chunks. A direct search
then found the identity still there — the client's street in 12 chunks, the town
in 53, the given name in 32, and the project's name in 258 of 258 TITLES and
DOC_IDS, which the first version did not touch at all. The guard looks for a
street WITH A NUMBER, a non-reference email, or a name behind a role label, and
this corpus names its client in none of those three shapes.

So the guard is the floor and a list of the actual identifiers is the mechanism,
and `residual()` — which asks independently of the redactor — is the check that
decides. Nothing here trusts the redactor's own report of its success.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from data.rag import build_corpus as bc  # noqa: E402
from data.rag import redact_project as rp  # noqa: E402

NAMES = ["Ravensworth", "Dorpsstraat", "Oldenzaal", "Hendrika"]
SOURCE = "Passive House certification project, redacted extract (NL)"


def _doc(text, title="A title", doc_id="d1"):
    return {"doc_id": doc_id, "title": title, "text": text,
            "licence": "internal", "source": "whatever"}


# ── the mechanism: the named identifiers ─────────────────────────────────────

def test_a_named_identifier_is_removed_from_text():
    out, counts = rp.redact("The house on Dorpsstraat performs well.", NAMES)
    assert "Dorpsstraat" not in out
    assert counts["identifier"] == 1


def test_identifiers_are_case_insensitive_and_word_bounded():
    out, _ = rp.redact("DORPSSTRAAT and dorpsstraat and Dorpsstraatje", NAMES)
    assert "DORPSSTRAAT" not in out and "dorpsstraat" not in out
    # Word-bounded: a longer word that merely starts with it is left alone,
    # because over-redaction deletes the technical content this exists to keep.
    assert "Dorpsstraatje" in out


def test_the_title_and_the_doc_id_are_redacted_too():
    """The defect that pattern-only redaction left behind: the project's name
    was in 258 of 258 titles and doc_ids, both of which are published with
    every chunk."""
    docs = [_doc("body", title="Hendrika Project: Windows",
                 doc_id="hendrika_windows")]
    red, _ = rp.redact_docs(docs, source=SOURCE, doc_id_prefix="red_",
                            names=NAMES)
    assert "Hendrika" not in red[0]["title"]
    assert "hendrika" not in red[0]["doc_id"].lower()


def test_residual_asks_independently_and_finds_what_was_missed():
    """`residual` is the check that decides, so it must not agree with the
    redactor by construction. Given a doc the redactor never saw, it reports."""
    missed = [_doc("Hendrika signed it.", title="t", doc_id="i")]
    assert rp.residual(missed, NAMES) == {"Hendrika": 1}


def test_residual_is_empty_after_a_real_redaction():
    docs = [_doc("Hendrika at Dorpsstraat, Oldenzaal, signed.",
                 title="Ravensworth job", doc_id="ravensworth_1")]
    red, _ = rp.redact_docs(docs, source=SOURCE, doc_id_prefix="red_",
                            names=NAMES)
    assert rp.residual(red, NAMES) == {}


# ── the refusals, which are the safety property ──────────────────────────────

def test_it_refuses_to_emit_without_an_identifier_list():
    """Patterns alone produce something that LOOKS redacted and passes the
    guard while naming a client. That is worse than no redacted source, because
    it carries the reassurance of having been processed."""
    with pytest.raises(rp.MissingNameList):
        rp.redact_docs([_doc("x")], source=SOURCE, doc_id_prefix="red_",
                       names=[])


def test_it_refuses_a_source_label_that_is_itself_on_the_refusal_list():
    """Every chunk would be thrown away, silently, after all the work."""
    scoped = next(iter(bc.PROJECT_SCOPED_SOURCES))
    with pytest.raises(ValueError, match="PROJECT_SCOPED_SOURCES"):
        rp.redact_docs([_doc("x")], source=scoped, doc_id_prefix="red_",
                       names=NAMES)


def test_it_refuses_a_source_label_containing_a_redacted_identifier():
    """The label is published with every chunk, so redacting the body and
    naming the client in the label achieves nothing."""
    with pytest.raises(ValueError, match="source label"):
        rp.redact_docs([_doc("x")], source="Hendrika project, redacted",
                       doc_id_prefix="red_", names=NAMES)


def test_a_missing_names_file_raises_and_says_where_to_put_it(monkeypatch,
                                                              tmp_path):
    from data.rag import common
    monkeypatch.setattr(common, "RAW", tmp_path)
    with pytest.raises(rp.MissingNameList) as exc:
        rp.load_names("no-such-project")
    assert rp.NAMES_FILE in str(exc.value)


def test_the_names_file_is_read_longest_first(monkeypatch, tmp_path):
    """So a multi-word identifier goes before either of its words, and a
    comment or a blank line is not mistaken for a name."""
    from data.rag import common
    monkeypatch.setattr(common, "RAW", tmp_path)
    d = tmp_path / "p"
    d.mkdir()
    (d / rp.NAMES_FILE).write_text(
        "# a comment\n\nOldenzaal\nVan Oldenzaal Bouw\n  \n",
        encoding="utf-8")
    names = rp.load_names("p")
    assert names == ["Van Oldenzaal Bouw", "Oldenzaal"]


# ── the patterns, which are the floor and not the mechanism ──────────────────

def test_a_non_reference_email_goes_and_a_reference_one_stays():
    """A course PDF citing user-e95848@example.com is a citation. A client's address is
    not, and the guard exempts exactly that set of domains."""
    out, counts = rp.redact(
        "write to someone@example.com or to user-e95848@example.com", NAMES)
    assert "someone@example.com" not in out
    assert "user-e95848@example.com" in out
    assert counts["email"] == 1


def test_a_postcode_and_an_amount_go():
    out, counts = rp.redact("at 7576 AB, quoted EUR 12.500,00", NAMES)
    assert "7576 AB" not in out and "12.500,00" not in out
    assert counts["postcode"] == 1 and counts["amount"] == 1


def test_a_role_labelled_name_goes_even_when_it_is_not_on_the_list():
    """Mirrors `build_corpus._has_role_labelled_name`, so the guard cannot
    detect something this module leaves behind."""
    text = "Certifier: Johanna Meijer confirmed the result."
    out, counts = rp.redact(text, NAMES)
    assert "Johanna" not in out and "Meijer" not in out
    assert "Certifier:" in out, "the role stays; only the person goes"
    assert counts["name"] >= 2


def test_the_technical_content_survives():
    """The whole point. A redaction that removes the numbers is safe and
    useless."""
    text = ("Uw 0.78 W/(m2K) with Ug 0.50; n50 0.6 1/h; heating demand "
            "15 kWh/(m2a). Contact Hendrika at someone@example.com.")
    out, _ = rp.redact(text, NAMES)
    for keep in ("0.78", "W/(m2K)", "0.50", "n50", "0.6", "15 kWh/(m2a)"):
        assert keep in out, f"{keep!r} was destroyed: {out!r}"


# ── and the guard still judges the result ────────────────────────────────────

def test_the_redacted_output_is_judged_chunk_by_chunk_not_waved_through():
    """The redacted label is deliberately NOT on the refusal list, so the
    per-chunk guard assesses it exactly like Passipedia's. If redaction misses
    something the guard can see, the guard still refuses that chunk — which is
    the backstop, and it only works while the label stays off the list."""
    assert SOURCE not in bc.PROJECT_SCOPED_SOURCES

    dirty = _doc(
        "Certifier: Johanna Meijer, Dorpsstraat 14, mail someone@example.com",
        doc_id="d")
    # Redact with an EMPTY-ish list that misses the role name, to prove the
    # guard is still load-bearing rather than decorative.
    records, refused, _ = bc.chunk_docs([{**dirty, "source": SOURCE,
                                          "text": dirty["text"] * 40}])
    assert not records, "an unredacted chunk under the new label was admitted"
    assert sum(len(v) for v in refused.values()) >= 1


# ── the identifier boundary, which \b got wrong ───────────────────────────────

def test_an_identifier_joined_by_an_underscore_is_still_removed():
    """`\b` does not match inside `hendrika_windows`, because `_` is a word
    character — and doc_ids in this repository are built out of underscores.

    The first version used `\b` in BOTH the redactor and `residual`, so the
    checker shared the blind spot and a measurement over the real corpus
    reported a residual of zero while 258 doc_ids still named the project.
    """
    out, counts = rp.redact("hendrika_windows and dorpsstraat-14", NAMES)
    assert "hendrika" not in out.lower()
    assert "dorpsstraat" not in out.lower()
    assert counts["identifier"] == 2


def test_the_boundary_still_leaves_a_longer_word_alone():
    """The other direction. Over-redaction deletes technical content, so the
    rule is `_` and `-` are boundaries but letters and digits are not.

    `Oldenzaalweg2` was the first case here and it is the wrong one: that IS
    removed, by the street-address pattern (`…weg` followed by a number), which
    is the pattern working rather than the boundary failing.
    """
    out, _ = rp.redact("Dorpsstraatje and Hendrikaans and Oldenzaalers", NAMES)
    assert "Dorpsstraatje" in out
    assert "Hendrikaans" in out
    assert "Oldenzaalers" in out


def test_the_redactor_and_the_checker_use_one_boundary_rule():
    """Asserts they share `_identifier_re`, so they cannot drift apart again —
    which is what made the first residual measurement wrong."""
    import inspect

    for fn in (rp.redact, rp.residual):
        src = inspect.getsource(fn)
        assert "_identifier_re" in src, (
            f"{fn.__name__} builds its own pattern; it can drift from the "
            f"other and a checker that drifts is worse than none")


# ── the tidying, and the collision it can cause ───────────────────────────────

def test_an_identifier_marker_is_tidied_out_of_an_id_and_a_title():
    """In the body the marker is information. In an identifier it is noise:
    `red_[redacted:identifier]_project:email_timeline` was the first output."""
    docs = [_doc("body", title="Hendrika Project: Windows",
                 doc_id="hendrika_project:email_timeline")]
    red, _ = rp.redact_docs(docs, source=SOURCE, doc_id_prefix="red_",
                            names=NAMES)
    assert red[0]["doc_id"] == "red_project:email_timeline"
    assert red[0]["title"] == "Project: Windows"
    assert "redacted" not in red[0]["doc_id"]


def test_the_marker_stays_in_the_body_where_it_is_information():
    docs = [_doc("Built by Hendrika in 2024.")]
    red, _ = rp.redact_docs(docs, source=SOURCE, doc_id_prefix="red_",
                            names=NAMES)
    assert "[redacted:identifier]" in red[0]["text"]


def test_two_documents_that_differ_only_by_a_redacted_name_are_an_error():
    """Tidying can make two ids equal. A collision silently merges two
    documents in any store keyed by doc_id, so it is raised rather than
    suffixed — a suffix would hide that two real documents became one."""
    docs = [_doc("a", doc_id="hendrika_report"),
            _doc("b", doc_id="oldenzaal_report")]
    with pytest.raises(ValueError, match="collapsed two documents"):
        rp.redact_docs(docs, source=SOURCE, doc_id_prefix="red_", names=NAMES)


def test_a_names_file_that_exists_but_names_nothing_is_refused(monkeypatch,
                                                               tmp_path):
    """A file of nothing but comments is not a list, and the caller would
    otherwise get an empty one and fall through to `redact_docs`'s own refusal
    with a message about the wrong thing. Found by sabotage: disabling this
    check turned nothing red."""
    from data.rag import common
    monkeypatch.setattr(common, "RAW", tmp_path)
    d = tmp_path / "p"
    d.mkdir()
    (d / rp.NAMES_FILE).write_text("# only comments\n\n   \n", encoding="utf-8")
    with pytest.raises(rp.MissingNameList, match="names nothing"):
        rp.load_names("p")

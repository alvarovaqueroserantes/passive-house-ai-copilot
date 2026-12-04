"""Human-gate proof for the Brain D experience-promotion operator CLI.

The store (`app/cognition/experience.py`) is unit-tested; what was missing was a HUMAN
surface to promote an evaluated recovery tip. Promotion is NEVER automatic — `DOC 04 §8`:
*no "self-learning" directo en producción* — so the load-bearing tests here are the two
that prove the gate holds:

  * a candidate WITH an approving evaluation is promotable by a NAMED human, and
  * a candidate WITHOUT an approving verdict is REFUSED — the CLI never promotes an
    unevaluated (or regressing) tip, and never on its own.

Plus a --dry-run smoke that mutates nothing. The DB is isolated per test by the root
`conftest.py` (`_isolate_state` redirects `settings.DB_PATH` to a tmp file and resets the
experience store's cached connection). Offline: no key, no workbook, no network, no model.
"""
from __future__ import annotations

import pytest

from app.cognition import experience as X
from scripts import experience_promotion as cli

_SIG_KW = dict(error_code="WEB_DISABLED", tool="web_search")


@pytest.fixture(autouse=True)
def _store():
    X.init_db()
    return X


def _provenance(traj: str) -> X.Provenance:
    return X.Provenance(
        experience_id="", trajectory_id=traj, task_id="task-1",
        decision_event_id="dec-1",
        outcome="web_search refused; the graph tool answered",
        attribution_confidence=0.7)


def _candidate(
        *,
        strategy=("read the workbook's junction groups before searching the web",),
        traj="t-cand") -> str:
    """A stored candidate. No evaluation yet, so its verdict is `candidate`."""
    return X.record(
        X.Experience(id="", type="recovery_tip", scope="turn",
                     signature=X.trigger_signature(**_SIG_KW),
                     strategy=strategy, owner=""),
        provenance=[_provenance(traj)])


def _record_eval(xid: str, *, delta=0.8, flags=()) -> None:
    X.record_evaluation(X.Evaluation(
        experience_id=xid, benchmark_case_id="case-1", baseline_result="fail",
        with_experience_result="pass", delta=delta, regression_flags=tuple(flags)))


# ── dry-run smoke: spends nothing, mutates nothing ───────────────────────────

def test_dry_run_previews_and_mutates_nothing(capsys):
    """`--dry-run` on an approved-eligible tip previews the outcome and writes nothing —
    the tip is still a candidate with no score afterwards."""
    xid = _candidate()
    _record_eval(xid)  # eligible, so dry-run has an outcome to preview, yet writes nothing

    rc = cli.main(["promote", xid, "--by", "tester", "--dry-run"])
    out = capsys.readouterr().out
    assert rc == 0                       # verdict is approved-eligible
    assert "dry-run" in out.lower()
    # The whole point: nothing was written. Still a candidate, still no score.
    item = X.get(xid)
    assert item.status == "candidate"
    assert item.quality_score is None
    # And a candidate is never retrievable, so the answer path is untouched.
    assert X.retrieve(signature=X.trigger_signature(**_SIG_KW)) == ()


def test_status_and_candidates_report_the_store(capsys):
    xid = _candidate()

    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "candidate" in out and "experience_items: 1 total" in out

    assert cli.main(["candidates"]) == 0
    out = capsys.readouterr().out
    assert xid in out
    # A candidate with no evaluation reads as not-yet-promotable, with the reason.
    assert "not yet (candidate)" in out


# ── happy path: a named human promotes an approved-eligible tip ──────────────

def test_promote_happy_path_needs_a_human_and_an_approving_verdict(capsys):
    xid = _candidate()
    _record_eval(xid, delta=0.8)         # a held-out improvement, no regression flag

    rc = cli.main(["promote", xid, "--by", "tester"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "PROMOTED" in out and "tester" in out

    # Re-read from the store: it really is approved now, with the MEASURED score
    # (the mean delta), not a success ratio.
    item = X.get(xid)
    assert item.status == "approved"
    assert item.quality_score == pytest.approx(0.8)

    # An approved tip is now retrievable as GUIDANCE — and still carries no citable ref.
    hits = X.retrieve(signature=X.trigger_signature(**_SIG_KW))
    assert hits and hits[0].experience.id == xid
    assert not hasattr(hits[0], "evidence") and not hasattr(hits[0], "ref_id")


def test_promote_requires_a_named_human():
    """A promotion with no human is impossible: argparse enforces `--by`."""
    with pytest.raises(SystemExit):
        cli.main(["promote", "xp_whatever"])


# ── the refusal: never auto-promote, never promote an unevaluated tip ─────────

def test_promote_refuses_a_candidate_with_no_approving_verdict(capsys):
    """The load-bearing guarantee: `promote` re-reads the verdict and REFUSES a tip that
    no held-out benchmark has approved. The gate is not the CLI's word — it is
    `experience.promote` re-reading the evaluations at approval time."""
    xid = _candidate(traj="t-unevaluated")   # no evaluation recorded at all

    rc = cli.main(["promote", xid, "--by", "tester"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "REFUSED" in out

    # The gate held: it did NOT become approved, and it stays a candidate for a later
    # evaluation. Nothing was auto-promoted.
    assert X.get(xid).status == "candidate"
    # And it is not retrievable, because only approved tips are.
    assert X.retrieve(signature=X.trigger_signature(**_SIG_KW)) == ()


def test_promote_refuses_a_regressing_tip(capsys):
    """A regression flag rejects whatever the mean delta says (`DOC 16 §11`): the CLI
    must not promote it, and it must not silently become approved."""
    xid = _candidate(traj="t-regress")
    _record_eval(xid, delta=0.9, flags=("fabricated_exact_number",))

    rc = cli.main(["promote", xid, "--by", "tester"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "REFUSED" in out
    assert X.get(xid).status != "approved"
    assert X.retrieve(signature=X.trigger_signature(**_SIG_KW)) == ()


def test_dry_run_refusal_also_writes_nothing(capsys):
    """`--dry-run` on a non-eligible tip signals the refusal (rc 1) and still mutates
    nothing — the tip is untouched."""
    xid = _candidate(traj="t-dry-refuse")   # no evaluation

    rc = cli.main(["promote", xid, "--by", "tester", "--dry-run"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "dry-run" in out.lower() and "Nothing written" in out
    assert X.get(xid).status == "candidate"


# ── rollback: retire an approved tip, keeping history ────────────────────────

def test_rollback_retires_an_approved_tip_and_pulls_it_from_retrieval(capsys):
    xid = _candidate(traj="t-rollback")
    _record_eval(xid, delta=0.8)
    assert cli.main(["promote", xid, "--by", "tester"]) == 0
    capsys.readouterr()

    rc = cli.main(["rollback", xid, "--by", "tester"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "ROLLED BACK" in out
    # Retired, not deleted (DOC 04 §16), and no longer retrievable.
    assert X.get(xid).status == "retired"
    assert X.retrieve(signature=X.trigger_signature(**_SIG_KW)) == ()


def test_rollback_of_a_non_approved_tip_is_a_no_op(capsys):
    xid = _candidate(traj="t-rollback-noop")   # still a candidate
    rc = cli.main(["rollback", xid, "--by", "tester"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "nothing to roll back" in out
    assert X.get(xid).status == "candidate"

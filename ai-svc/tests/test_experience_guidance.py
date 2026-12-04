"""Phase D3 — APPROVED recovery-tip GUIDANCE wired into the loop, behind a flag.

This is the ONE step of Brain D that touches ``brain.py``'s live loop, so the
non-hallucination invariant is treated as absolute here: an approved tip may bias tool
selection and recovery, but it NEVER enters an answer, NEVER becomes a value, a unit or
a ref, and NEVER reaches the Evidence Ledger. `DOC 04 §19`'s first gate, from the wiring
side — *an experience cannot satisfy a factual Evidence Contract.*

The five guards below are break-on-purpose: each is paired with the mutation that turns
it red (in its own comment), so a guard that cannot fail is not shipped as one.

  * G-D3.1 — a retrieved tip has no ref and cannot be added to the Ledger.
  * G-D3.2 — ``content_refusals`` blocks a number-smuggling tip at ``record`` time.
  * G-D3.3 — a ``candidate`` (unpromoted) tip is never retrieved/injected.
  * G-D3.4 — one owner's approved tip is never injected for another owner.
  * G-D3.5 — with the flag OFF, no experience read happens and the channel is
    byte-for-byte unchanged.

Offline: no key, no workbook, no network, no model. The full-turn guard runs against the
scripted ``FakeLLM`` from ``test_brain``; production isolation (a fresh per-test DB and a
reset ``cognition.experience._conn``) comes from the root ``conftest._isolate_state``.
"""
from __future__ import annotations

import pytest

from app import brain
from app.cognition import experience as X
from app.settings import settings as S
from tests.test_brain import FakeLLM, _chunk, _run

OWNER, OTHER = "alvaro@example.com", "other@example.com"
GUIDANCE_MARKER = "LEARNED OPERATIONAL GUIDANCE"
WORKBOOK = __file__  # a truthy file_path is all workbook mode needs (see test_brain)


@pytest.fixture(autouse=True)
def _stores():
    """Open the two stores this file drives, on the isolated per-test database.

    ``conftest._isolate_state`` has already pointed ``settings.DB_PATH`` at a fresh tmp
    file and reset every cognition ``_conn`` to ``None``; this just connects them and
    clears the process-global carry so no turn inherits another's evidence.
    """
    from app import conversations as cv

    cv.init_db()
    X.init_db()
    brain.forget_conversation()
    yield
    brain.forget_conversation()


# ── seeding synthetic approved tips (record + evaluate + promote) ────────────

def _prov(trajectory="t1", task="task-1", event="task-1") -> X.Provenance:
    return X.Provenance(
        experience_id="", trajectory_id=trajectory, task_id=task,
        decision_event_id=event, outcome="web_search refused; the graph tool answered",
        attribution_confidence=0.7)


def _tip(**kw) -> X.Experience:
    base = dict(
        id="", type="recovery_tip", scope="turn",
        signature=X.trigger_signature(error_code="WEB_DISABLED", tool="web_search"),
        strategy=("when web_search fails read the workbook junction groups first",),
        anti_pattern=("calling web_search first for a psi question",),
        conditions={"requires_tools": ["inspect_thermal_bridges"]},
        owner=OWNER, created_from_version="tools:abc123")
    base.update(kw)
    return X.Experience(**base)


def _record(**kw) -> str:
    return X.record(_tip(**kw), provenance=[_prov()])


def _seed_approved(**kw) -> str:
    """Record a candidate, evaluate it with a positive delta, promote it to approved."""
    xid = _record(**kw)
    X.record_evaluation(X.Evaluation(
        experience_id=xid, benchmark_case_id="case-1", baseline_result="fail",
        with_experience_result="pass", delta=0.8, regression_flags=()))
    status, why = X.promote(xid)
    assert status == "approved", why
    return xid


def _ctx(owner: str = OWNER, **kw) -> dict:
    base = {"file_path": WORKBOOK, "conversation_id": "c1", "owner": owner}
    base.update(kw)
    return base


def _system_text(messages: list[dict]) -> str:
    return "\n".join(m["content"] for m in messages if m.get("role") == "system")


# ── G-D3.1: a tip biases the loop but mints no evidence at all ───────────────

def test_gd31_guidance_on_injects_a_tip_but_adds_no_ref_to_the_ledger(monkeypatch):
    """The sibling of *the one recall path mints no evidence at all*: with guidance ON,
    the approved tip reaches the SYSTEM channel and yet the turn's Evidence Ledger
    contains ZERO experience refs — because a ``Retrieved`` carries none to add.

    RED WHEN: ``_experience_guidance_note`` is wired to publish the tip through
    ``ledger.add`` / a ``*_ref`` minter instead of the system channel — then
    ``done["ledger"]`` is non-empty and this fails. (Verified by hand: appending a
    ``computed_ref`` for the tip turns ``done["ledger"] == []`` red.)
    """
    monkeypatch.setattr(S, "EXPERIENCE_GUIDANCE", True)
    _seed_approved()

    llm = FakeLLM([[_chunk(content="I will proceed with the workbook junction groups.")]])
    monkeypatch.setattr(brain, "_client", lambda provider: llm)
    events = _run([{"role": "user", "content": "how should I handle the thermal bridges?"}],
                  _ctx())

    done = events[-1]
    assert done["type"] == "done"

    # The tip WAS injected into the system channel — otherwise the ledger assertion
    # below would prove nothing.
    first_request = _system_text(llm.calls[0]["messages"])
    assert GUIDANCE_MARKER in first_request
    assert "junction groups first" in first_request

    # ...and it minted NOTHING citable: no ledger rows, no experience lane, no
    # unresolved citation left behind by the guidance.
    assert done["ledger"] == []
    assert done["lanes"] == {}
    assert done["usage"]["unresolved_citations"] == 0
    assert done["usage"]["citation_value_mismatches"] == 0
    # The guidance text is never echoed into the answer as a claim.
    answer = "".join(e["text"] for e in events if e["type"] == "text")
    assert GUIDANCE_MARKER not in answer


# ── G-D3.2: a number with a unit is refused at record, so no tip can carry one ─

def test_gd32_content_refusals_blocks_a_number_smuggling_tip_at_record():
    """The invariant's cheapest defence: a quantity with a unit — a claim about a
    building — cannot even be STORED as a tip, so guidance can never carry a number.

    RED WHEN: the strategy is content-free — then ``record`` does not raise and the
    ``pytest.raises`` block fails. The paired ``clean`` record below is the green half,
    proving it is the number-with-a-unit that is refused, not the tip.
    """
    smuggler = _tip(strategy=("push the wall U-value to 0.45 W/(m²K) before measuring",))
    with pytest.raises(X.ExperienceError) as excinfo:
        X.record(smuggler, provenance=[_prov()])
    assert "phpp_value_or_bodye_limit_or_specification" in str(excinfo.value)

    # The same tip WITHOUT the quantity records cleanly.
    X.record(_tip(strategy=("read the workbook junction groups before any web search",)),
             provenance=[_prov()])


# ── G-D3.3: only approved tips are ever injected ────────────────────────────

def test_gd33_a_candidate_tip_is_never_injected_only_approved(monkeypatch):
    """A candidate has passed no held-out benchmark; injecting one would be the
    *self-learning directo en producción* `DOC 04 §8` forbids. ``retrieve`` is
    ``approved``-only, so a candidate never reaches the guidance note.

    RED WHEN: ``experience.RETRIEVABLE`` is widened to include ``"candidate"`` (or the
    note is built from ``experience.get``/``skills_for`` instead of ``retrieve``) — then
    the CANDIDATE line appears and this fails.
    """
    monkeypatch.setattr(S, "EXPERIENCE_GUIDANCE", True)
    _seed_approved(strategy=("APPROVED read the junction groups first",))
    # A second tip left as candidate: recorded, evaluated with nothing, never promoted.
    _record(strategy=("CANDIDATE do not inject this unproven tip",),
            signature=X.trigger_signature(tool="find_levers"))

    ctx = _ctx()
    note = brain._experience_guidance_note(ctx, brain._tools_for(ctx))
    assert "APPROVED read the junction groups first" in note
    assert "CANDIDATE" not in note


# ── G-D3.4: owner isolation ─────────────────────────────────────────────────

def test_gd34_one_owners_approved_tip_is_never_injected_for_another(monkeypatch):
    """`DOC 04 §19`'s fifth gate from the read side: an owner-scoped experience never
    escapes to another owner's turn.

    RED WHEN: the ``owner=`` argument is dropped from the ``retrieve`` call in
    ``_experience_guidance_note`` — then the other owner's turn sees OWNER's tip and the
    first assertion fails. The own-owner assertion is the green half: it proves the tip
    exists and that only the scope filter excluded it.
    """
    monkeypatch.setattr(S, "EXPERIENCE_GUIDANCE", True)
    _seed_approved(owner=OWNER,
                   strategy=("owner-scoped read the junction groups first",))

    other_ctx = _ctx(owner=OTHER)
    other_note = brain._experience_guidance_note(other_ctx, brain._tools_for(other_ctx))
    assert "owner-scoped read the junction groups first" not in other_note

    own_ctx = _ctx(owner=OWNER)
    own_note = brain._experience_guidance_note(own_ctx, brain._tools_for(own_ctx))
    assert "owner-scoped read the junction groups first" in own_note


# ── G-D3.5: flag OFF reads nothing and changes nothing ──────────────────────

def test_gd35_flag_off_reads_no_experience_and_leaves_the_channel_byte_identical(monkeypatch):
    """Flag OFF ⇒ no experience read, and the route-note/system channel is byte-for-byte
    what it was before this feature existed.

    Proven two ways at once: a spy shows ``retrieve`` is never called with the flag off,
    and the flag-on channel MINUS its single guidance message is byte-for-byte equal to
    the flag-off channel.

    RED WHEN: the flag guard is removed from ``_experience_guidance_note`` (so it reads
    the store regardless) — then ``calls == []`` fails; or the note is appended
    unconditionally — then ``on_without_guidance == off`` fails.
    """
    calls: list[tuple] = []
    real_retrieve = X.retrieve

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return real_retrieve(*args, **kwargs)

    monkeypatch.setattr(X, "retrieve", spy)
    _seed_approved(strategy=("this approved tip would be injected only when ON",))

    history = [{"role": "user", "content": "how should I handle the thermal bridges?"}]
    ctx = _ctx()
    tools = brain._tools_for(ctx)

    # Flag OFF: the helper reads nothing and contributes nothing.
    monkeypatch.setattr(S, "EXPERIENCE_GUIDANCE", False)
    assert brain._experience_guidance_note(ctx, tools) == ""
    off = brain._opening_messages(history, ctx, tools)
    assert calls == [], "experience must not be read when the flag is off"
    assert all(GUIDANCE_MARKER not in m["content"] for m in off)

    # Flag ON: now it reads, and adds exactly one guidance system message.
    monkeypatch.setattr(S, "EXPERIENCE_GUIDANCE", True)
    on = brain._opening_messages(history, ctx, tools)
    assert len(calls) >= 1, "experience must be read when the flag is on"
    guidance = [m for m in on if GUIDANCE_MARKER in m["content"]]
    assert len(guidance) == 1

    # Byte-for-byte: strip the single guidance message and the ON channel IS the OFF
    # channel. The approved tip that WOULD be injected when on changes nothing when off.
    on_without_guidance = [m for m in on if GUIDANCE_MARKER not in m["content"]]
    assert on_without_guidance == off


# ── the wiring is cognition, not the decision contract ──────────────────────

def test_brain_does_not_import_decision_models():
    """`DOC 04`'s reachability rule: ``brain.py`` may import ``cognition`` (this phase
    imports ``cognition.experience``) but MUST NOT import ``decision_models`` — the
    decision contract stays out of the answer path.
    """
    import ast
    import pathlib

    source = pathlib.Path(brain.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert not any("decision_models" in name for name in imported), imported

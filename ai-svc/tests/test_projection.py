"""`DOC 18 §24` criterion 10: *sensitive-state projector probado*.

WHY THIS FILE IS SEPARATE FROM THE POLICY TESTS

The projector is the only part of the decision layer that is a **security boundary**
rather than a routing decision. `DOC 18 §19` puts secrets, credentials and PII on the
wrong side of it, and `§14` makes it the thing that decides what an external provider
is shown. A leak here does not produce a worse answer; it produces a disclosure, and
the platform would report success.

WHAT WOULD MAKE THESE TESTS WORTHLESS

Two things, and both have happened in this programme already. A guard that cannot
fail — so every refusal below is also asserted from the other side, with a state that
must be allowed through. And a guard with a hidden vocabulary — so nothing here
enumerates policies by name: `POLICIES` is walked whole, and a twelfth policy that
forgets its projection is caught by the same loop that checks the eleven before it.
"""
from __future__ import annotations

import pathlib

import pytest

from app.decision_models import (NEVER_DROP, POLICIES, ContextCandidate,
                                 DecisionError, ProjectionRefused,
                                 RuleDecisionModel, droppable, never_dropped,
                                 policy, project, projection_hash)
from app.decision_models import projection as pj

#: One realistic, fully populated state per policy. Deliberately **wider** than any
#: policy requires: it carries the owner, a workbook payload and a conversation, so
#: that "the projection dropped them" is a statement about the projector rather than
#: about the fixture being tidy.
def _full_state(rule) -> dict:
    """One realistic state per policy.

    **Every policy's required features must appear in `supplied` below.** They are
    not, automatically: J4 added `evidence.semantic_support` and the two
    parametrised tests here picked it up and passed **vacuously** — the projection
    was `{}`, so `set({}) <= set(required)` held and the rule answered the same
    nothing twice. `test_the_fixture_supplies_every_policys_features` is the guard
    on the guard, because a parametrised test that silently covers a new case with
    no data is worse than one that does not cover it at all.
    """
    state = {
        # the noise every projection must remove
        "owner": "client@example.com",
        "workbook_values": {"Heizwärmebedarf": 14.7, "Jahresheizung!C18": 2200.0},
        "conversation_text": "the whole transcript, which nothing here needs",
        "subject": "window-type-A",
        "object_value": 0.78,
    }
    supplied = {
        "has_workbook": True, "intent_signals": {"optimisation": False},
        "question": "how much heating demand", "requirement": None, "warm": False,
        "operator": "READ_CELL", "admitted_lanes": ("file_graph",),
        "round_kind": "answer", "tool": "read_cell", "obligation": "file_graph",
        "has_visual_reference": False, "asks_about_a_decision": False,
        "passage_id": "chunk-412", "score": 3.2, "score_kind": "rerank",
        "passage_text": "Der Heizwärmebedarf darf 15 nicht überschreiten.",
        "source_class": "manufacturer_primary", "content_state": "snippet",
        "question_class": "SPECIFICATION", "retrieved_at": 1.0e9,
        "source_title": "Datenblatt",
        "same_scope": True, "subject_ambiguous": False,
        "same_authority_class": False, "both_numeric": True,
        "has_failure": True, "recovered_by_a_different_tool": True,
        "error_code": "WEB_DISABLED", "steps": 4,
        "source": "memories", "fitted_budget": True,
        "candidate_text": "the client prefers triple glazing on the north facade",
        "claim_text": "the standard requires continuous insulation",
        "evidence_label": "BODYE criteria, thermal bridge free design",
        "evidence_ref": "a1b2c3d4e5f", "passed_system_zero": True,
        "objective": "find a certified window with a better U-value",
        "repeated_call": False, "seconds_left": 600.0,
        "expensive_calls_left": 3, "contradictions": 0,
        "primary_sources": 2, "sources_seen": 4,
        "tool": "read_file", "deterministic_class": "read_only",
    }
    state.update({k: v for k, v in supplied.items() if k in rule.required_features})
    return state


# ── the whitelist ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("rule", POLICIES, ids=lambda r: r.decision_id)
def test_a_projection_carries_only_what_its_policy_declares(rule):
    """`DOC 18 §14`: *construye sólo la información relevante*. Only.

    The fixture hands every policy a state containing the owner, a workbook payload
    and a transcript. None of the twelve declares them, so none of the twelve may
    see them — and that is a stronger statement than `forbidden_features`, which
    only names what somebody thought to forbid.
    """
    projected = project(rule, _full_state(rule))
    assert set(projected) <= set(rule.required_features)
    for leaked in ("owner", "workbook_values", "conversation_text"):
        assert leaked not in projected


@pytest.mark.parametrize("rule", POLICIES, ids=lambda r: r.decision_id)
def test_every_rule_answers_identically_from_the_projection(rule):
    """The property that makes the whitelist safe instead of merely tidy.

    If a rule read something its policy does not declare, the projection would
    starve it and this would raise or answer differently. Run over every policy, it
    is the check that keeps `required_features` honest as the code moves.
    """
    from app.decision_models.schemas import (BooleanQuestion, ChoiceQuestion,
                                             ScoreQuestion)

    state = _full_state(rule)
    if rule.decision_id in ("operator.choice", "turn.intent_signals"):
        pytest.skip("needs a live requirement / the intent classifier's own state; "
                    "covered exhaustively in tests/test_decision_models.py")
    if rule.question_type == "choice":
        question = ChoiceQuestion(rule.decision_id, rule.allowed_options)
    elif rule.question_type == "boolean":
        prompt = "worth it" if rule.decision_id != "tool.shortlist" else "candidate"
        question = BooleanQuestion(rule.decision_id, prompt)
    else:  # pragma: no cover - no score policy exists yet
        question = ScoreQuestion(rule.decision_id, "x", rule.scale or (0.0, 1.0))

    model = RuleDecisionModel()
    from_projection = model.answer_one(question, project(rule, state), {})
    from_full = model.answer_one(question, state, {})
    assert from_projection[0] == from_full[0], (
        f"{rule.decision_id} answers differently once the state is projected, so it "
        "reads a feature its policy does not declare")


def test_the_projection_is_smaller_than_the_state_it_came_from():
    """A guard that cannot fail is not a guard: this one must see a real reduction."""
    rule = policy("temporal.contradiction_cause")
    state = _full_state(rule)
    assert len(project(rule, state)) < len(state)
    import json
    assert pj.projected_chars(rule, state) < len(
        json.dumps(state, default=str, sort_keys=True))


def test_the_largest_projection_is_measured_rather_than_capped():
    """`DOC 18 §19`'s *workbook payloads completos*, without an invented number.

    There is no message-length limit in this repository to derive a cap from, so the
    projector measures instead. The number below was measured, not chosen; a payload
    arriving inside a declared feature moves it and this goes red, which is what a
    cap would have done without anybody having to guess one.
    """
    sizes = {r.decision_id: pj.projected_chars(r, _full_state(r)) for r in POLICIES}
    worst = max(sizes.values())
    # 198, `supervisor.intervention`, measured 2026-09-23 over the fixture above.
    # 163 at J3 (`research.deep_read`), 182 at J4 (`evidence.semantic_support`), and
    # each move was looked at rather than raised reflexively — which is the whole
    # point of measuring instead of capping.
    #
    # J5's is seven scalars plus an objective, and it is `DOC 11 §2`'s observation
    # unchanged: that contract gave the supervisor seven items and no transcript
    # long before `DOC 18 §14` asked for a projector, so there was nothing to strip.
    # Bounded by construction too — `supervisor._shadow_intervention` truncates the
    # objective at 200 characters, so this number cannot grow with a long one.
    assert worst == 198, (
        f"the largest projection is now {worst} characters, was 198 ({sizes}). "
        "Decision state is meant to be features, not payloads — if a workbook or a "
        "transcript found its way into a declared feature this is where it shows.")


def test_a_unix_timestamp_is_not_read_as_a_phone_number():
    """The false positive that made the first projector refuse research triage.

    `content_refusals`' phone detector matches nine to fourteen digits, and
    `retrieved_at=1_000_000_000.0` is ten. Stringifying every value fed it that, so
    `research.deep_read` — the one policy carrying a timestamp — refused every
    decision while eleven others passed, which reads like a policy bug and is not.
    """
    from app.cognition.experience import content_refusals

    assert content_refusals(["1000000000.0"]) == ("client_pii",), (
        "the detector no longer fires on a bare timestamp, so this test now passes "
        "for the wrong reason and the projector's string-only scan is untested")
    rule = policy("research.deep_read")
    state = _full_state(rule)
    state["retrieved_at"] = 1_000_000_000.0
    assert project(rule, state)["retrieved_at"] == 1_000_000_000.0

    # And a phone number a person actually typed is still caught.
    state["source_title"] = "call +34 600 123 456 for the datasheet"
    with pytest.raises(ProjectionRefused):
        project(rule, state)


# ── the value-level scan, which is criterion 10 ─────────────────────────────


def test_a_credential_inside_a_declared_feature_refuses_the_decision():
    """The case no name-keyed list can see, and the reason `§24` asks for a test.

    `candidate_text` is declared, required and legitimate. It is also a user's own
    memory block, so it can contain anything they typed.
    """
    rule = policy("context.keep_class")
    state = _full_state(rule)
    # A ZERO-ENTROPY placeholder on purpose. A realistic-looking key in a test
    # fixture is a key the repository's own gitleaks gate may flag, and a secret
    # scan that cries wolf on its own test data is a scan somebody starts ignoring.
    # The detector's `api_key=` branch is what fires, and that is what is under test.
    state["candidate_text"] = "remember the api_key= xxxxxxxxxxxx for the portal"
    with pytest.raises(ProjectionRefused) as excinfo:
        project(rule, state)
    assert "credential" in str(excinfo.value)


def test_client_pii_inside_a_declared_feature_refuses_too():
    rule = policy("context.keep_class")
    state = _full_state(rule)
    state["candidate_text"] = "the client is reachable at anna@example.com"
    with pytest.raises(ProjectionRefused):
        project(rule, state)


def test_the_scan_reaches_inside_nested_values():
    """`{"ctx": {"note": "…"}}` is a state a caller can build, and a top-level scan
    would read the dict's repr and miss nothing — but a scan over `.values()` only
    would. Nesting is asserted so the traversal is not accidentally shallow."""
    rule = policy("turn.route")
    state = _full_state(rule)
    state["intent_signals"] = {"nested": {"deeper": ["anna@example.com"]}}
    with pytest.raises(ProjectionRefused):
        project(rule, state)


def test_an_ordinary_state_is_not_refused():
    """The other side of every refusal above. Without this, all of them could pass
    by refusing everything, which is the failure species this programme has hit
    seven times."""
    for rule in POLICIES:
        assert isinstance(project(rule, _full_state(rule)), dict)


def test_a_phpp_quantity_is_not_treated_as_a_privacy_hazard():
    """`content_refusals` reports eight classes and `§19` names two of them.

    Selecting by name matters: a passage that says *15 kWh/m²a* trips the quantity
    detector, and refusing it would break retrieval filtering while looking careful.
    """
    rule = policy("retrieval.passage_support")
    state = _full_state(rule)
    state["passage_text"] = "The limit is 15 kWh/m²a and the load 10 W/m²."
    assert "passage_text" in project(rule, state)
    from app.cognition.experience import content_refusals
    assert "phpp_value_or_bodye_limit_or_specification" in content_refusals(
        [state["passage_text"]]), "the detector must still fire; it is the SELECTION "\
        "that excludes it, and if it stopped firing this test would pass vacuously"


def test_the_detectors_have_one_home():
    """No second copy of the regexes. A duplicate drifts on the first fix."""
    import ast
    import pathlib

    src = pathlib.Path(pj.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    calls = {n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert "compile" not in calls, (
        "projection.py compiles its own pattern; `cognition.experience` already owns "
        "these detectors and two copies of one hazard drift apart")


# ── the audit hash ──────────────────────────────────────────────────────────


def test_the_hash_is_of_the_projection_and_not_of_the_raw_state():
    """`DOC 18 §14`: *el hash del estado proyectado se persiste para auditoría*.

    Two turns that differ only in something the projector removed showed the model
    the same thing, and an audit hash that says otherwise is worse than none.
    """
    rule = policy("temporal.contradiction_cause")
    a, b = _full_state(rule), _full_state(rule)
    b["conversation_text"] = "a completely different conversation"
    b["owner"] = "someone-else@example.com"
    assert projection_hash(rule, a) == projection_hash(rule, b)

    c = _full_state(rule)
    c["both_numeric"] = not c["both_numeric"]
    assert projection_hash(rule, c) != projection_hash(rule, a), (
        "a change the model DID see must change the hash, or it identifies nothing")


def test_the_batch_carries_one_projection_hash_per_decision():
    """A batch can mix policies, and `DOC 18 §15` encourages exactly that."""
    from app.decision_models.schemas import BooleanQuestion, ChoiceQuestion

    rule_a, rule_b = policy("temporal.contradiction_cause"), policy("model.tier")
    # Only the declared features: `_check_projection`'s blacklist runs on the RAW
    # state and is meant to fail loudly when a caller passes something a policy
    # forbids, so a batch cannot be handed the deliberately-wide fixture. That is
    # the two layers doing different jobs, and it is worth one comment: the
    # blacklist names the caller's mistake, the whitelist contains it.
    state = {f: _full_state(rule_a)[f] for f in rule_a.required_features}
    state.update({f: _full_state(rule_b)[f] for f in rule_b.required_features})
    batch = RuleDecisionModel().evaluate(state, [
        ChoiceQuestion("temporal.contradiction_cause", rule_a.allowed_options),
        ChoiceQuestion("model.tier", rule_b.allowed_options)])
    hashes = batch.usage["projection_hashes"]
    assert set(hashes) == {"temporal.contradiction_cause", "model.tier"}
    assert hashes["temporal.contradiction_cause"] != hashes["model.tier"], (
        "two policies projecting the same raw state must not share an audit hash")


def test_the_shadow_persists_the_projected_hash(monkeypatch):
    """The column is only worth having if it holds the projected hash.

    ASSERTED ON THE STORED ROW, not on the source. The first version read
    `inspect.getsource(shadow_turn)` and required the words `projection_hash` — and
    it **survived** a mutation that put the raw hash back, because the function's
    import line still contained the word. That is the ninth source-text detector of
    this programme; the row is the only thing that is actually true.
    """
    from app.decision_models import shadow
    from app.decision_models.schemas import ChoiceQuestion, state_hash

    shadow.init_db()
    rule = policy("model.tier")
    state = {**{f: _full_state(rule)[f] for f in rule.required_features},
             "ignored_by_the_policy": "a transcript nobody projected"}
    monkeypatch.setattr(shadow, "available", lambda: (True, ""), raising=False)
    monkeypatch.setattr("app.decision_models.jev_adapter.available",
                        lambda: (True, ""))
    monkeypatch.setattr(shadow, "_sampled", lambda turn_id: True)

    shadow.shadow_turn(turn_id="t-proj",
                       questions=[ChoiceQuestion("model.tier", rule.allowed_options)],
                       state=state)
    rows = [r for r in shadow.disagreements("model.tier", limit=50)
            if r["turn_id"] == "t-proj"] or list(
                shadow._connect().execute(
                    "SELECT state_hash FROM decision_shadow WHERE turn_id='t-proj'"))
    assert rows, "the shadow recorded nothing, so this asserts about no row at all"
    stored = rows[0]["state_hash"]
    assert stored == projection_hash(rule, state)
    assert stored != state_hash(state), (
        "the raw-state hash is back in the shadow; `DOC 18 §14` asks for the "
        "projected one and the difference is the whole audit claim")


# ── `DOC 18 §7.13`'s never-drop list ────────────────────────────────────────


def test_context_selection_cannot_be_asked_about_a_never_drop_item():
    """System 0 owns the list, so the question never reaches the model.

    This is `DOC 18 §3` — *System 0 siempre gana* — made structural rather than
    advisory: there is no `must_keep` option to get wrong.
    """
    assert "must_keep" not in policy("context.keep_class").allowed_options
    items = [ContextCandidate("working", "an ordinary note"),
             ContextCandidate("working", "EvidenceRef ev-7", "cited_evidence_ref"),
             ContextCandidate("working", "owner scope", "security_owner_context")]
    assert len(droppable(items)) == 1
    assert len(never_dropped(items)) == 2


def test_the_never_drop_list_is_the_documents_five():
    assert len(NEVER_DROP) == 5
    assert "cited_evidence_ref" in NEVER_DROP


def test_an_unrecognised_never_drop_kind_is_refused_rather_than_ignored():
    """Treating an unknown kind as ordinary content is the one failure that makes
    the whole list unfalsifiable."""
    with pytest.raises(DecisionError):
        ContextCandidate("working", "text", "probably_important")


def test_untrusted_features_are_named_where_document_text_enters():
    """`DOC 18 §19`: *state procedente de web/documentos continúa framed/untrusted*."""
    assert pj.untrusted_in(policy("retrieval.passage_support")) == ("passage_text",)
    assert pj.untrusted_in(policy("research.deep_read")) == ("source_title",)
    assert pj.untrusted_in(policy("turn.route")) == ()
    assert pj.untrusted_in(policy("evidence.semantic_support")) == ("evidence_label",), (
        "a corpus ref's label IS a document's heading; `claim_text` is the "
        "platform's own output and is deliberately not on the list")


def test_no_name_on_the_untrusted_list_is_inert():
    """A safety list nothing can match looks like protection and is not.

    The first version carried `source_snippet`, which belongs to no policy, so
    `untrusted_in` could never return it and nobody would have noticed. Same species
    as the row-id prefix in `test_handoff_counts.py`: a vocabulary that quietly
    covers less than it claims.
    """
    declared = {f for rule in POLICIES for f in rule.required_features}
    orphans = pj.UNTRUSTED_FEATURES - declared
    assert orphans == set(), (
        f"{sorted(orphans)} are on the untrusted list and are no policy's feature, "
        "so nothing can ever be framed by them")


def test_the_provider_receives_the_projection_and_not_the_state():
    """The boundary where it actually matters: what leaves the machine.

    `JevDecisionModel.answer_one` passes its `state` argument straight to
    `system_one`, and `BaseDecisionModel.evaluate` hands it the **projection**. So
    the whitelist is enforced at the wire rather than described in a docstring, and
    that is the sentence `DOC 18 §19` is really about.
    """
    pytest.importorskip("typesafe_sdk")
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from test_jev_adapter import _Client, _response

    from app.decision_models.jev_adapter import JevDecisionModel
    from app.decision_models.schemas import ChoiceQuestion

    rule = policy("turn.route")
    state = {f: _full_state(rule)[f] for f in rule.required_features}
    state["a_whole_transcript"] = "everything the user has ever typed"

    client = _Client(_response())
    JevDecisionModel(model="jev-1.13.0", client=client).evaluate(
        state, [ChoiceQuestion("turn.route", rule.allowed_options)])

    sent = client.calls[0]["state"]
    assert set(sent) == set(rule.required_features)
    assert "a_whole_transcript" not in sent, (
        "the raw state reached the provider; the projection is the only thing that "
        "may, and this is the assertion that says so at the egress")



def test_a_high_precision_number_trips_the_shared_pii_detector():
    """The measured limit of reusing `content_refusals`, pinned as a unit.

    Measured over the tracked corpus on 2026-09-23:

        chunks=5998  would_refuse=805 (13.4%)
        email only=19 · phone only=737 · both=47

    **737 of the 805 are not phone numbers.** `_PHONE` matches any run of nine to
    fourteen digits, and a PHPP figure like `3.91566265060241` or a tabular id like
    `019967601576382273` is exactly that. It is the Unix-timestamp false positive
    again, at corpus scale.

    Nothing refuses anything today, because J3 did not wire a call site into
    `rag.search` — row J3-2 says so. This exists so the phase that *does* wire it
    starts from the number rather than discovering it in production, where the
    symptom would be a privacy guard appearing to work while filtering out an eighth
    of the corpus.

    The detector is **not** loosened here. `_PHONE` is `cognition.experience`'s, and
    `DOC 04 §3` excludes PHPP values from Brain D — a bare high-precision float with
    no unit escapes `_QUANTITY`, so `_PHONE` is currently the thing that stops it.
    Relaxing it is F8's decision with F8's tests, not a side effect of J3.

    Reproduce:
        cd ai-svc && .venv/bin/python -c "import json,pathlib,sys; \\
          sys.path.insert(0,'.'); from app.cognition.experience import content_refusals; \\
          print(sum(bool(set(content_refusals([json.loads(l).get('text','')])) & \\
          {'credential','client_pii'}) for l in \\
          pathlib.Path('../data/knowledge/chunks.jsonl').open(encoding='utf-8')))"
    """
    from app.cognition.experience import content_refusals

    assert "client_pii" in content_refusals(["the value is 3.91566265060241"]), (
        "the shared detector stopped reading a high-precision float as PII, which "
        "would be good news — but the 13.4 % measured above and the note in "
        "`docs/HANDOFF.md` are then both stale and must be re-measured")
    assert "client_pii" in content_refusals(["contact anna@example.com"]), (
        "and it must still catch the thing it is for")


def test_the_fixture_supplies_every_policys_features():
    """The guard on the guard above. See `_full_state`'s docstring.

    Without this, adding a policy silently widens two parametrised tests into two
    more passes over an empty projection — the *guard that cannot fail*, arriving
    by accident rather than by design, which is the harder version to notice.
    """
    starved = {rule.decision_id: sorted(set(rule.required_features)
                                        - set(_full_state(rule)))
               for rule in POLICIES
               if set(rule.required_features) - set(_full_state(rule))}
    assert starved == {}, (
        f"{starved} — these policies are parametrised into the tests above and "
        "projected to nothing, so both pass without exercising anything")

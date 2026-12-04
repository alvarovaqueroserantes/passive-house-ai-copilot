"""Request-boundary dependencies for ``app.main``: who is asking, and the
refusals that must not tell them anything they did not already know.

``main.py`` is the one module every route lives in, and the two things every
route does — establish the caller, and refuse a thing that is not theirs — were
written out longhand at each site. That is what this module collects. Nothing
here decides anything new: each constructor returns the exception its call site
raises today, message copied character for character.

**Why the wordings are not normalised here.** The property this repository
asserts about these refusals is stated at :func:`require_own_conversation` and
in ``tests/test_owner_scoping.py``: *404 and never 403 — "it is not yours" and
"it does not exist" must be indistinguishable from outside, or the id space
itself leaks.* Today they are distinguishable, not by status but by prose.
Measured, on a live request each, for one absent id:

    File '00000000000000000000000000000000' not found            /upload-progress
    file 00000000000000000000000000000000 not found              /download
    file '000…000' not found — upload it first via /files/upload  /briefing

Three routes, three spellings of one fact, so a prober told "no" three times
learns which route said it. No test asserted on any of these strings, so the
gate proved the status and nothing whatever about the text — which means
normalising them is a user-visible change with no automated witness, and it
must be taken deliberately, as its own commit, not smuggled inside a move.

So this unit does the half that has to come first: it puts every divergence in
ONE table, in ONE file, and ``tests/test_404_messages.py`` pins each one against
a live request. To normalise afterwards is then a one-line edit with a test that
says out loud what changed.
"""
from __future__ import annotations

from fastapi import HTTPException, Request

from . import conversations, identity, phpp_projects
from .settings import settings


# ── who is asking ─────────────────────────────────────────────────────────────

def current_owner(request: Request) -> str:
    """The caller, as a declared dependency rather than a line in 26 handlers.

    Nothing here decides anything ``identity.owner_of`` did not already decide,
    and the move is safe for a reason worth writing down rather than assuming:
    ``owner_of`` contains **zero ``raise`` statements** and wraps its header read
    in ``try/except Exception``, so hoisting it from the body to the signature
    cannot change which error a caller sees. That is what makes it order-neutral
    where the ``require_*`` helpers below are not — see their note.

    Settings are read at REQUEST time, never captured at import: the suite
    monkeypatches ``OWNER_HEADER`` per test and a captured value would ignore it.
    ``owner_of`` already does this; the dependency must not undo it by caching.
    """
    return identity.owner_of(request)


# ── authorisation ─────────────────────────────────────────────────────────────
#
# These four are the checks that RAISE, and that is why they are declared here
# but still CALLED from the handler bodies rather than wired up as
# ``Depends(...)``. Measured on this tree, fastapi 0.141.1 / starlette 1.6.0:
# ``solve_dependencies`` resolves every dependency — route-level and
# parameter-level alike — BEFORE it validates the endpoint's own params and
# body. So a request that is both unauthorised AND malformed is answered by
# whichever check runs first, and today the malformed half wins:
#
#     POST /conversations/{cid}/snapshots  {} as a stranger        -> 422
#     POST /conversations/{cid}/feedback   {"value":"sideways"}    -> 422
#     PUT  /memory/{scope}                 {} as a stranger        -> 422
#     POST /ops/backup/run                 {} as a non-admin       -> 403? no: 422
#     GET  /telemetry/errors?hours=9999    as a non-admin          -> 422
#
# Turning any of those into a ``Depends`` flips the answer to 404/403. That may
# well be the better behaviour — it is certainly the more usual ordering — but it
# is a USER-VISIBLE change, and this is a behaviour-preserving refactor. The
# proof of it is `_LEGACY_PROJECT_GUARD`, which already IS a route-level
# ``Depends``: ``PATCH /projects/{pid}`` with an invalid body answers 404, not
# 422, while every inline sibling answers 422. Same shape, opposite order,
# measured.
#
# So the helpers move here — one place, testable, no longer eight copies of a
# call convention — and the call sites keep the order they have. Converting them
# is its own change, and it needs its own test.


def require_admin(request: Request) -> str:
    """The caller, once established as an operator. 403 otherwise.

    Platform-wide operational data is a ROLE, not a reward for authenticating.
    In single-owner mode the sole user is the operator; in multi-user mode
    ``PLATFORM_ADMIN_OWNERS`` names them and an empty allowlist means nobody.
    """
    who = identity.owner_of(request)
    if not identity.is_admin(who):
        if identity.header_configured() and not (getattr(settings, "ADMIN_OWNERS", ()) or ()):
            # The empty allowlist is the SAFE default and stays. What was wrong is
            # that it was silent: on cutover day the person who owns the machine
            # gets a 403 on his own telemetry with nothing to act on.
            raise HTTPException(
                403, "no operator is configured: PLATFORM_ADMIN_OWNERS is empty, so "
                     "nobody may see platform-wide operations data. Set it to the "
                     "operator's identity-header address.")
        raise HTTPException(
            403, "platform-wide operations data is limited to PLATFORM_ADMIN_OWNERS")
    return who


def require_single_owner_mode(request: Request) -> None:
    """Refuse a route that has no owner model, once the platform has owners.

    These eight ``/projects`` routes are the PRE-REBUILD studio's saved designs
    (``app/projects.py``, table ``projects`` — not ``projects_phpp``, which is
    the answers platform's and is owner-scoped). The table has **no owner
    column**, so there is nothing to scope on, and on 2026-08-24 a second
    authenticated owner listed and DELETED another owner's project:

        LIST as B:   200 ['alvaro-private', 'Untitled project']
        DELETE as B: 200 {"deleted":"63349840d758"}

    Nothing under ``web/src`` calls them. Two honest answers exist: give
    ``projects`` an owner column (``app/projects.py``, not this unit's file), or
    close the routes where they cannot be answered safely. This is the second:
    on a laptop — one person, no header — they behave exactly as they always
    have and nothing is lost; the moment a header names people they are 404,
    because a route that cannot say whose data it is holding must not hand it
    over. Deleting them outright would have been the third answer and loses the
    laptop's own history for no gain.

    This one IS wired as a route-level ``Depends`` (``_LEGACY_PROJECT_GUARD``)
    and always has been, which is why ``PATCH /projects/{pid}`` answers 404 on a
    body its siblings answer 422 on. See the note above.
    """
    if identity.header_configured():
        raise HTTPException(
            404,
            "the legacy /projects routes have no owner model and are served only "
            "in single-owner mode; the answers platform's projects are "
            "/phpp-projects")


def require_own_conversation(cid: str, request: Request) -> str:
    """The caller, once this conversation is established as theirs. 404 otherwise.

    ``conversations.exists`` answers "is there a row", which is not the question
    a route needs to ask: on 2026-08-24 the snapshot, ledger and feedback routes
    asked it and served or wrote to anybody's thread. 404 rather than 403 for the
    reason ``DELETE /files/{id}`` gives: a 403 confirms the id names something,
    which is exactly what an id-space probe is after.
    """
    who = identity.owner_of(request)
    registered = conversations.owner_of(cid)
    if registered is None or identity.normalise(registered) != identity.normalise(who):
        raise no_such_conversation()
    return who


def require_own_memory_scope(scope: str, request: Request) -> str:
    """The caller, once this memory scope is established as theirs. 404 otherwise.

    A scope is a conversation id, or a project id when one is set
    (``brain.py`` passes ``ctx["conversation_id"]``). ``memory_blocks`` has no
    owner column of its own, so ownership is asked of whichever table names the
    scope; a scope that neither names is refused rather than created, because
    these blocks are read straight into another user's agent context
    (``brain.py:1191``) and a writable un-owned scope is an injection vector, not
    a convenience.

    ``phpp_projects.get(scope, owner=who)`` is load-bearing and not an
    optimisation: a project id the caller does not own must not open a scope.
    """
    who = identity.owner_of(request)
    registered = conversations.owner_of(scope)
    if registered is None:
        proj = phpp_projects.get(scope, owner=who)
        if proj:
            return who
        raise no_such_memory_scope()
    if identity.normalise(registered) != identity.normalise(who):
        raise no_such_memory_scope()
    return who


# ``_require_own_chunk_session`` is the FIFTH such helper and it deliberately did
# NOT move here. It reads ``main._CHUNK_SESSION_OWNER``, a module-level dict that
# two test modules reset through ``monkeypatch.setattr(main, ...)`` —
# ``test_owner_scoping.py:61`` and ``test_wave0_ops.py:76``. Moving the state
# would leave both patching a name that no longer backs anything: the reset would
# still "succeed" and would silently stop isolating, which is a weakened
# assertion wearing a green tick. The helper stays where its state is.


# ── the "not yours / not there" 404s ──────────────────────────────────────────

#: Every wording an upload refusal carries today, keyed by the name this module
#: gives it. Five spellings of one sentence, and the divergence is the point:
#:
#:   key            sites                                          spelling
#:   ------------   --------------------------------------------   ------------------
#:   upload-hint    /files/graph-status, /files/{id}/briefing,      lower-case "file",
#:                  /files/{id}/cell, /files/{id}/energy-balance,   quoted id, and a
#:                  POST /scan-errors                              remedy appended
#:   bare           /files/{id}/preview, /files/{id}/download,      lower-case "file",
#:                  DELETE /files/{id}                             UNquoted id
#:   capitalised    /files/{id}/upload-progress                    capital "File",
#:                                                                  quoted id
#:   before/after   POST /diff-workbooks                           role-prefixed,
#:                                                                  quoted id
#:
#: `.format` and not an f-string: the template is the data here, and keeping it
#: a plain string is what lets the table above be read as the inventory it is.
_UPLOAD_WORDINGS: dict[str, str] = {
    "upload-hint": "file '{file_id}' not found — upload it first via /files/upload",
    "bare": "file {file_id} not found",
    "capitalised": "File '{file_id}' not found",
    "before": "before file '{file_id}' not found",
    "after": "after file '{file_id}' not found",
}


def no_such_upload(file_id: object, *, wording: str = "upload-hint") -> HTTPException:
    """The 404 for an upload this caller may not have — whichever way it is spelt.

    ``wording`` selects one of :data:`_UPLOAD_WORDINGS`; the default is the one
    four of the ten sites use. An unknown key is a programming error and raises
    rather than inventing a sentence, because a refusal nobody wrote is exactly
    the kind of string that later gets normalised by accident.
    """
    try:
        template = _UPLOAD_WORDINGS[wording]
    except KeyError:  # pragma: no cover — a typo at a call site, not a request
        raise KeyError(
            f"no such upload-404 wording: {wording!r}. "
            f"Known: {sorted(_UPLOAD_WORDINGS)}") from None
    return HTTPException(404, template.format(file_id=file_id))


def no_such_conversation() -> HTTPException:
    """The 404 for a conversation that is not this caller's, or is not there.

    Takes no id: the message never named one, and adding one now would be a
    user-visible change dressed as a refactor.
    """
    return HTTPException(404, "conversation not found")


def no_such_memory_scope() -> HTTPException:
    """The 404 for a memory scope that is neither this caller's conversation nor
    their project."""
    return HTTPException(404, "memory scope not found")


def no_such_project() -> HTTPException:
    """The 404 for a project that is not this caller's, or is not there.

    Shared, deliberately, by ``/phpp-projects/{pid}`` (the answers platform's
    projects, owner-scoped) and by the legacy ``/projects/{pid}`` studio table
    (which has no owner column and is closed entirely once a header is
    configured — see ``main._require_single_owner_mode``). Two different tables
    reached by two different rules; the sentence a stranger is allowed to read
    is the same one, and that is the property, not a coincidence.

    NOT shared by ``PATCH /projects/{pid}``, which says "project not found or
    nothing to update" — a different fact, about the body rather than the id.
    """
    return HTTPException(404, "project not found")


# ── deliberately NOT folded into the constructors above ───────────────────────
#
# Two refusals in the same family keep their own wording, and both would have
# been erased by a tidier merge:
#
#   ``GET /files/{id}/preview`` answers ``"no uploaded files found"`` when the
#   upload DIRECTORY does not exist. That is reachable on a fresh deployment,
#   before anybody has uploaded anything, and on nothing else — so a probe run
#   against a working box never sees it and would have reported the constructor
#   as covering every path. It says something true and different: the question
#   is not about this id.
#
#   ``POST /phpp-projects/resolve`` answers
#   ``f"uploaded file {fid} is not available to you"``. It is worded as an
#   authorisation statement on purpose: the caller has just named a set of ids
#   they believe are theirs, and the honest answer to "build me a project out of
#   these five files" is which one of them this platform will not give them.
#
# ``tests/test_404_messages.py`` pins both, so neither can be normalised by
# accident either.

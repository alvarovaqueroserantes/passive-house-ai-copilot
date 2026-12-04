"""The fence over every workbook path a MODEL supplies.

**Why this module exists.** Measured in this worktree on 2026-08-27:
``grep -c owner ai-svc/app/toolkit.py`` returns **1**, and that single hit is a
comment about a data-quality problem "the workbook's owner has to fix". The whole
tool surface — sixteen tools, most of which open a workbook — had no concept of
who was asking, while ``toolkit._file_path`` said in its own docstring *"Explicit
arg wins over session context"*. So the MODEL's ``file_path`` argument outranked
the owner-scoped path ``main._grounding`` had resolved through
``_uploaded_path(fid, owner)``, and ``toolkit.compare_files`` took ``file_a`` and
``file_b`` straight from the model and admitted them on ``Path(p).exists()``
alone — no owner anywhere in the decision.

That is the same class of defect the 2026-08-25 ruling made structurally
impossible one layer up, when ``owner`` became a REQUIRED argument of
``main._uploaded_path`` so that a route which forgets it raises ``TypeError``
instead of leaking. It was still open one layer down, at the tool layer, which is
where a prompt-injected or merely confused model reaches the filesystem.
``checked_workbook_path`` therefore takes ``owner`` keyword-only and required for
exactly that reason: forgetting it is a crash, never a silent widening.

**The allowlist is not a directory fence, and that is the point.** A fence around
``data/uploads`` would admit every other owner's workbook, which is precisely the
leak. The set of paths this turn may open is already computed, per owner, before
the loop starts: ``main._grounding(file_ids, file_id, cid, owner)`` resolves every
id through ``_uploaded_path(fid, owner)`` and puts the results in
``ctx["project_files"]`` (primary first) and ``ctx["file_path"]``. An allowed
candidate is one that resolves onto a member of that set. No new ownership lookup
happens here — inventing a second oracle for "is this yours" is how two of them
drift apart, and this file deliberately has none.

**Comparison is by ``os.path.realpath`` + ``os.path.normcase``.** normcase because
Windows is case-insensitive and ``C:\\Users`` and ``c:\\users`` are one path;
realpath because a symlinked or ``..``-spelled candidate must not read as a
different file from the one the platform resolved.

**Hard links, measured rather than assumed (2026-08-27, this machine).** The
frozen contract for this unit says a visible ``{file_id}_{filename}`` "realpathing
onto its blob" must still be allowed. Uploads *are* content-addressed — the
visible name is a hard link to ``uploads/blobs/{sha256}`` — but a hard link has no
target to resolve: ``os.path.realpath`` of the visible name returns the visible
name, not the blob, because as ``uploads_store``'s own docstring puts it, a hard
link "is not a pointer to a file, it *is* the file". Verified with a real
``os.link`` pair in ``tests/test_fs_policy.py``. So the visible name is admitted
by plain equality with the allowlist entry, which is the visible name — the
content-addressed layout does not break the fence, and the required test pins
that. A candidate spelled as the raw blob path is NOT admitted, and nothing in the
platform hands one out: ``uploads_store`` says handing out bare blob paths would
re-key every ``phpp_imports`` row and silently recompile every workbook (88 s
each). When the layout is symlink-shaped instead, both sides collapse onto the
same blob and equality still holds — the rule is correct either way.

**Same-inode admission was considered and rejected.** ``st_dev``/``st_ino``
equality would admit another owner's visible name for byte-identical content. The
bytes would be no secret, but the NAME is: ``phpp_brain._resolve_file_id`` reads
the file_id off the front of it, so a session compiled from that path is keyed —
and cached, and cited — under a stranger's file id. Deny-by-default wins.

**On the two refusal codes.** ``OWNER_SCOPE`` means the candidate is shaped like
an upload in the same store this turn's own files live in; ``FS_SANDBOX_DENIED``
means it is not. The distinction is *lexical* — nothing here calls ``stat`` on the
candidate — so neither code confirms that any file exists, and the message handed
back to the model is identical for both. The code exists for the log line and for
telemetry, which is where "somebody tried to read another tenant's workbook" has
to be attributable.

Everything here is gated by ``settings.FS_POLICY``. With the flag off the
functions behave exactly as the platform did before Wave 0: the candidate is
returned unchecked, in the caller's own spelling.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Optional

from .settings import settings

log = logging.getLogger("arx.fs_policy")

#: The candidate is not one of this turn's owner-resolved workbooks and does not
#: even live in the store they came from.
FS_SANDBOX_DENIED = "FS_SANDBOX_DENIED"

#: The candidate is shaped like an upload in that store, but it is not one of
#: this owner's. Lexical, not a stat — see the module docstring.
OWNER_SCOPE = "OWNER_SCOPE"


class FsPolicyError(Exception):
    """A workbook path was refused. ``.code`` is one of the two constants above.

    Raised rather than returned so that no call site can forget to check: the
    eight places in ``toolkit.py`` that build a path share one helper, and a
    sentinel return value there would have been ignored by whichever one grew
    next. ``toolkit.dispatch`` turns it into a normal tool error, so a refusal
    still reaches the model as a sentence rather than ending the turn.
    """

    def __init__(self, message: str, *, code: str = FS_SANDBOX_DENIED,
                 candidate: Optional[str] = None) -> None:
        super().__init__(message)
        self.code = code
        self.candidate = candidate


def _real(path: Any) -> str:
    """Canonical form for comparison: realpath, then normcase.

    ``realpath`` never touches the disk in a way that requires the path to exist,
    which matters: ``toolkit._need_file`` is what reports a vanished workbook as
    ``File not found: gone.xlsx``, and the fence must not turn that message into
    something else by refusing first.
    """
    return os.path.normcase(os.path.realpath(str(path)))


def is_path_under(path: Any, root: Any) -> bool:
    """Is ``path`` inside ``root`` (or equal to it), after canonicalisation?

    Used here only to choose between the two refusal codes — the admission
    decision is exact-path membership of the owner-resolved set, never
    containment, because containment in the upload directory is exactly the
    property every owner's workbook shares.
    """
    if not path or not root:
        return False
    try:
        p, r = _real(path), _real(root)
    except (OSError, ValueError):  # pragma: no cover — realpath is total in practice
        return False
    if p == r:
        return True
    try:
        return os.path.commonpath([p, r]) == r
    except ValueError:
        # Different drives on Windows, or a mix of absolute and relative that
        # could not be reconciled. "Cannot judge" must not be spelled "yes".
        return False


def _allowlist(ctx: dict) -> list[str]:
    """The workbooks this turn is grounded in, in the caller's own spelling.

    ``project_files`` first and ``file_path`` after it, so the returned path is
    the one ``main._grounding`` resolved (its ``file_path`` entry is
    ``project_files[0]["file_path"]``, the same string). ``phpp_path`` is the
    legacy key ``_file_path`` still reads; it is included so the fence admits
    exactly what the tool layer admitted before it existed.
    """
    out: list[str] = []
    seen: set[str] = set()
    for entry in (ctx.get("project_files") or []):
        raw = entry.get("file_path") if isinstance(entry, dict) else entry
        if raw and str(raw) not in seen:
            seen.add(str(raw))
            out.append(str(raw))
    for key in ("file_path", "phpp_path"):
        raw = ctx.get(key)
        if raw and str(raw) not in seen:
            seen.add(str(raw))
            out.append(str(raw))
    return out


#: One sentence for both refusal codes. The model is told what it MAY do — omit
#: the argument — because a refusal it cannot act on becomes a retry loop.
_REFUSAL = ("That workbook path is not one this conversation is allowed to open. "
            "Omit the path argument to use the loaded workbook.")


def checked_workbook_path(candidate: Any, ctx: dict, *, owner: Any) -> Path:
    """The workbook a tool may open, or :class:`FsPolicyError`.

    ``candidate`` is the model-supplied path; ``None`` or empty means "use the
    loaded file", which is what the tool schemas have always told the model to do
    and what every tool did when the argument was omitted.

    ``owner`` is required and keyword-only. It does not widen or narrow the
    allowlist — ``ctx`` is already owner-resolved and consulting a second
    ownership oracle here is the drift this codebase has paid for before. It is
    required because the 2026-08-25 ruling proved that a security argument nobody
    is forced to pass is a security argument nineteen routes forgot; and it is
    used, for the log line that makes a refusal attributable and for the one
    disagreement worth refusing on (see below).

    Returns the ALLOWLIST's spelling of the path, not the candidate's. When they
    are the same file that is the same string; when they are not, the allowlisted
    one is the one ``main._grounding`` resolved for this owner, and it is the one
    ``phpp_brain._resolve_file_id`` can read a file id off the front of.
    """
    ctx = ctx or {}
    default = ctx.get("file_path") or ctx.get("phpp_path")
    raw = candidate if (candidate is not None and str(candidate) != "") else default
    if not raw:
        # No workbook anywhere in this turn. Not a refusal: knowledge mode is a
        # first-class way to use this platform, and `toolkit._need_file` owns the
        # sentence the user sees.
        raise FsPolicyError("No PHPP workbook is loaded.", code=FS_SANDBOX_DENIED)

    if not settings.FS_POLICY:
        # Flag off = the platform as it was before Wave 0. One measured caveat: the
        # return type is `Path`, and `str(Path("C:/a/b.xlsx"))` is `"C:\\a\\b.xlsx"`
        # on Windows — the same file, a different string, and `phpp_brain` keys a
        # compiled session by that string. `toolkit._file_path` therefore checks the
        # flag itself and returns the raw string rather than routing through here.
        return Path(str(raw))

    ctx_owner = ctx.get("owner")
    if ctx_owner and owner and str(ctx_owner) != str(owner):
        # The allowlist was resolved for one identity and is being spent under
        # another. `toolkit` reads both from the same ctx and cannot trip this;
        # any other caller that threads an owner by hand can.
        log.warning("fs_policy: ctx resolved for %s, called with owner %s", ctx_owner, owner)
        raise FsPolicyError(_REFUSAL, code=OWNER_SCOPE, candidate=str(raw))

    allowed = _allowlist(ctx)
    target = _real(raw)
    for path in allowed:
        if _real(path) == target:
            return Path(path)

    code = FS_SANDBOX_DENIED
    for path in allowed:
        if is_path_under(raw, Path(path).parent):
            code = OWNER_SCOPE
            break
    log.warning("fs_policy denied %s (code=%s, owner=%s, %d allowed)",
                raw, code, owner, len(allowed))
    raise FsPolicyError(_REFUSAL, code=code, candidate=str(raw))


def resolve_workbook_arg(args: dict, ctx: dict) -> Optional[str]:
    """The one place a tool turns ``args["file_path"]`` into a path it may open.

    THE REASON THIS FUNCTION EXISTS, and why it is here rather than in ``toolkit``.

    Wave 0 fenced ``toolkit._file_path`` and its sweep concluded "every path built
    from ``args`` in ``toolkit.py``". That sentence was true and the fence still
    had a hole, because ``toolkit.EXECUTORS`` is not built from ``toolkit.py``
    alone: it is merged from three modules (``toolkit.py``, plus
    ``harness/graph_tools.py`` under ``PLATFORM_HARNESS_GRAPH_TOOLS`` and
    ``harness/eval_runner.py`` under ``PLATFORM_HARNESS_PROPOSE_CHANGE``, both defaulting
    ON).  ``graph_tools`` carried a verbatim copy of the defective helper, so
    ``search_nodes``, ``trace_cell`` and ``get_node_neighbors`` still opened a
    stranger's workbook — measured on 2026-08-27 by dispatching all 26 registered
    tools with another owner's upload and a spy on ``phpp_brain.get_session``.

    That is deny-by-ENUMERATION, which is the same shape as the nineteen unguarded
    routes ``CLAUDE.md`` records: a guard that protects the sites someone
    remembered.  The fix is not a third copy of the check.  It is one resolver that
    every executor-contributing module calls, so a new tool module inherits the
    fence by importing rather than by being remembered.

    Returns ``None`` when this turn has no workbook at all — knowledge mode is a
    first-class way to use the platform, and ``toolkit._need_file`` owns the
    sentence the user sees.  A REFUSAL is not ``None``: it raises
    :class:`FsPolicyError`, because returning the loaded file instead of the
    refused one would answer about a different building under the name the model
    asked for, and returning ``None`` would claim no workbook is loaded when one is.
    """
    raw = args.get("file_path") or ctx.get("file_path") or ctx.get("phpp_path")
    if not raw:
        return None
    if not settings.FS_POLICY:
        # The pre-Wave-0 line, byte for byte. The flag check lives here rather than
        # being delegated because `checked_workbook_path` returns a `Path`, and
        # `str(Path("C:/a/b.xlsx"))` is `"C:\a\b.xlsx"` — the same file under a
        # different string, which is a different `phpp_brain` session cache key.
        # "Off behaves exactly as today" has to mean the string too.
        return str(raw)
    return str(checked_workbook_path(args.get("file_path"), ctx, owner=ctx.get("owner")))

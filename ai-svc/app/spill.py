"""Where a tool result goes when it will not fit in the payload, and nowhere else.

A tool result that overruns its payload budget is truncated by ``brain._fit_text``.
For the cheap tools that is the right answer. For the recalculation classes it is
not: the Wave-2 survey measured ``sweep_changes`` at 7,514 chars for one change and
138,722 for twenty (their numbers, not this unit's), and no reallocation inside a
9,000-char cap can deliver that — so the after-values of a 55-second LibreOffice
recalculation are lost to a byte counter. This module is the side channel: the full
text is written down, and the payload carries a **locator** the model can spend
later.

WHY IT HAS ITS OWN ROOT, AND WHY THAT IS NOT A TIDINESS PREFERENCE
------------------------------------------------------------------
The obvious place is under ``main._UPLOAD_DIR``, next to the workbooks. It is the
wrong place, for two reasons that were measured before this module existed:

* **An unregistered file under the uploads root is immortal.** Checked by grep
  over ``app/`` on 2026-08-28: everything that removes bytes from that tree goes
  through the ``blob_gc`` queue (``conversations.delete_upload`` →
  ``main._drain_blob_gc`` → ``gc_claim`` → ``uploads_store.forget``), which is
  driven by the ``uploads`` refcount, plus ``uploads_store.sweep_incoming``,
  which reaps ``.incoming/`` and nothing else. **No age-based sweep of that tree
  exists** — the only ``st_mtime`` age comparisons in ``app/`` are
  ``backup.py``'s copy-freshness test and ``rag.py``'s vector-copy reaper. A
  spill written there is never anybody's row, so nothing ever collects it.
* **``backup.py`` copies every blob and deletes nothing.** Read on 2026-08-28:
  ``_backup_uploads`` hard-codes ``src_dir = REPO/"ai-svc"/"data"/"uploads"``, so
  it walks that tree and only that tree — spills beside it are not replicated,
  and spills inside it would be, forever, undoing the 567.6 MB → 34.7 MB win
  recorded for that unit in ``CLAUDE.md`` (their measurement, not this unit's).

So the root is a *sibling* of the uploads root — ``{…}/data/spills`` beside
``{…}/data/uploads`` — and it is refused outright if it ever resolves inside the
uploads tree (:func:`spill_root`). Configuration cannot talk it back in.

WHY A SPILL LOCATOR CANNOT BE MISTAKEN FOR AN UPLOAD ID
-------------------------------------------------------
``identity.UPLOAD_ID_RE`` is ``^[0-9a-f]{32}$``, and
``identity.may_adopt_unregistered_upload()`` returns ``not header_configured()`` —
so on a laptop, which is single-owner mode, which is where everybody tests,
**adoption is ON** and an unregistered 32-hex name under the uploads root is
claimed by whoever reads it. A locator that happened to be 32 hex would therefore
be one directory move away from being served as somebody's workbook.

The namespaces are separated by construction, twice over, because separating them
by hoping ids do not collide is not separation:

1. **Different directory.** ``main._uploaded_path`` globs ``_UPLOAD_DIR`` only.
2. **Different shape.** A locator is ``sp_`` + 32 hex, so
   ``identity.valid_upload_id`` refuses it before the glob is even reached.

Either one alone would do it; both are cheap. ``tests/test_spill.py`` pins them
with a positive control — a real upload id that DOES resolve in the same call —
so the assertion cannot pass by resolving nothing at all.

OWNERSHIP IS THE PATH, NOT A COMPARISON
---------------------------------------
A spill lives at ``{root}/o_{sha256(owner)[:32]}/{locator}``. The reader supplies
the owner, the directory is *derived* from it, and another owner's spill is
therefore a path that does not exist rather than a check somebody could forget to
write. ``owner`` is keyword-only and REQUIRED on every entry point, for the reason
``main._uploaded_path`` and ``fs_policy.checked_workbook_path`` made it required:
on 2026-08-24 nineteen routes were found that had simply left it off. Forgetting
it here is a ``TypeError``, never a silent widening. An owner that is present but
empty or ``identity.ANONYMOUS`` is REFUSED — "nobody said who this is" is not a
tenant, and two anonymous callers must not become one person.

The directory name is a digest rather than the e-mail itself: the owner is PII,
and a directory listing is the cheapest place in the system to leak a list of
customers.

WHAT THIS MODULE WILL NOT DO
----------------------------
* **It never raises.** Every entry point returns ``None`` on failure and logs a
  warning. A successful 55-second measurement must not become an exception
  because a disk filled up; the caller keeps the inline result, which is the
  degradation that costs the least.
* **Reading never writes.** No adoption, no registration, no ``mkdir``. Only
  :func:`put` and :func:`sweep` touch the tree at all.
* **It stores a page whose untrusted frames are whole, or it stores nothing.**
  A spill is replayed into a later prompt byte for byte, so the invariant
  ``brain`` asserts of an inline render (``_frames_balanced``, at the composition
  site) has to hold of the stored bytes too — and until :func:`frame_fault`
  existed, nothing on this path asked. What that does and does not prove is set
  out at length above :func:`frame_fault`, including the half of the promise only
  the WRITE SIDE can hold: that what is spilled is a composed render and not a
  raw payload.
* **It collects only what it wrote.** :func:`sweep` is age-based and runs from
  ``main._drain_blob_gc`` at startup; it unlinks a regular file named
  ``sp_{32 hex}`` inside a directory named ``o_{32 hex}`` directly under the
  spill root, older than :func:`max_age_s`, and NOTHING else. Everything it does
  not recognise is counted and left where it is, because a store that quietly
  deletes what it did not write is worse than one that grows. The section
  comment above :func:`max_age_s` says what the TTL is based on — and, at
  length, what it is *not* based on, because the write rate is unmeasured.

MEASURED ON THIS MACHINE (Windows 11, 2026-08-28) — the four facts that shaped it
--------------------------------------------------------------------------------
Probe: create a directory with ``mkdir(mode=0o700)``, create a file with
``os.open(..., O_CREAT|O_EXCL|O_WRONLY, 0o400)``, then re-open, fsync the parent
and unlink::

    os.name          = nt
    dir mode         = 0o777          # Windows ignores the POSIX mode entirely
    file mode        = 0o444
    SECOND O_EXCL    = FileExistsError 17
    dir fsync        = OSError PermissionError 13
    unlink 0400      = OSError PermissionError 13

1. ``O_EXCL`` is honoured, so "exclusive create" is a real property and not an
   aspiration — it is what makes the locator's uniqueness enforced by the kernel
   rather than by the 128 bits alone.
2. Fsyncing a directory raises on Windows, so it is best-effort — the same
   ``try``/``except OSError`` shape ``uploads_store._finalise`` already uses.
3. The directory mode request is ignored by this OS. It is still made, because
   on the platform this service runs on (Linux) it is the whole of the access
   control; ``tests/test_spill.py`` pins the *request* everywhere and the
   *effective* mode where the OS implements it.
4. **A 0o400 file cannot be unlinked on Windows** — ``[WinError 5]``, exactly the
   defect ``uploads_store.unlink_name`` exists to work around. That is why a
   spill file is **0o600 inside a 0o700 directory** and not 0o444: it grants
   nothing to anybody else, and it does not hand the unit that writes the sweep a
   platform-specific failure to rediscover. Where a spill must be removed anyway,
   :func:`_discard` goes through ``uploads_store.unlink_name``.

WHY NOT ``uploads_store.put_bytes``
-----------------------------------
It is the right function for what it does and the wrong one here.
``put_bytes`` is *content-addressed*: it stores at ``{root}/blobs/{sha256}``, so
the name is a function of the bytes. Two consequences kill it for spills. The name
would be **derivable** by anyone holding the same content, which is the opposite of
the unpredictable name this store needs; and identical content from two owners
would collapse onto one blob, which is exactly the shared inode that would make
owner-by-path meaningless. Restoring unpredictability on top of it means a
blob plus a visible hard link, i.e. refcounting — and there is no registry for
spills to count against. What IS reused is the part worth reusing:
``uploads_store.sha256_bytes`` for the owner digest, ``uploads_store.unlink_name``
for the Windows unlink, and ``fs_policy.is_path_under`` for the containment
decisions.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import sys
import time
from pathlib import Path
from typing import Any, Optional, Union

from . import fs_policy, identity, uploads_store

log = logging.getLogger("arx.spill")

#: Environment name for the spill root. Blank is ABSENT — see :func:`_env`.
ENV_ROOT = "PLATFORM_SPILL_DIR"

#: Environment name for the per-spill byte ceiling. Blank is ABSENT.
ENV_MAX_BYTES = "PLATFORM_SPILL_MAX_BYTES"

#: The directory the default root is named, beside the uploads root.
DIRNAME = "spills"

#: Prefix on the per-owner directory. Present so a stray directory under the
#: spill root is visibly not one of ours.
OWNER_PREFIX = "o_"

#: Prefix on a locator. It is what makes ``identity.valid_upload_id`` refuse a
#: locator, which is the second of the two structural separations between this
#: namespace and the upload namespace.
LOCATOR_PREFIX = "sp_"

#: 128 bits from the CSPRNG. Not ``uuid4``: uuid4 spends 6 of its 128 bits on
#: version and variant, and this name's only defence in depth is that it cannot
#: be guessed.
LOCATOR_BYTES = 16

#: The one pattern a locator is checked against, before any filesystem call.
#:
#: ``\A``/``\Z``, **not** ``^``/``$``. In Python ``$`` also matches immediately
#: before a trailing newline, so ``^sp_[0-9a-f]{32}$`` accepts
#: ``"sp_0000…0000\n"`` — a value that is not a locator and that would go on to
#: be used as a filename. Measured here on 2026-08-28 while writing
#: ``tests/test_spill.py``, which is why that case is in the parametrised list.
#: The same hole is open in ``identity.UPLOAD_ID_RE`` and
#: ``phpp_brain._UPLOAD_ID_RE`` — both are ``^[0-9a-f]{32}$``, and
#: ``identity.valid_upload_id("a"*32 + "\n")`` measures ``True`` — but those are
#: not this unit's files to change and are reported rather than edited.
LOCATOR_RE = re.compile(r"\Asp_[0-9a-f]{32}\Z")

#: The per-owner directory name, same anchoring rule. Exported with
#: :func:`is_owner_dir` so that nothing else has to invent a second copy of it —
#: three modules each carrying their own copy of one path helper is a failure
#: this repository has already paid for, in ``harness/graph_tools.py``.
OWNER_DIR_RE = re.compile(r"\Ao_[0-9a-f]{32}\Z")

#: 0o700 on the directories: on Linux this is the access control. See the module
#: docstring for what Windows does with it (nothing) and why it is set anyway.
DIR_MODE = 0o700

#: 0o600 on the file, NOT 0o444 — measured: a 0o400 file cannot be unlinked on
#: Windows, and inside a 0o700 directory the extra bit grants nobody anything.
FILE_MODE = 0o600

#: 4 MiB. ``sweep_changes`` at twenty changes renders 138,722 chars, so this is
#: ~30x the largest render measured; it is a disk-fill bound, not a budget.
DEFAULT_MAX_BYTES = 4 * 1024 * 1024

#: How many locators :func:`put` will try before giving up. A collision at 128
#: bits does not happen; this exists so that a store whose names are being
#: supplied by a test double still terminates.
PUT_ATTEMPTS = 3

#: Last-resort root, used only when ``app.main`` has not been imported and so
#: cannot be asked where the uploads live. Deliberately identical to what
#: ``main._UPLOAD_DIR.parent / DIRNAME`` resolves to in production.
FALLBACK_ROOT = Path(__file__).resolve().parent.parent / "data" / DIRNAME

#: Used for ONE thing: the refusal in :func:`spill_root`, when ``app.main`` is
#: not imported and cannot be asked. It is exactly the copied constant
#: ``uploads_store``'s docstring warns about — "patching the first one silently
#: fails to move it" — so it is never used to *site* the spill root, only to
#: widen what gets refused. The two directions are not symmetrical: a stale copy
#: here can only cause a legitimate root to be refused (spilling turns off, the
#: caller keeps its inline result), never a root inside the uploads tree to be
#: admitted. The live value always wins when it is available.
FALLBACK_UPLOADS_ROOT = Path(__file__).resolve().parent.parent / "data" / "uploads"


# ── configuration ────────────────────────────────────────────────────────────

def _env(name: str) -> str:
    """The value of ``name``, where **blank means absent**.

    ``NAME=`` in a ``.env`` is not the same as omitting ``NAME``: python-dotenv
    puts the key in the environment with the value ``""`` and
    ``os.environ.get(name, default)`` fires its default only when the key is
    ABSENT. This repository has paid for that four times — ``PLATFORM_DB_PATH=`` made
    ``sqlite3.connect("")`` succeed against an anonymous temporary database that
    worked entirely and vanished with the process. ``settings.py`` carries the
    full measurement; this is the same rule, applied to the two names this module
    reads.
    """
    return (os.environ.get(name) or "").strip()


def max_bytes() -> int:
    """The per-spill ceiling. A spill larger than this is refused, not truncated.

    Truncating would produce a locator that reads back as a *complete-looking*
    partial result, which is the failure this module exists to prevent, one layer
    down.
    """
    raw = _env(ENV_MAX_BYTES)
    if not raw:
        return DEFAULT_MAX_BYTES
    try:
        value = int(raw)
    except (TypeError, ValueError):
        log.warning("%s=%r is not an integer — using %d", ENV_MAX_BYTES, raw,
                    DEFAULT_MAX_BYTES)
        return DEFAULT_MAX_BYTES
    if value <= 0:
        log.warning("%s=%d is not a ceiling — using %d", ENV_MAX_BYTES, value,
                    DEFAULT_MAX_BYTES)
        return DEFAULT_MAX_BYTES
    return value


def uploads_root() -> Optional[Path]:
    """``main._UPLOAD_DIR``, or ``None`` when it cannot be asked.

    Read out of ``sys.modules`` rather than imported. Two reasons, and the second
    is the load-bearing one:

    * ``app.main`` imports this module, so importing it back at module scope is a
      cycle, and importing it lazily *during* ``main``'s own import would be a
      worse one;
    * it must be the LIVE value, not a copy. ``uploads_store``'s docstring states
      the rule this repository learned the hard way — "a second module-level copy
      of that path would be a constant that patching the first one silently fails
      to move". ``conftest._isolate_state`` repoints ``main._UPLOAD_DIR`` per
      test, and reading it here means the spill root follows it into ``tmp_path``
      instead of writing into the production data directory.

    ``None`` — ``main`` not imported — is honest rather than dangerous: the
    fallback root is the same directory ``main`` would have produced.
    """
    mod = sys.modules.get(f"{__package__}.main") or sys.modules.get("app.main")
    if mod is None:
        return None
    raw = getattr(mod, "_UPLOAD_DIR", None)
    if raw is None:
        return None
    try:
        return Path(raw)
    except (TypeError, ValueError):  # pragma: no cover — a stub that is not a path
        return None


def spill_root() -> Optional[Path]:
    """The spill root, or ``None`` when there must not be one.

    ``PLATFORM_SPILL_DIR`` overrides; otherwise it is the sibling of the uploads root.
    Either way it is refused — ``None``, and spilling is simply off — when it
    resolves **at or under** the uploads root, because a spill there is immortal
    and is replicated off-site forever. That is a structural guarantee, not a
    default: an operator cannot configure the store back into the uploads tree.

    The refusal is asked even when ``app.main`` is not imported, against
    :data:`FALLBACK_UPLOADS_ROOT`. A guard that is only present in the
    configuration where it happens to be cheap is deny-by-enumeration, which is
    the shape this repository has already paid for twice — nineteen unguarded
    routes, and three tool modules that each carried their own copy of a
    defective path helper.
    """
    try:
        configured = _env(ENV_ROOT)
        live = uploads_root()
        if configured:
            root = Path(configured)
        elif live is not None:
            root = live.parent / DIRNAME
        else:
            root = FALLBACK_ROOT

        guard = live if live is not None else FALLBACK_UPLOADS_ROOT
        if fs_policy.is_path_under(root, guard):
            log.critical(
                "spill root %s resolves inside the uploads root %s — refusing to "
                "spill. Nothing collects an unregistered file there and backup.py "
                "would replicate it off-site forever. Set %s to a path outside it.",
                root, guard, ENV_ROOT)
            return None
        return root
    except Exception as exc:  # noqa: BLE001 — the guarantee is absolute
        log.warning("could not resolve the spill root (%s: %s)",
                    type(exc).__name__, exc)
        return None


# ── the locator ──────────────────────────────────────────────────────────────

def new_locator() -> str:
    """A fresh, unguessable locator. 128 bits from ``secrets``."""
    return LOCATOR_PREFIX + secrets.token_hex(LOCATOR_BYTES)


def is_locator(value: Any) -> bool:
    """Whether ``value`` is a locator — checked before any filesystem call.

    Deliberately narrow, in the same spirit as ``identity.valid_upload_id``: a
    string that is not exactly this shape is not a locator, it is a pattern, a
    path fragment or a typo, and it never reaches the filesystem. The prefix also
    means ``identity.valid_upload_id(locator)`` is ``False`` for every value this
    accepts, which is one of the two things that keeps a spill from being served
    as somebody's workbook.
    """
    if not isinstance(value, str):
        return False
    return bool(LOCATOR_RE.match(value))


def is_owner_dir(name: Any) -> bool:
    """Whether ``name`` is one of this store's per-owner directory names.

    The layout is exactly two levels — ``{root}/o_{32 hex}/sp_{32 hex}`` — and
    nothing else belongs in either. This function and :func:`is_locator` are the
    whole of that knowledge, so that a caller walking the tree does not have to
    restate it and then drift from it.
    """
    if not isinstance(name, str):
        return False
    return bool(OWNER_DIR_RE.match(name))


def _owner_key(owner: Any) -> Optional[str]:
    """The per-owner directory name, or ``None`` when there is no owner.

    ``None`` for an absent, empty or anonymous owner — a refusal, not a fallback.
    The platform already keeps ``ANONYMOUS`` distinct from ``DEFAULT_OWNER`` so
    that "nobody said who this is" and "single-user laptop" are never the same
    bucket; folding them together here would give every unattributed caller one
    shared tenant, which is what ``OwnerGate`` exists to prevent one layer up.

    The name is a digest of the normalised owner rather than the owner itself:
    ``identity.normalise`` already makes ``Alvaro@x`` and ``alvaro@x`` one person,
    and a digest keeps a customer list out of a directory listing.
    """
    if identity.is_anonymous(owner):
        return None
    name = identity.normalise(owner)
    if not name:  # pragma: no cover — is_anonymous already covers the empty case
        return None
    return OWNER_PREFIX + uploads_store.sha256_bytes(name.encode("utf-8"))[:32]


def spill_path(locator: Any, *, owner: Any,
               root: Union[str, Path, None] = None) -> Optional[Path]:
    """Where spill ``locator`` would live for ``owner``. Creates nothing.

    Pure path arithmetic plus the two refusals, in this order and no other:

    1. the locator is matched against :data:`LOCATOR_RE`. This happens **first**,
       before the owner is hashed and before the root is resolved, so a malformed
       locator never reaches a ``realpath`` let alone an ``open``;
    2. the owner is turned into a directory name, or refused.

    Returns ``None`` for any refusal. ``None`` is also what an unresolvable root
    gives, so a caller has exactly one thing to check.
    """
    if not is_locator(locator):
        log.warning("not a spill locator: %.64r", locator)
        return None
    try:
        key = _owner_key(owner)
        if key is None:
            log.warning("spill refused: no owner (%r)", owner)
            return None
        base = Path(root) if root is not None else spill_root()
        if base is None:
            return None
        return base / key / str(locator)
    except Exception as exc:  # noqa: BLE001 — the guarantee is absolute
        log.warning("could not place a spill (%s: %s)", type(exc).__name__, exc)
        return None


# ── filesystem helpers, none of which raise ──────────────────────────────────

def _chmod(path: Path, mode: int) -> None:
    """Best effort. Measured: Windows ignores the mode on a directory entirely."""
    try:
        os.chmod(path, mode)
    except OSError as exc:
        log.debug("could not chmod %s to %o (%s)", path, mode, exc)


def _fsync_dir(path: Path) -> None:
    """Best effort — measured ``PermissionError`` on Windows, fine on POSIX.

    The same shape ``uploads_store._finalise`` uses, and for the same reason: the
    directory entry is what makes the spill findable after a power loss, and a
    platform that will not let us flush it must not turn a stored spill into an
    error.
    """
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as exc:
        log.debug("could not open %s to fsync it (%s)", path, exc)
        return
    try:
        os.fsync(fd)
    except OSError as exc:
        log.debug("could not fsync %s (%s)", path, exc)
    finally:
        try:
            os.close(fd)
        except OSError:  # pragma: no cover
            pass


def _discard(path: Path) -> None:
    """Remove a spill file we failed to finish writing. Best effort.

    Goes through ``uploads_store.unlink_name`` rather than ``path.unlink()``
    because that function already owns the measured Windows case — a read-only
    file refuses to unlink with ``[WinError 5]`` — and a second, weaker copy of
    that knowledge here is how the tool layer came to have an owner check in one
    module and not the other.
    """
    try:
        uploads_store.unlink_name(path)
    except Exception as exc:  # noqa: BLE001 — cleanup must never raise
        log.debug("could not discard %s (%s)", path, exc)


def _ensure_dir(path: Path) -> bool:
    """Create ``path`` and its parent at :data:`DIR_MODE`. ``False`` on failure.

    Both levels are created explicitly rather than leaning on ``parents=True``,
    because ``Path.mkdir`` applies ``mode`` only to the final component — the
    spill root itself would otherwise be created world-readable while the owner
    directory inside it was not. ``chmod`` follows each ``mkdir`` because the
    mode passed to ``mkdir`` is masked by the process umask, and an inherited
    ``umask 0`` would leave 0o700 requested and 0o700 granted only by luck.
    """
    try:
        parent = path.parent
        parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        _chmod(parent, DIR_MODE)
        path.mkdir(mode=DIR_MODE, exist_ok=True)
        _chmod(path, DIR_MODE)
        return True
    except Exception as exc:  # noqa: BLE001 — a store failure is never an error
        log.warning("spill store unavailable at %s (%s)", path, exc)
        return False


def _write_exclusive(dest: Path, data: bytes) -> bool:
    """Write ``data`` to ``dest``, which must not exist. ``False`` on any failure.

    ``O_CREAT | O_EXCL`` — measured to be honoured on this machine (``os.name ==
    'nt'``, ``FileExistsError`` errno 17) as it is on POSIX. That is what makes
    the name's uniqueness a kernel guarantee rather than a probability argument
    about 128 bits, and it is why a failure here is reported rather than papered
    over: overwriting would destroy a spill somebody is still holding a locator
    for.

    The file is created directly at its final name, with no staging step. There
    is no window in which a reader can see a partial file, because the locator is
    the only way to reach it and the locator does not exist outside this function
    until it returns ``True``. A crash mid-write therefore leaves a partial file
    that nobody holds a name for — an orphan for whoever writes the sweep, never
    a truncated answer.
    """
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(dest, flags, FILE_MODE)
    except FileExistsError:
        log.warning("spill locator %s already exists — not overwriting", dest.name)
        return False
    except Exception as exc:  # noqa: BLE001
        log.warning("could not create spill %s (%s)", dest.name, exc)
        return False

    try:
        with os.fdopen(fd, "wb", closefd=True) as handle:
            fd = -1                       # the context manager owns it now
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception as exc:  # noqa: BLE001
        log.warning("could not write spill %s (%s)", dest.name, exc)
        if fd != -1:  # pragma: no cover — only if fdopen itself failed
            try:
                os.close(fd)
            except OSError:
                pass
        _discard(dest)
        return False

    _chmod(dest, FILE_MODE)
    _fsync_dir(dest.parent)
    return True


# ── the framing invariant ────────────────────────────────────────────────────
#
# WHY A STORE CHECKS THE SHAPE OF WHAT IT IS HANDED
# --------------------------------------------------
# ``app/tool_specs/spill.py`` promises, in prose, that a recovered page "is
# emitted byte for byte and is never re-wrapped … a render's quoted material is
# already inside the ``<untrusted-content>`` frames ``brain._frame_untrusted_``
# ``payload`` put there before it was composed". ``brain`` holds that same
# invariant over an INLINE render by assertion — ``_frames_balanced(result.text)``
# at the composition site, with the payload falling back to a raw dump when it
# fails. A spill went round that assertion: bytes written on one turn, read back
# on a later one, and replayed into a prompt with nothing between. **A promise
# nobody can check is not a promise**, and this repository has written that
# sentence twice.
#
# WHAT IS ENFORCED HERE, AND WHAT ONLY THE CALLER CAN HOLD
# ---------------------------------------------------------
# Stated apart, because conflating the two is how the prose came to stand in for
# the check in the first place.
#
# **Enforced, from the bytes alone** (:func:`frame_fault`, refused by
# :func:`put`): the page's frames are well formed — every open is closed, none
# closes before one opens, none nests, there is no half-written literal tag and
# no non-canonical closing tag. That is strictly stronger than
# ``brain._frames_balanced``, which counts two substrings and therefore passes a
# nested pair; and it is exactly the property ``read_result``'s paging arithmetic
# is built on, since ``toolkit._frames_balanced_page`` and
# ``toolkit._frame_start_containing`` both assume frames do not nest.
#
# The reachable, first-implementation mistake this catches is not exotic: the
# obvious way to write the spilling caller is "the render did not fit, so spill
# it" — and if what is spilled is the piece ``brain._fit_text`` cut rather than
# the whole render, that fragment can carry an opening tag whose close was cut
# off. ``brain._drop_half_frame`` exists because that is a real state a cut
# produces. Inline it is repaired; through a spill it would be replayed.
#
# **Not enforceable here, and therefore the WRITE SIDE's to hold:** that the
# bytes are a COMPOSED RENDER rather than a raw payload. ``put`` is handed a
# string. It cannot tell a workbook label that a render legitimately emitted
# unframed — the inline posture does the same, so this is not a hole a spill
# opens — from a corpus passage that should have been framed and was not. **No
# count of frames answers that question**: an honest ``sweep_changes`` render
# carries ZERO frames, so refusing zero-frame content would refuse the exact case
# this store exists for. The rule the caller must hold is one line: spill what
# ``brain._tool_message`` composed, AFTER ``_frame_untrusted_payload`` has run
# over the payload — never ``res["data"]``, and never a ``_fit_text`` fragment.
#
# ONE LEGITIMATE PAGE IS REFUSED BY THIS, ON PURPOSE
# ---------------------------------------------------
# A render that quotes an UNFRAMED workbook string containing the literal
# ``<untrusted-content`` — a cell whose text is that, in a ``read_file`` render —
# is well formed as prose and is refused here. That is the right answer and not a
# defect to fix later: such a page forges a frame boundary the moment it is
# replayed into a prompt, and the cost of refusing it is the cheap degradation
# this whole module is built on — ``put`` returns ``None`` and the caller keeps
# its inline result.

#: The tag, and the two literals a page is checked against. A MIRROR of
#: ``brain.UNTRUSTED_TAG`` and of the two strings ``brain._frames_balanced``
#: counts — the third copy in the tree after ``toolkit.UNTRUSTED_TAG``, and
#: accepted on exactly the terms that one was: a mirror is a second place for a
#: constant to live, so it is closed by a test. ``tests/test_spill.py`` asserts
#: these three against ``brain``'s and against ``toolkit``'s, and fails if any of
#: them moves. They are mirrored rather than imported for the reason
#: :func:`uploads_root` gives about ``app.main``: ``app.brain`` imports this
#: module the moment the write side exists, so an import back at module scope
#: would be a cycle.
#:
#: **A stale copy would fail in the dangerous direction, which is why that test
#: is not optional.** Rename the tag in ``brain`` and leave this behind, and every
#: page scans as zero frames: :func:`put` would then accept everything while
#: reporting that it had checked — the "collector that has stopped collecting"
#: shape :func:`sweep` warns about, one section down.
UNTRUSTED_TAG = "untrusted-content"
FRAME_OPEN = f"<{UNTRUSTED_TAG} source="
FRAME_CLOSE = f"</{UNTRUSTED_TAG}>"

#: Any literal opening bracket for the tag, well formed or not, case-insensitive.
#: Case is folded so that a variant spelling is FOUND and then refused by the
#: exact comparison, rather than passing unseen: ``brain`` counts case-sensitively
#: so ``<UNTRUSTED-CONTENT`` is not a frame to it, but it is one to a reader, and
#: a composed render can never contain it — ``brain._escape_untrusted`` neutralises
#: every literal tag inside a quote.
_OPEN_ANY_RE = re.compile(re.escape(f"<{UNTRUSTED_TAG}"), re.IGNORECASE)

#: Any literal closing tag for it, including the ``</x >`` whitespace variants
#: ``brain._escape_untrusted``'s own ``_CLOSING_TAG_RE`` neutralises. Same
#: reasoning: found here so it can be refused, never skipped.
_CLOSE_ANY_RE = re.compile(re.escape(f"</{UNTRUSTED_TAG}") + r"\s*>", re.IGNORECASE)


def frame_fault(text: Any) -> Optional[str]:
    """``None`` when ``text``'s untrusted frames are whole; else the reason, once.

    A single ordered walk over every literal tag in the page, opens and closes
    interleaved by position, maintaining a depth. Five faults, and each one is a
    way a stored page could change the prompt's frame structure when it is
    replayed:

    * a literal ``<untrusted-content`` that is not the canonical opening — a
      half-written or misspelt tag, which a reader may still treat as a boundary;
    * an open inside an open — frames never nest, and both
      ``brain._frames_balanced`` and ``toolkit._frames_balanced_page`` are
      written on that premise, so a nested pair passes their counting and breaks
      their meaning;
    * a closing tag that is not exactly :data:`FRAME_CLOSE` — a case or
      whitespace variant that ``brain`` would not count but a reader would;
    * a close with no open before it — the state a page beginning inside a quote
      would have;
    * an open still unclosed at the end — the state ``brain._drop_half_frame``
      exists to repair inline, and the one a ``_fit_text`` fragment carries.

    The two scans cannot overlap and so cannot double-count: ``<untrusted-content``
    needs ``<`` followed by ``u``, and a closing tag has ``<`` followed by ``/``.

    Returns the FIRST fault, with the character offset, because a reason is for a
    log line and a caller that has to fix one thing; the value is a string rather
    than a bool for the same reason ``sweep``'s report distinguishes ``swept``
    from ``removed`` — "refused" and "refused because" are not the same answer.

    Never raises: a non-string is itself a fault, reported as one.
    """
    if not isinstance(text, str):
        return f"not text: {type(text).__name__}"

    events: list[tuple[int, int, str]] = []
    # 0/1 in the sort key, not the word: a close and an open cannot share a
    # position, but sorting tuples that contain a str and an int must not be able
    # to depend on the strings either.
    events.extend((m.start(), 0, m.group(0)) for m in _OPEN_ANY_RE.finditer(text))
    events.extend((m.start(), 1, m.group(0)) for m in _CLOSE_ANY_RE.finditer(text))
    events.sort()

    depth = 0
    for pos, kind, literal in events:
        if kind == 0:
            if not text.startswith(FRAME_OPEN, pos):
                return (f"character {pos}: a literal {literal!r} that is not the "
                        f"frame opening {FRAME_OPEN!r}")
            if depth:
                return (f"character {pos}: a frame opens inside another one; "
                        "frames never nest")
            depth += 1
        else:
            if literal != FRAME_CLOSE:
                return (f"character {pos}: the closing tag is {literal!r}, not "
                        f"{FRAME_CLOSE!r}")
            if depth == 0:
                return f"character {pos}: a frame closes before one opens"
            depth -= 1

    if depth:
        return "a frame is still open at the end of the page"
    return None


# ── the store ────────────────────────────────────────────────────────────────

def put(content: Union[str, bytes], *, owner: Any,
        root: Union[str, Path, None] = None) -> Optional[str]:
    """Store ``content`` for ``owner`` and return its locator, or ``None``.

    ``None`` means the spill did not happen and the caller keeps whatever it was
    going to spill. That is the only failure mode: this function does not raise,
    for any reason short of forgetting the ``owner`` keyword — which is a
    ``TypeError`` from the interpreter before the body runs, deliberately, for
    the reason ``fs_policy.checked_workbook_path`` made ``owner`` required.

    **A page whose untrusted frames are not whole is one of those refusals.** See
    the framing-invariant section above for what that does and does not prove:
    ``brain`` asserts this over an inline render at the composition site, a spill
    is replayed into a prompt a turn later, and until this check existed nothing
    on the spill path asked the question. Bytes are decoded with ``replace`` for
    the check ALONE — a non-UTF-8 spill is stored exactly as handed over, and the
    substitution character cannot forge or hide a tag.
    """
    try:
        if isinstance(content, str):
            data = content.encode("utf-8")
            page = content
        elif isinstance(content, (bytes, bytearray, memoryview)):
            data = bytes(content)
            page = data.decode("utf-8", "replace")
        else:
            log.warning("spill refused: content is %s, not text or bytes",
                        type(content).__name__)
            return None

        cap = max_bytes()
        if len(data) > cap:
            log.warning("spill refused: %d bytes over the %d-byte ceiling",
                        len(data), cap)
            return None

        fault = frame_fault(page)
        if fault is not None:
            log.warning("spill refused: its <%s> frames are not whole (%s). A "
                        "stored page is replayed into a prompt verbatim, so it "
                        "must satisfy the invariant brain._frames_balanced holds "
                        "over an inline render. Spill the composed render, not a "
                        "raw payload and not a _fit_text fragment.",
                        UNTRUSTED_TAG, fault)
            return None

        key = _owner_key(owner)
        if key is None:
            log.warning("spill refused: no owner (%r)", owner)
            return None

        base = Path(root) if root is not None else spill_root()
        if base is None:
            return None

        directory = base / key
        if not _ensure_dir(directory):
            return None

        for _ in range(PUT_ATTEMPTS):
            locator = new_locator()
            if _write_exclusive(directory / locator, data):
                return locator

        log.warning("spill refused: %d locators in a row already existed",
                    PUT_ATTEMPTS)
        return None
    except Exception as exc:  # noqa: BLE001 — the guarantee is absolute
        log.warning("spill failed (%s: %s)", type(exc).__name__, exc)
        return None


def read_bytes(locator: Any, *, owner: Any,
               root: Union[str, Path, None] = None) -> Optional[bytes]:
    """The bytes of ``locator`` for ``owner``, or ``None``.

    Reads and nothing else. It does not create the root, does not create the
    owner directory, does not register anything and does not adopt anything — the
    2026-08-24 measurement of what happens when a read performs a write is in
    ``identity.may_adopt_unregistered_upload``: a second owner ``GET``s an
    unregistered id, becomes its owner, and locks the uploader out of their own
    file.

    Another owner's locator is a miss, not a refusal, because the path derived
    from their owner key is simply not there.
    """
    try:
        path = spill_path(locator, owner=owner, root=root)
        if path is None:
            return None

        # A symlink planted under the spill root as ``sp_…`` is the one way a
        # valid locator could name a file outside it. ``fs_policy.is_path_under``
        # compares realpaths, so a link out of the owner directory fails here
        # while an ordinary file passes.
        if not fs_policy.is_path_under(path, path.parent):
            log.warning("spill %s does not resolve inside its own directory — "
                        "refusing to read it", path.name)
            return None

        size = path.stat().st_size
        cap = max_bytes()
        if size > cap:
            log.warning("spill %s is %d bytes, over the %d-byte ceiling — "
                        "refusing to read it", path.name, size, cap)
            return None
        return path.read_bytes()
    except FileNotFoundError:
        # Not a failure: an expired, swept or foreign locator. The caller says
        # "no such result" and the model asks for it again.
        return None
    except Exception as exc:  # noqa: BLE001 — the guarantee is absolute
        log.warning("could not read spill (%s: %s)", type(exc).__name__, exc)
        return None


def read(locator: Any, *, owner: Any,
         root: Union[str, Path, None] = None) -> Optional[str]:
    """The text of ``locator`` for ``owner``, or ``None``. Reads and nothing else."""
    raw = read_bytes(locator, owner=owner, root=root)
    if raw is None:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        # Everything this module writes is UTF-8, so this is corruption rather
        # than an encoding question. Say so, and hand back what is there instead
        # of turning a stored result into an exception.
        log.warning("spill is not valid UTF-8 — decoding with replacement")
        return raw.decode("utf-8", "replace")


def info(locator: Any, *, owner: Any,
         root: Union[str, Path, None] = None) -> Optional[dict]:
    """Size and mtime for ``locator``, or ``None`` if it is not there.

    Enough for a caller to decide whether to read it and for a sweep to decide
    whether to keep it, without either of them reconstructing the layout.
    """
    try:
        path = spill_path(locator, owner=owner, root=root)
        if path is None:
            return None
        st = path.stat()
        return {"locator": str(locator), "path": str(path),
                "bytes": st.st_size, "mtime": st.st_mtime}
    except FileNotFoundError:
        return None
    except Exception as exc:  # noqa: BLE001 — the guarantee is absolute
        log.warning("could not stat spill (%s: %s)", type(exc).__name__, exc)
        return None


# ── the sweep ────────────────────────────────────────────────────────────────
#
# THE TTL BELOW IS A JUDGEMENT, NOT A MEASUREMENT. READ THIS BEFORE QUOTING IT.
# ----------------------------------------------------------------------------
# What IS measured is the size of one spill: the Wave-2 survey put a rendered
# tool result between roughly 4 KB and 140 KB, and ``sweep_changes`` at twenty
# changes at 138,722 chars (their numbers, not this unit's).
#
# What is NOT measured — by the survey, by this unit, or by anything in the tree
# — is **the rate**. Spills per day is turns/day × overrunning-tool-calls/turn,
# and the only database that could answer it lives on the VPS, outside this
# worktree. Checked here on 2026-08-28: ``ls ai-svc/data/*.sqlite3`` answers
# "No such file or directory". So :data:`DEFAULT_MAX_AGE_S` is a DEFENSIBLE
# DEFAULT and nothing more. Do not cite it as a finding, and do not read the
# disk figures below as observations — they are arithmetic on an assumption.
#
# THE ONE MULTIPLICATION THAT CLOSES THIS, once the rate is known::
#
#     worst-case bytes on disk = spills_per_day × (max_age_s / 86400) × 140 KB
#
#     at the 7-day default:      50/day →   ~49 MB
#                               200/day →  ~196 MB
#                             1,000/day →  ~980 MB
#
# and the query that produces the left-hand factor, on the production database::
#
#     SELECT date(created_at) AS d, count(*) FROM messages
#      WHERE role = 'assistant' GROUP BY d ORDER BY d DESC LIMIT 30;
#
# multiplied by the number of recalc-class tool calls per turn that overrun.
# (NOT by 4/26. The survey's "4 of 26 tools overrun the real budget" is a
# property of the tool SET; what decides the rate is how often those four are
# the ones called.)
#
# WHY DAYS, AND NOT THE 1 HOUR / 24 HOURS ITS NEIGHBOURS USE
# ----------------------------------------------------------
# ``uploads_store.sweep_incoming`` reaps ``.part`` files after 1 h and
# ``conversations.cleanup_old_checkpoints`` reaps checkpoints after 24 h. Both
# are far shorter than this and both are right, because what they collect is
# referenced by NOBODY once the request that made it has ended.
#
# A spill is the opposite: its whole purpose is that a locator handed to the
# model in turn N is spent in a LATER turn. How much later is bounded by how
# long the locator survives in the conversation, and that is durable — the carry
# is a SQLite column (``conversations.carry_json``, read back by
# ``conversations.get_carry``), so it outlives the process, a redeploy and a
# night. An hours-scale TTL would expire spills the model still holds names for,
# and the user would pay 55 s of LibreOffice to re-measure something that was on
# disk yesterday. Seven days covers "the client came back to this thread next
# week" without covering "forever".
#
# The degradation when a locator HAS expired is deliberately the cheap one: the
# read is a miss, the caller says "no such result", the tool runs again. A stale
# locator never yields a wrong number, only a slow turn.
#
# THE 84:1 AGAINST THE CARRY — MEASURED, AND IT IS NOT THE NUMBER IT LOOKS LIKE
# -----------------------------------------------------------------------------
# ``DEFAULT_MAX_AGE_S`` is 604,800 s and ``brain.CARRY_TTL_S`` is 7,200 s, a ratio
# of exactly 84.0 — and a stored page is full of ``[ref]`` brackets that only mean
# anything while the ledger can still resolve them. The obvious reading is that a
# locator recovered on day 6 comes back citing ids that died on hour 2. **That
# reading is wrong, and the two numbers are not commensurable.** Measured on this
# worktree, 2026-08-29, against a throwaway SQLite database
# (``PLATFORM_TESTING=1 PLATFORM_DB_PATH=<tmp>``; one conversation, one assistant message
# carrying ``ledger=[{"ref_id": "d4f1a2b3c9", "value": 15.0}]``):
#
#   * ``CARRY_TTL_S`` is an **in-process cache eviction interval**, not a ref
#     lifetime. Ageing the entry past it and calling ``brain._evict_carry()``
#     leaves ``brain._CARRY == {}`` and ``brain._CARRY_LOADED == set()`` — and the
#     very next ``brain.carried_refs(cid)`` still returns ``d4f1a2b3c9`` with
#     value 15.0, rebuilt from the database by ``_merge_carry_from_db`` →
#     ``conversations.conversation_refs``. That query
#     (``conversations.py:1380``) has **no date predicate of any kind**: it is
#     ``SELECT ledger_json FROM messages WHERE conversation_id = ? AND role =
#     'assistant' ORDER BY id ASC``. Nothing ages a ref out.
#   * What retires a ref is ``CARRY_MAX_REFS = 400``, and it is a **count**.
#     Measured by minting refs into the same thread and re-reading after
#     ``_drop_process_copy``: at 400 refs in the conversation the day-0 ref still
#     resolves; at 401 it does not. No clock is consulted.
#
# So the comparison worth making is not 604,800 s against 7,200 s. It is
# **604,800 seconds of disk against 400 refs of ledger** — a duration against a
# cardinality, which is why the ratio is meaningless and why it must not be
# "fixed" by moving this constant. Shortening the TTL toward the carry's would
# expire spills whose refs are still perfectly resolvable: strictly worse at the
# one thing this store does, in exchange for nothing.
#
# THE DIVERGENCE IS THEREFORE REAL, AND IT IS THIS, WRITTEN DOWN AS A DIVERGENCE
# ------------------------------------------------------------------------------
# A page recovered from a locator carries ``[ref]`` ids that resolve **iff fewer
# than ``CARRY_MAX_REFS`` further refs have been minted in that conversation since
# it was written** — not iff it is younger than the TTL. The two bounds are
# independent, and either can bite first:
#
#   * a quiet thread resumed next week: the TTL bites, the refs would have been
#     fine. Cost: one re-measurement, which is the cheap degradation above.
#   * a busy thread inside one afternoon: 400 refs is reachable well inside the
#     7 days — a ``sweep_changes`` over twenty changes is the shape that mints
#     them in bulk — so the page survives and its oldest ids do not. Cost: a
#     bracket that resolves to ``[?]``, which ``brain``'s own carry comment
#     (``brain.py``, above ``CARRY_CONVERSATIONS``) states is COUNTED in
#     ``unresolved_citations`` rather than silently dropped. **A stale ref is a
#     counted miss, never a wrong number** — the same guarantee the expired
#     locator has, one layer up.
#
# NOT MEASURED, and therefore not asserted: how often either bound is reached in
# production. That needs the same turns/day figure the arithmetic above needs and
# the same database this worktree does not have. The pair to watch, when it is
# available, is ``unresolved_citations`` in ``GET /ops/turns`` against the count
# of ``read_result`` calls — a rise in the first that tracks the second is this
# divergence being paid, and it is the only evidence that would justify raising
# ``PLATFORM_BRAIN_CARRY_MAX_REFS`` (that is the knob; this TTL is not).
#
# THE TTL RUNS FROM WRITE, NOT FROM LAST READ, and that is a choice
# -----------------------------------------------------------------
# ``read``/``read_bytes`` do not touch the file, so a spill expires N seconds
# after it was WRITTEN however often it is read. The alternative — refreshing
# mtime on read — makes a spill the model keeps citing immortal, which is the
# unbounded store this sweep exists to prevent. Bounded and occasionally
# re-measured beats unbounded and always warm.
#
# WHEN IT RUNS, AND THE GAP THAT LEAVES — stated, not hidden
# ----------------------------------------------------------
# ``main._drain_blob_gc`` calls this at startup, the hook the blob GC and
# ``sweep_incoming`` already share. **A process that never restarts therefore
# never collects.** That gap is real and is left open deliberately: closing it
# costs a second daemon thread in a container measured at ~3.9 GiB of 8, spent
# to defend against a growth rate nobody has measured. The arithmetic above is
# what decides whether that is worth it, and it cannot be done from this
# worktree. If it is, the change is one call from ``backup.start_scheduler``'s
# existing daily loop — a thread that already exists — not a new one.

#: Environment name for the TTL, in seconds. Blank is ABSENT — see :func:`_env`.
ENV_MAX_AGE = "PLATFORM_SPILL_MAX_AGE_S"

#: Seven days. A DEFAULT, not a measurement — the long comment above says what
#: was and was not measured, and what to multiply once the rate is known.
DEFAULT_MAX_AGE_S = 7 * 24 * 3600


def max_age_s() -> float:
    """The TTL in seconds. A spill older than this is collected.

    Same blank-is-absent rule as :func:`max_bytes`, and the same refusal of a
    nonsensical value: a negative TTL would mean "collect everything the instant
    it is written", which is a store that silently eats results, so it falls back
    to the default and says so in the log. **Zero is honoured**, because
    ``PLATFORM_SPILL_MAX_AGE_S=0`` is the only way an operator can say "collect
    everything now" on purpose, and a switch that refuses to turn all the way is
    a switch people work around.
    """
    raw = _env(ENV_MAX_AGE)
    if not raw:
        return float(DEFAULT_MAX_AGE_S)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        log.warning("%s=%r is not a number — using %d s", ENV_MAX_AGE, raw,
                    DEFAULT_MAX_AGE_S)
        return float(DEFAULT_MAX_AGE_S)
    if value < 0:
        log.warning("%s=%s is negative — using %d s", ENV_MAX_AGE, raw,
                    DEFAULT_MAX_AGE_S)
        return float(DEFAULT_MAX_AGE_S)
    return value


def _sweepable_root(root: Union[str, Path, None]) -> Optional[Path]:
    """The root :func:`sweep` may delete inside, or ``None``.

    :func:`spill_root` already refuses a root inside the uploads tree, but this
    is the function that DELETES, and it accepts an explicit ``root=`` that goes
    straight around that refusal. A guard present only on the path where it
    happened to be cheap is deny-by-enumeration — the shape that left nineteen
    routes unguarded on 2026-08-24 — so the containment question is asked again
    here, against the value that is actually about to be walked.

    Both directions are refused, because both are ways to reach a workbook:

    * the sweep root at or **under** the uploads root — a spill store inside the
      uploads tree, which :func:`spill_root` already refuses for its own
      reasons;
    * the uploads root at or under the **sweep** root — pointing
      ``PLATFORM_SPILL_DIR`` at ``data/`` would put ``data/uploads`` inside the walk.

    Neither refusal is what makes the sweep safe on its own: it only ever
    unlinks a name matching :data:`LOCATOR_RE` inside a directory matching
    :data:`OWNER_DIR_RE`, so a workbook is not a candidate even when the walk
    reaches one. This is the second lock on that door, and it is here because
    the first one is a naming convention.
    """
    base = Path(root) if root is not None else spill_root()
    if base is None:
        return None
    guard = uploads_root() or FALLBACK_UPLOADS_ROOT
    if fs_policy.is_path_under(base, guard) or fs_policy.is_path_under(guard, base):
        log.critical(
            "refusing to sweep %s: it and the uploads root %s contain one "
            "another. A sweep must not be able to reach a workbook.", base, guard)
        return None
    return base


def _remove_expired(directory: Path, cutoff: float, report: dict) -> None:
    """Unlink the expired spills in one owner directory. Never raises.

    ``os.scandir`` with ``follow_symlinks=False`` on both predicates, so a
    symlink named ``sp_…`` is not a file, is counted ``foreign`` and is left
    exactly where it is. That is the safe direction: this function then cannot
    unlink anything through a link, and the question of what the link pointed at
    never has to be answered. It is also the only choice testable on the machine
    this was written on — ``os.symlink`` measured ``OSError [WinError 1314]``,
    no privilege, for this user on 2026-08-28. On the canonical Linux gate the
    branch is reachable and the same answer is still the right one.
    """
    try:
        # ``with``, not a bare ``list(os.scandir(...))``. The iterator holds an
        # open directory handle, and on Windows an open handle on a directory is
        # enough to make the ``rmdir`` that follows in :func:`sweep` fail. Bare
        # ``list()`` happens to work under CPython refcounting; relying on that
        # is relying on an implementation detail to release a lock.
        with os.scandir(directory) as it:
            entries = list(it)
    except OSError as exc:
        report["errors"] += 1
        log.debug("could not list %s (%s)", directory, exc)
        return

    for entry in entries:
        try:
            if not entry.is_file(follow_symlinks=False) or not is_locator(entry.name):
                report["foreign"] += 1
                continue
            st = entry.stat(follow_symlinks=False)
            if st.st_mtime > cutoff:
                report["kept"] += 1
                continue
            size = st.st_size
            if uploads_store.unlink_name(Path(entry.path)):
                report["removed"] += 1
                report["bytes"] += size
            else:
                report["errors"] += 1
        except Exception as exc:  # noqa: BLE001 — one bad entry, not the directory
            # Deliberately wider than ``OSError``. ``uploads_store.unlink_name``
            # catches ``FileNotFoundError`` and ``PermissionError`` on its first
            # attempt and lets every other ``OSError`` out, and this module's
            # stated guarantee is absolute rather than "for the errors we
            # thought of". One unreadable file must cost that file, never the
            # rest of the owner's directory.
            report["errors"] += 1
            log.debug("could not sweep %s (%s)", entry.path, exc)


def _is_empty_dir(directory: Path) -> bool:
    """Whether ``directory`` has no entries at all. ``False`` if it cannot be told."""
    try:
        with os.scandir(directory) as it:
            for _ in it:
                return False
        return True
    except OSError:
        return False


def sweep(*, root: Union[str, Path, None] = None,
          older_than_s: Optional[float] = None,
          now: Optional[float] = None) -> dict:
    """Collect spills older than the TTL. Returns a report; never raises.

    ``older_than_s`` overrides :func:`max_age_s` and ``now`` overrides the
    clock, so the boundary is testable without sleeping. ``root`` is for tests
    and is re-checked by :func:`_sweepable_root` before anything is unlinked.

    What it removes: a **regular file** whose name matches :data:`LOCATOR_RE`,
    inside a **directory** whose name matches :data:`OWNER_DIR_RE`, directly
    under the root, older than the TTL — and an owner directory left empty once
    that is done. Nothing else, ever. It does not recurse past those two levels,
    it never calls ``rmtree``, and anything it does not recognise is counted in
    ``foreign`` and left where it is rather than tidied away. A store that
    quietly deletes what it did not write is worse than one that grows.

    Report keys: ``swept`` — ``True`` only when the store was actually walked.
    ``False`` means nothing was even looked at (no root, a refused root, a root
    that is not a directory, a root that could not be listed), which is NOT the
    same as "nothing was expired" and must never be allowed to read as it: those
    two are exactly the pair that lets a collector which has stopped collecting
    go unnoticed. An empty or never-created store is ``True`` with zero removed,
    because that one really is a clean sweep. Then ``root``, ``max_age_s``,
    ``owner_dirs``, ``removed``, ``bytes``, ``kept``, ``dirs_removed``,
    ``foreign``, ``errors``. ``removed`` and ``kept`` count spill files;
    ``foreign`` counts everything else seen and deliberately spared.
    """
    report: dict = {"swept": False, "root": None, "max_age_s": None,
                    "owner_dirs": 0, "removed": 0, "bytes": 0, "kept": 0,
                    "dirs_removed": 0, "foreign": 0, "errors": 0}
    try:
        base = _sweepable_root(root)
        if base is None:
            return report
        report["root"] = str(base)

        age = max_age_s() if older_than_s is None else float(older_than_s)
        report["max_age_s"] = age
        cutoff = (time.time() if now is None else float(now)) - age

        if not base.exists():
            # Nothing has ever been spilled. That is a swept store with nothing
            # in it, not a failure, and it must not read as one.
            report["swept"] = True
            return report
        if not base.is_dir():
            # Something is at the root's name and it is not the store. Not
            # "empty" — ``swept`` stays False, because a broken store reporting
            # a clean sweep is how a collector that has stopped collecting goes
            # unnoticed for a year.
            report["errors"] += 1
            log.warning("the spill root %s exists and is not a directory — "
                        "nothing was collected", base)
            return report

        try:
            # Materialised, and the handle closed, before anything is unlinked:
            # the tree is being modified underneath, and a live iterator over a
            # directory that is changing is undefined on some filesystems.
            with os.scandir(base) as it:
                top = list(it)
        except OSError as exc:
            report["errors"] += 1
            log.warning("could not list the spill root %s (%s)", base, exc)
            return report

        report["swept"] = True
        for entry in top:
            try:
                if not entry.is_dir(follow_symlinks=False) \
                        or not is_owner_dir(entry.name):
                    report["foreign"] += 1
                    continue
                report["owner_dirs"] += 1
                directory = Path(entry.path)
                _remove_expired(directory, cutoff, report)
                if _is_empty_dir(directory):
                    # ``rmdir``, never ``rmtree``: if anything at all is still in
                    # there the directory stays, and a race that puts a file back
                    # between the check and the call loses the rmdir, not the file.
                    try:
                        directory.rmdir()
                        report["dirs_removed"] += 1
                    except OSError:
                        pass
            except Exception as exc:  # noqa: BLE001 — one bad owner, not the store
                report["errors"] += 1
                log.debug("could not sweep %s (%s)", entry.path, exc)
        return report
    except Exception as exc:  # noqa: BLE001 — a sweep failure is never an error
        report["errors"] += 1
        log.warning("spill sweep failed (%s: %s)", type(exc).__name__, exc)
        return report

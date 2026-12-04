#!/usr/bin/env python3
"""Verify that every reference from code to a document still resolves, and that the live
documents agree about the identity header.

WHY THIS EXISTS
---------------
This repository cites documents from code in three ways, and only the first survives
an ordinary filename search:

  1. by PATH        - "docs/phpp-graph.md"
  2. by LINE NUMBER - a document plus "lines 1743-1863", at the comment that cites it
  3. by PROSE LABEL - "Test 6 (2026-08-21)" inside the comment explaining a constant

Kind 3 is why an ordinary link checker is not enough. Measured 2026-08-27, before this
file existed to quote the name back:

    grep for the document's basename  in ai-svc/**/*.py  ->   0 hits
    grep "Test 6"                     in ai-svc/**/*.py  ->  14 hits

An audit called that document an orphan and proposed archiving it. `brain.py` quotes its
measured `-25.15` as the rationale for a ranking rule, and that value existed in exactly
two files in this repository.

Kind 2 is why the gate exists at all: a line citation is falsified by an **edit**, not a
move. Inserting one line near the top of a cited document detaches a production constant
from its only evidence, with no test, no build and no linter noticing.

Kind 3 cannot be verified mechanically - it names a document by what it is rather than
where it is - so it is inventoried and printed, never enforced.

There is a fourth check here that is not about links at all, and it is here because it has
the same failure shape: a **claim in prose that is falsified by an edit somewhere else**,
with no test, build or linter that would notice. Every live Markdown document that says
what `PLATFORM_OWNER_HEADER` equals must name the header the running deployment is configured
with (`infra/docker-compose.prod.yml`). That variable is the platform's whole
authorisation model - there is no login - so a document that names the wrong one is an
outage or a leak, not a typo. The block headed "Kind 4" below carries the measurement and
the exact boundary of what is checked.

WHAT THIS GATE PROMISES, PRECISELY
----------------------------------
It checks the citation forms listed under ACCEPTED SYNTAX. It does **not** discover every
conceivable way to write a citation, and deliberately does not try: widening the surface
to catch shapes nobody writes costs red builds on prose people do write. Treat this list
as the house citation format. If you need a form that is not here, add it here first.

ACCEPTED SYNTAX (written with a placeholder path on purpose - a real one here would make
this docstring a citation, and the gate would check its own examples)
    path/to/doc.md, line 875
    path/to/doc.md, lines 1743-1863       (hyphen, en-dash, em-dash, or "to"/"through")
    path/to/doc.md, lines 5, 9, 20-30     (comma / semicolon / "and" lists)
    path/to/doc.md:875
    path/to/doc.md:1743-1863
A bare basename works only when exactly one tracked file carries it.

NOT CHECKED, deliberately:
    "line 875 of x.md"      "x.md L1743-L1863"      "x.md#L1743"
    "x.md (lines 1-10)"     "x.md, at line 5"       "x.md ll. 5-9"
    positional citations into .py/.ts source
The "x.md SS 9" section form is folded into the kind-3 inventory instead, so a mover is
told about it without CI being able to fail on it.

    python ai-svc/scripts/check_doc_references.py
    python ai-svc/scripts/check_doc_references.py --list-fragile
"""
from __future__ import annotations

import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

SCAN_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".md", ".yml", ".yaml", ".json", ".sh", ".toml", ".ini"}
SKIP_PARTS = ("node_modules", ".venv", "__pycache__", "data/knowledge/vectors", "data/knowledge/chunks.jsonl")

#: Kind 1 - a documentation path written out. The trailing (?![\w]) matters: without it
#: "chunks.jsonl" matches as "chunks.json" and the checker invents broken references that
#: are really one missing letter in its own regex.
_PATH_RE = re.compile(
    r"(?<![\w/.-])((?:docs|infra|\.claude|bodye_extracted_data|data/knowledge)/[\w./+ -]*?\.(?:md|json))(?![\w])")

#: Build-time intermediates: `.gitignore` excludes these, so absence is correct.
GENERATED_PREFIXES = ("data/knowledge/normalized/", "data/knowledge/raw/")

# -- Kind 2 -------------------------------------------------------------------
#
# TWO cheap patterns, anchor-first, rather than one obvious one. The obvious form
#     ([\w./+-]+\.md)[,\s]+lines?\s+(\d+)...
# cost 140.86 s over this repository's 35.9 M characters to find 6 matches - 99.5% of a
# 3m49s CI step - because the greedy leading class backtracks at every long word/dot/slash
# run. Inverted, the whole gate runs in about one second.
#
# Every constraint below was put there by a REPRODUCED failure. Read before relaxing:
#
#  * NO re.I on the anchor. With it, a sentence-initial "Lines 1-400" two lines below an
#    unrelated filename became a citation: `\s` spans newlines, and case-folding made
#    ordinary English an anchor.
#  * The separator is a comma-plus-space or a single space, NOT `[,;:\s]+`. The wider form
#    accepted six shapes of real prose, including this repository's own house style: a
#    backticked filename, a comma, then "lines N-M of the compose file" describing a
#    DIFFERENT file. Median tracked .md here is 222 lines, so a spurious high line number
#    would go red against 77% of them.
#  * The filename class KEEPS the directory. Dropping it fed bare basenames to a
#    first-wins lookup: `README.md` names 12 tracked files here (32 to 335 lines), so a
#    correct citation past line 32 went red while a broken citation into the 66-line
#    `00-INDEX.md` passed against the 106-line one. It failed both ways at once.
#  * The left lookbehind stops a clipped window matching a filename SUFFIX
#    ("notes-README.md" resolving as "README.md").
#  * Ranges are parsed WHOLE and validated against the maximum. Taking the second number
#    without validating it meant "lines 1,743-1,863" parsed as "lines 1" and asserted the
#    file had at least 1 line - while being counted among the citations reported as
#    checked. That is worse than missing it.
_LINE_ANCHOR_RE = re.compile(
    r"lines?\s+(\d[\d,]*)"
    r"(?:\s*(?:[-–—]|to|through)\s*(\d[\d,]*))?"
    r"((?:\s*(?:,|;|and)\s*\d[\d,]*(?:\s*[-–—]\s*\d[\d,]*)?)*)")

_MD_BEFORE_RE = re.compile(
    r"(?<![\w./+-])((?:[\w.+-]+/)*[\w.+-]+\.md)[\"'`)\]]*(?:,[ \t]{0,2}|[ \t])$")

#: The colon form. Sixteen of these were live in the tree and never examined by either the
#: original detector or its first rewrite, while the summary line claimed every line
#: citation resolved. The physics deep-dive cites the oracle README at three separate
#: line ranges into a FIFTY-line file: deleting two lines from its end falsifies all three.
#:
#: Anchor-first for the SAME reason as the line form. Written as one pattern,
#:     ((?:[\w.+-]+/)*[\w.+-]+\.md):(\d+)
#: has a nested quantifier over a 35.9 M-character corpus and took the whole gate back to
#: 139.72 s - measured, after the first rewrite had already brought it to 0.96 s. So: find
#: the cheap literal ".md:<digit>" first, then recover the filename from a bounded window.
_COLON_ANCHOR_RE = re.compile(r"\.md:(\d[\d,]*)(?:\s*[-–—]\s*(\d[\d,]*))?(?![\d\w])")
#: The filename ending exactly at the anchor. Bounded window, so no nested-quantifier risk.
_MD_AT_END_RE = re.compile(r"(?<![\w./+-])([\w./+-]+)$")

# THE RULE THIS FILE KEPT LEARNING THE HARD WAY
# ---------------------------------------------
# Never write `<greedy character class>+ <rare required literal>` and scan it over the
# whole corpus. At every position the class can start, the engine consumes a long run and
# then backtracks one character at a time looking for the literal that is not there. Over
# 35.9 M characters that is quadratic. It happened THREE times in this one file - the
# original line-citation regex (140.86 s), the colon form (139.72 s) and the section form
# (137.92 s) - each time measured, each time the same shape.
#
# Always invert: scan for the RARE anchor first, then recover the rest from a bounded
# window behind it. Every detector below follows that rule.

#: Kind 3 - inventoried, never enforced.
_PROSE_RE = re.compile(r"\b((?:test|iteration|sprint)\s+\d+(?:\s*\(\d{4}-\d{2}-\d{2}\))?)", re.I)
#: The section form. "§" is the rare anchor; the path is recovered from behind it.
_SECTION_ANCHOR_RE = re.compile(r"§\s*[\d.]+")
_PATH_AT_END_RE = re.compile(r"(?<![\w./+-])([\w./+-]*\.md|docs/[\w./+-]+)\s*$")

#: A filename plus its separator never spans more than this. Also bounds the worst case.
_LOOKBEHIND = 160

# -- Kind 4: the identity header ----------------------------------------------
#
# WHY A LINK CHECKER GREW A CHECK THAT IS NOT ABOUT LINKS
# -------------------------------------------------------
# `PLATFORM_OWNER_HEADER` is not a variable like the others. The platform has no login and
# deliberately never will: whichever header the proxy stamps IS the caller, so the NAME of
# that header is the entire authorisation model. `settings.OWNER_REQUIRED` defaults to
# `bool(OWNER_HEADER)` (`app/settings.py`), so an operator who copies the wrong name out of
# a document gets no warning - they get a platform where every request is 401, or, if they
# then reach for the off switch, the `ANONYMOUS` shared-tenant state `app/identity.py` calls
# worse than no identity at all. Getting this wrong is an outage or a leak, not a
# documentation defect. It belongs in a gate for the same reason the line citations do: it
# is falsified by an edit somewhere else, and nothing else in the tree would notice.
#
# Measured 2026-08-28 over the tracked tree: FOUR names were being asserted for the one
# variable - two belonging to proxies this platform is not deployed behind,
# `X-Auth-Request-Email` (`infra/Caddyfile:11`, the oauth2-proxy *forward_auth* name, i.e.
# the wrong modality of the proxy it IS deployed behind), and `X-Forwarded-Email`, which is
# the one that actually runs. Neither `tests/test_identity.py`
# nor `tests/test_owner_scoping.py` can catch a wrong name in prose - they monkeypatch the
# setting, so they pass whatever it is called. Only reading the files catches it.
#
# THE SOURCE OF TRUTH IS THE DEPLOYMENT, NOT A CONSTANT IN THIS FILE
# ------------------------------------------------------------------
# The expected value is read from `infra/docker-compose.prod.yml`, the file the live VPS
# runs (`docs/deployment.md`). Hard-coding "X-Forwarded-Email" here would make this gate
# one more document with an opinion, and the next proxy migration would leave it asserting
# the old world against a tree that had correctly moved on. If that file stops declaring the
# variable the gate FAILS rather than passing on a question it could not ask - the same rule
# `_tracked_files` learned from `git ls-files`.
#
# WHAT IT CHECKS, AND WHAT IT DOES NOT
# ------------------------------------
# Enforced on live Markdown only. That boundary is measured, not a convenience: of the 15
# claims in the tree on 2026-08-28, three sat in `tests/test_identity.py` and
# `tests/test_upload_dedup.py`, which use an arbitrary header name to prove the setting is
# honoured - a fixture is not a claim about production. A check that failed those would be
# teaching people to write worse tests.
#
# NOT checked, and a real gap someone should close rather than a decision:
#   infra/Caddyfile:11       `PLATFORM_OWNER_HEADER (X-Auth-Request-Email)` (no scanned suffix)
# Widening `SCAN_SUFFIXES` is not enough on its own -
# `.py` would pull in the fixtures above, so a `.py` rule needs a docstring/comment
# restriction first.

#: The variable whose value every live document must agree about.
_OWNER_VAR = "PLATFORM_OWNER_HEADER"

#: Where the running deployment declares it, and where the code reads it. Both are checked:
#: a gate anchored to a name nothing uses any more is a gate that cannot fail.
_PROD_COMPOSE = "infra/docker-compose.prod.yml"
_OWNER_DECL_SITE = "ai-svc/app/settings.py"

#: `(?![\w])` keeps longer variables that merely START with this name out -
#: `PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK`, and any deployment probe variable of the same
#: shape. They are different variables, whose values are not header names at all.
_OWNER_ANCHOR_RE = re.compile(_OWNER_VAR + r"(?![\w])")

#: A CLAIM, not a mention. The variable is named ~50 times in this tree and only a few of
#: those say what it equals; flagging the rest would make every honest sentence about
#: identity a build failure. Three constraints, each put here by a real line in this tree:
#:
#:  * SAME LINE ONLY - the run before the operator contains no `\n`.
#:    The deployment runbook says "...the header `PLATFORM_OWNER_HEADER` reads." and then, on
#:    the NEXT line, that "`X-Auth-Request-Email` is the name of the forward_auth
#:    modality and is **not**" used here. A window that spans the newline turns that
#:    correction into the very thing it corrects, and goes red on the most careful sentence
#:    in the runbook.
#:  * AN OPERATOR IS REQUIRED between the variable and the name, and the name must follow it
#:    immediately (bar backticks, quotes, emphasis and dashes). Proximity alone flagged a
#:    refactor plan's "...disagree about `PLATFORM_OWNER_HEADER`, and gate...".
#:  * EVERY SEGMENT OF THE NAME STARTS UPPERCASE - HTTP header casing. Without that,
#:    "Google-verified" and "reverse-proxy" are header names.
#:
#: Anchor-first, like every detector above it, and the tail match is bounded to one line, so
#: it cannot reproduce the quadratic shape this file learned about three times.
#:
#: Known and accepted limit: the copulas are English. `debe ser` in the Spanish runbooks is
#: not read - every Spanish document in this tree is archived or SUPERSEDED, so there is
#: nothing live for it to miss. Widen it here if that ever stops being true.
_OWNER_CLAIM_RE = re.compile(
    "[ \t`'\"*)\\]—–-]*"
    "(?:=|:|,|\\(|is set to|is|must be|should be|→|->|=>)"
    "[ \t`'\"*(\\[]*"
    "([A-Z][A-Za-z0-9]*(?:-[A-Z][A-Za-z0-9]*)+)")

_COMPOSE_OWNER_RE = re.compile(
    r"^[ \t]*" + _OWNER_VAR + r"[ \t]*:[ \t]*(\S+)[ \t]*$", re.M)

#: A document that says of ITSELF, in a heading, that it has been superseded. It is
#: anchored to a HEADING rather than to the word, so a CURRENT guide that says of two
#: OTHER documents that they are superseded is not exempted by mentioning them. History
#: is quoted, never corrected: a superseded guide describing a deployment that never ran
#: keeps the header name it was written with.
#:
#: Measured 2026-09-03: it matches nothing in the tree. The two guides that motivated it
#: (the Render and tailnet plans) were deleted, so this is an exemption with no current
#: subject - which means the identity-header check below is at FULL strength, not that a
#: check has gone quiet. Kept because the next superseded document needs it.
_SUPERSEDED_BANNER_RE = re.compile(
    r"^[ \t]*>?[ \t]*#{1,6}[ \t]*(?:SUPERSEDED|SUPERSEDIDO)\b", re.M | re.I)


def _production_owner_header() -> str:
    """The identity header the deployment that actually runs is configured with."""
    p = REPO / _PROD_COMPOSE
    if not p.is_file():
        raise SystemExit(
            f"check_doc_references: {_PROD_COMPOSE} is missing, so the identity header "
            f"every live document is checked against cannot be established. Refusing to "
            f"pass: a question that could not be asked is not a passing answer.")
    m = _COMPOSE_OWNER_RE.search(p.read_text(encoding="utf-8", errors="replace"))
    value = (m.group(1).strip().strip("\"'") if m else "")
    if not value:
        raise SystemExit(
            f"check_doc_references: {_PROD_COMPOSE} no longer sets {_OWNER_VAR} to a "
            f"value. Either the deployment stopped configuring identity - in which case "
            f"every document here is wrong about it - or this gate's anchor is stale. Fix "
            f"one of the two; do not delete the check.")
    if not (REPO / _OWNER_DECL_SITE).is_file() or _OWNER_VAR not in (
            REPO / _OWNER_DECL_SITE).read_text(encoding="utf-8", errors="replace"):
        raise SystemExit(
            f"check_doc_references: {_OWNER_DECL_SITE} no longer reads {_OWNER_VAR}. This "
            f"gate checks documents against a variable the code has stopped declaring, "
            f"which means it can no longer fail for the right reason. Re-point it.")
    return value


def _is_history(text: str) -> bool:
    """Whether this document is kept as history rather than maintained as guidance.

    One way to be history, and it is the document's own statement about itself: opening
    with a SUPERSEDED heading. History is quoted, never corrected.

    There used to be two more - living under `docs/history/`, or carrying that
    directory's quarantine banner. The directory was deleted on 2026-09-03 and the
    banner check that enforced it went with it, because a check whose target has
    vanished passes for the wrong reason. A branch that can no longer fire is deleted
    rather than left looking like a guard.
    """
    return bool(_SUPERSEDED_BANNER_RE.search(text[:4000]))


def _tracked_files() -> list[Path]:
    """Every tracked file worth scanning.

    The returncode check is load-bearing. Without it a git failure - "fatal: detected
    dubious ownership" when the checkout uid differs from the process uid, git absent from
    a build stage, a context without `.git` - made `git ls-files` return empty, and the
    gate printed

        checked 0 path references and 0 line citations across 0 tracked files
        OK: ...

    and exited 0 on a tree that otherwise failed. Reproduced twice. That is precisely the
    shape CLAUDE.md condemns twice over: a green checkmark that was never asked a question
    looks identical to a passing one.
    """
    r = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(
            f"check_doc_references: `git ls-files` failed with exit {r.returncode}. "
            f"This gate cannot run without it, and passing would be a lie.\n  "
            + r.stderr.strip()[:400])
    files = []
    for rel in r.stdout.splitlines():
        if any(s in rel for s in SKIP_PARTS):
            continue
        p = REPO / rel
        if p.suffix.lower() in SCAN_SUFFIXES and p.is_file():
            files.append(p)
    return files


def _line_count(path: Path) -> int:
    with path.open("rb") as fh:
        return sum(1 for _ in fh)


#: A comma means "thousands" only when exactly three digits follow it. Anything else is a
#: LIST. That distinction is not pedantry: the UX audit cited
#: two lines of a 149-line file as "4,10" - and reading
#: the comma as a thousands separator turned it into line 410 and reported a correct
#: citation as broken. Meanwhile "lines 1,743-1,863" really is 1743-1863.
_NUM_TOKEN_RE = re.compile(r"\d{1,3}(?:,\d{3})+|\d+")


def _nums(*groups) -> list[int]:
    """Every integer across the matched groups, thousands separators resolved."""
    out: list[int] = []
    for g in groups:
        if not g:
            continue
        for tok in _NUM_TOKEN_RE.findall(g):
            out.append(int(tok.replace(",", "")))
    return out


def main(argv: list[str]) -> int:
    show_fragile = "--list-fragile" in argv
    prod_owner_header = _production_owner_header()
    files = _tracked_files()
    if not files:
        print("FAIL: git ls-files returned no files. Refusing to report a pass on an empty "
              "tree - a question that could not be asked is not a passing answer.")
        return 1

    by_name: dict[str, list[Path]] = defaultdict(list)
    for f in files:
        by_name[f.name].append(f)
    line_counts: dict[Path, int] = {}

    def count(p: Path) -> int:
        if p not in line_counts:
            line_counts[p] = _line_count(p)
        return line_counts[p]

    def resolve(ref: str):
        """Candidates for a citation target, and why it is unresolvable if it is."""
        if "/" in ref:
            p = REPO / ref
            return ([p], None) if p.is_file() else ([], "path does not exist")
        c = by_name.get(ref, [])
        if len(c) > 1:
            return c, "ambiguous basename - %d tracked files carry it" % len(c)
        return c, None

    broken_paths: list[str] = []
    broken_lines: list[str] = []
    unverifiable: list[str] = []
    wrong_owner_header: list[str] = []
    owner_header_as_history: list[str] = []
    fragile: dict[str, list[str]] = defaultdict(list)
    checked_paths = 0
    checked_lines = 0
    checked_owner = 0

    def check_citation(rel_f: str, where: int, ref: str, nums: list[int], raw: str) -> None:
        nonlocal checked_lines
        if not nums:
            return
        # "lines 2026-08-27" is a date, not a range.
        if len(nums) >= 2 and 1900 <= nums[0] <= 2999 and nums[1] <= 12:
            unverifiable.append(
                "%s:%d  ->  %s %r looks like a date, not a range" % (rel_f, where, ref, raw))
            return
        need = max(nums)
        cands, why = resolve(ref)
        if why == "path does not exist":
            return          # an unknown path is not a claim about this repository
        if not cands:
            return
        if why:
            unverifiable.append("%s:%d  ->  %s line %d: %s" % (rel_f, where, ref, need, why))
            return
        target = cands[0]
        checked_lines += 1
        have = count(target)
        if have < need:
            broken_lines.append(
                "%s:%d  ->  %s line %d, but the file has %d lines"
                % (rel_f, where, target.relative_to(REPO).as_posix(), need, have))

    NL = chr(10)
    for f in files:
        rel_f = f.relative_to(REPO).as_posix()
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        for m in _PATH_RE.finditer(text):
            ref = m.group(1)
            if "*" in ref or "://" in ref or ref.startswith(GENERATED_PREFIXES):
                continue
            # A plan listing a file it intends to CREATE is not claiming it exists.
            if text[m.end(): m.end() + 10].lstrip("`\"' ").lower().startswith("(new)"):
                continue
            checked_paths += 1
            if not (REPO / ref).exists():
                broken_paths.append(
                    "%s:%d  ->  %s  (does not exist)" % (rel_f, text[:m.start()].count(NL) + 1, ref))

        for m in _LINE_ANCHOR_RE.finditer(text):
            nm = _MD_BEFORE_RE.search(text[max(0, m.start() - _LOOKBEHIND): m.start()])
            if not nm:
                continue
            check_citation(rel_f, text[:m.start()].count(NL) + 1, nm.group(1),
                           _nums(m.group(1), m.group(2), m.group(3)), m.group(0))

        for m in _COLON_ANCHOR_RE.finditer(text):
            # m.start() sits on the ".md" itself; recover the name ending there.
            nm = _MD_AT_END_RE.search(text[max(0, m.start() - _LOOKBEHIND): m.start() + 3])
            if not nm or "://" in text[max(0, m.start() - 8): m.start()]:
                continue
            check_citation(rel_f, text[:m.start()].count(NL) + 1, nm.group(1),
                           _nums(m.group(1), m.group(2)), m.group(0))

        if f.suffix == ".md" and _OWNER_VAR in text:
            history = _is_history(text)
            for m in _OWNER_ANCHOR_RE.finditer(text):
                eol = text.find(NL, m.end())
                cm = _OWNER_CLAIM_RE.match(
                    text[m.end(): eol if eol != -1 else len(text)])
                if not cm:
                    continue        # names the variable without saying what it equals
                where = "%s:%d" % (rel_f, text[:m.start()].count(NL) + 1)
                if history:
                    # Printed rather than skipped in silence: an exemption nobody can see
                    # is how a gate stops being one.
                    owner_header_as_history.append("%s  ->  %s" % (where, cm.group(1)))
                    continue
                checked_owner += 1
                if cm.group(1) != prod_owner_header:
                    wrong_owner_header.append(
                        "%s  ->  says %s, but %s sets %s"
                        % (where, cm.group(1), _PROD_COMPOSE, prod_owner_header))

        if f.suffix == ".py":
            for m in _PROSE_RE.finditer(text):
                fragile[" ".join(m.group(1).split()).lower()].append(
                    "%s:%d" % (rel_f, text[:m.start()].count(NL) + 1))
        for m in _SECTION_ANCHOR_RE.finditer(text):
            pm = _PATH_AT_END_RE.search(text[max(0, m.start() - 80): m.start()])
            if not pm:
                continue
            fragile["section citation into " + pm.group(1)].append(
                "%s:%d" % (rel_f, text[:m.start()].count(NL) + 1))

    print("checked %d path references, %d line citations and %d %s claims across %d "
          "tracked files" % (checked_paths, checked_lines, checked_owner, _OWNER_VAR,
                             len(files)))
    print("  the identity header in production is %r, read from %s"
          % (prod_owner_header, _PROD_COMPOSE))
    if owner_header_as_history:
        print("  %d claim(s) left alone as history (archived or SUPERSEDED): %s"
              % (len(owner_header_as_history), ", ".join(
                  c.split("  ->  ")[0] for c in owner_header_as_history)))

    for title, items in (("BROKEN PATH REFERENCES", broken_paths),
                         ("BROKEN LINE CITATIONS", broken_lines),
                         ("LIVE DOCUMENTS NAMING THE WRONG IDENTITY HEADER",
                          wrong_owner_header)):
        if items:
            print()
            print("%s (%d):" % (title, len(items)))
            for i in items:
                print("  " + i)

    if unverifiable:
        print()
        print("UNVERIFIABLE CITATIONS (%d) - not counted as checked, not fatal:" % len(unverifiable))
        for u in unverifiable:
            print("  " + u)

    if fragile:
        total = sum(len(v) for v in fragile.values())
        print()
        print("%d PROSE-LABEL / SECTION references in %d labels "
              "(cannot be auto-verified; update by hand when moving a document)"
              % (total, len(fragile)))
        if show_fragile:
            for label in sorted(fragile):
                sites = fragile[label]
                print("  %r  x%d" % (label, len(sites)))
                for s in sites[:6]:
                    print("      " + s)
                if len(sites) > 6:
                    print("      ... and %d more" % (len(sites) - 6))
        else:
            print("  (re-run with --list-fragile to see them)")

    n = len(broken_paths) + len(broken_lines) + len(wrong_owner_header)
    if n:
        print()
        print("FAIL: %d problem(s)." % n)
        return 1
    print()
    print("OK: every documentation path resolves; every citation in the accepted syntax "
          "(see the module docstring) resolves; every live document names the identity "
          "header the deployment is configured with.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

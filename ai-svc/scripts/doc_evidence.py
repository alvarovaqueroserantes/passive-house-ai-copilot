#!/usr/bin/env python3
"""Gather, deterministically, the evidence that says whether a document is really unused.

WHY THIS EXISTS
---------------
A documentation audit proposed archiving 89 files after checking whether anything
referenced them by name. That check is not sufficient, and the shortfall was measured:

    grep for its basename  in ai-svc/**/*.py  ->   0 hits   <- measured 2026-08-27,
                                                    before THIS file quoted the name
    grep "Test 6"          in ai-svc/**/*.py  ->  14 hits

Code cites documents in three ways, and only the first survives a basename search:

  * by PATH        - "docs/phpp-graph.md"
  * by PROSE LABEL - "Test 6 (2026-08-21)", "Iteration 3", "S13-P3"
  * by CONTENT     - quoting a number the document is the only record of. `brain.py`
                     carries "-25.15" as the rationale for a ranking rule; that value
                     appeared in exactly two files in the repository, and one of them
                     was the document proposed for archiving.

So this tool searches for all three, and reports which of a document's distinctive
values appear NOWHERE ELSE — the ones that die with it. It makes no judgement; it
produces the evidence a reviewer needs in order to make one.

    python ai-svc/scripts/doc_evidence.py docs/phpp-graph.md
    python ai-svc/scripts/doc_evidence.py --batch paths.txt --json out.json
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCAN_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".md", ".yml", ".yaml", ".json", ".sh", ".toml", ".ini", ".txt"}
SKIP_PARTS = ("node_modules", ".venv", "__pycache__", "data/knowledge/vectors", "data/knowledge/chunks.jsonl")

#: A decimal with >=2 fractional digits is a measurement, not a version or a count.
_NUM_RE = re.compile(r"(?<![\w.])(-?\d+\.\d{2,})(?![\w.])")
#: PHPP cell coordinates: Sheet!A1, Verification!I36, U-values!R99.
_CELL_RE = re.compile(r"\b([A-Z][\w-]{2,20}![A-Z]{1,3}\d{1,4})\b")
#: Sprint / phase identifiers used as cross-references in code comments.
_SPRINT_RE = re.compile(r"\b(S\d{1,2}-[A-Z]\d{1,2})\b")
#: German PHPP named ranges — long, distinctive, and load-bearing.
_NAMED_RE = re.compile(r"\b([A-ZÄÖÜ][a-zäöüß]+(?:_[A-ZÄÖÜ][a-zäöüß]+){2,})\b")


def _corpus() -> list[tuple[str, str]]:
    out = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True).stdout
    files = []
    for rel in out.splitlines():
        if any(s in rel for s in SKIP_PARTS):
            continue
        p = REPO / rel
        if p.suffix.lower() in SCAN_SUFFIXES and p.is_file():
            try:
                files.append((rel, p.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                pass
    return files


def _prose_labels(rel: str) -> list[str]:
    """Prose forms a comment might use to name this document."""
    stem = Path(rel).stem
    out = {stem}
    m = re.search(r"TOTAL-test-(\d+)", stem)
    if m:
        out |= {f"test {m.group(1)}", f"Test {m.group(1)}"}
    m = re.search(r"(Thinking|Prompt \+ tools|Answer) Iteration (\d+)", stem)
    if m:
        out |= {f"iteration {m.group(2)}", f"Iteration {m.group(2)}"}
    m = re.match(r"(\d{2})-", stem)
    if m:
        out.add(f"sprint {int(m.group(1))}")
    return sorted(out)


def examine(rel: str, corpus: list[tuple[str, str]]) -> dict:
    path = REPO / rel
    if not path.exists():
        return {"path": rel, "error": "does not exist"}
    try:
        body = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        body = ""

    base = Path(rel).name
    stem = Path(rel).stem

    path_hits, label_hits = [], defaultdict(list)
    for other, text in corpus:
        if other == rel:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if base in line or (len(stem) > 8 and stem in line):
                path_hits.append(f"{other}:{i}")
        for label in _prose_labels(rel):
            if len(label) < 5:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if label in line:
                    label_hits[label].append(f"{other}:{i}")

    # Distinctive values this document contains.
    tokens = set()
    for rx in (_NUM_RE, _CELL_RE, _SPRINT_RE, _NAMED_RE):
        tokens |= set(rx.findall(body))
    tokens = {t for t in tokens if len(str(t)) >= 4}

    shared, unique = defaultdict(list), []
    for tok in sorted(tokens):
        found = []
        for other, text in corpus:
            if other == rel:
                continue
            if tok in text:
                found.append(other)
            if len(found) >= 4:
                break
        if found:
            shared[tok] = found
        else:
            unique.append(tok)

    code_refs = [h for h in path_hits if h.endswith(".py") or "/app/" in h or "/tests/" in h]
    code_labels = {k: [x for x in v if ".py:" in x] for k, v in label_hits.items()}
    code_labels = {k: v for k, v in code_labels.items() if v}

    return {
        "path": rel,
        "lines": body.count("\n") + 1,
        "path_references": path_hits[:40],
        "path_reference_count": len(path_hits),
        "code_path_references": code_refs[:20],
        "prose_label_references": {k: v[:12] for k, v in code_labels.items()},
        "prose_label_count": sum(len(v) for v in code_labels.values()),
        "distinctive_values_found_elsewhere": {k: v for k, v in list(shared.items())[:15]},
        "values_unique_to_this_file": unique[:60],
        "unique_value_count": len(unique),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--batch", help="file with one repo-relative path per line")
    ap.add_argument("--json", help="write results here")
    a = ap.parse_args()

    targets = list(a.paths)
    if a.batch:
        targets += [l.strip() for l in Path(a.batch).read_text(encoding="utf-8").splitlines() if l.strip()]
    if not targets:
        ap.error("give paths or --batch")

    corpus = _corpus()
    print(f"scanning {len(corpus)} tracked files for {len(targets)} candidates ...")
    results = [examine(t, corpus) for t in targets]

    if a.json:
        Path(a.json).write_text(json.dumps(results, indent=1), encoding="utf-8")
        print(f"wrote {a.json}")

    for r in results:
        if r.get("error"):
            print(f"\n{r['path']}: {r['error']}")
            continue
        print(f"\n{r['path']}  ({r['lines']} lines)")
        print(f"   path refs: {r['path_reference_count']}   (code: {len(r['code_path_references'])})")
        print(f"   prose-label refs in .py: {r['prose_label_count']}  {list(r['prose_label_references'])}")
        print(f"   values unique to this file: {r['unique_value_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

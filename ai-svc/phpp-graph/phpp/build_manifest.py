"""What a compiled artefact under ``build/`` was built FROM, and whether that is still now.

``build/compiled_graph.json.gz`` and ``build/knowledge.json.gz`` are gitignored and
outlive the code that wrote them. Until 2026-10-01 the canonical gate reused them on
existence alone, and a developer checkout carried a graph compiled on 2026-08-13 from
a ``phpp/`` package that had changed through 2026-09-28: 13,362,547 bytes where a
fresh build is 13,537,610. Every test that read it was measuring a workbook model the
code could no longer produce.

The manifest is a sidecar written only after BOTH artefacts were built in one run. It
records the inputs (this package's source, the reference workbook, the parser that
reads it, and :data:`SCHEMA`) and the sha256 of each artefact as written, so reuse
needs all of them to match. A manifest beside a hand-copied or recalculated artefact
does not vouch for it.

Standard library only: the gate's preflight imports this before anything is compiled.
"""
from __future__ import annotations

import hashlib
import json
import os
from importlib import metadata
from pathlib import Path

#: Bump when a change OUTSIDE this package's ``.py`` files alters what the build
#: writes, or when this manifest's own format changes. Everything inside the
#: package is already in :func:`source_sha256`.
SCHEMA = 1

#: The library that parses the workbook. A different version can read the same
#: bytes into a different graph, and the gate image and a laptop venv need not agree.
_PARSER = "openpyxl"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def source_sha256(package_dir: Path) -> str:
    """One digest over every ``.py`` file in the package: its relative path and bytes.

    Paths are part of the digest, so a renamed, added or deleted module changes it
    as surely as an edited one.
    """
    h = hashlib.sha256()
    for path in sorted(p for p in package_dir.rglob("*.py")
                       if "__pycache__" not in p.parts):
        h.update(path.relative_to(package_dir).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(sha256_file(path).encode("ascii"))
        h.update(b"\0")
    return h.hexdigest()


def _parser_version() -> str:
    try:
        return metadata.version(_PARSER)
    except metadata.PackageNotFoundError:
        return "absent"


def current_inputs(package_dir: Path, workbook: Path) -> dict:
    """What a build started now would be built from. Raises if the workbook is absent."""
    return {
        "schema": SCHEMA,
        "source_sha256": source_sha256(package_dir),
        "workbook": workbook.name,
        "workbook_sha256": sha256_file(workbook),
        "parser": f"{_PARSER}=={_parser_version()}",
    }


def stale_reasons(manifest_path: Path, inputs: dict,
                  artefacts: list[Path]) -> list[str]:
    """Why the artefacts may not be reused; empty when every recorded fact still holds."""
    try:
        recorded = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [f"no manifest at {manifest_path.name}"]
    except (OSError, ValueError) as exc:
        return [f"unreadable manifest {manifest_path.name}: {exc}"]
    if not isinstance(recorded, dict):
        return [f"malformed manifest {manifest_path.name}"]

    reasons = [f"{key} changed ({recorded.get(key)!r} -> {value!r})"
               for key, value in inputs.items() if recorded.get(key) != value]

    built = recorded.get("artefacts")
    built = built if isinstance(built, dict) else {}
    for path in artefacts:
        want = built.get(path.name)
        if want is None:
            reasons.append(f"{path.name} is not in the manifest")
        elif not path.is_file():
            reasons.append(f"{path.name} is missing")
        elif sha256_file(path) != want:
            reasons.append(f"{path.name} is not the file the manifest recorded")
    return reasons


def write(manifest_path: Path, inputs: dict, artefacts: list[Path]) -> None:
    """Record ``inputs`` and the artefacts as they are now. Atomic: all or nothing."""
    payload = dict(inputs)
    payload["artefacts"] = {p.name: sha256_file(p) for p in artefacts}
    tmp = manifest_path.with_name(manifest_path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    os.replace(tmp, manifest_path)


def discard(manifest_path: Path) -> None:
    """Withdraw the manifest BEFORE a build, so a build that dies leaves none behind."""
    manifest_path.unlink(missing_ok=True)

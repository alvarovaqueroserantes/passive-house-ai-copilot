"""The F0 baseline: what the platform offered and said, frozen so a change shows up.

WHY THIS EXISTS

The cognitive-evolution programme asks the same question at the end of every phase:
*is the new architecture better than the old one?* That question has no answer unless
the old one was written down first, and "written down" has to mean more than a number
in a comment — three places in this tree carried three different figures for the same
test count until 2026-09-21, because a number nobody can fail is not a measurement.

So this module reads the live registries and this directory holds a frozen copy.
`test_f0_baseline.py` compares them and, when they differ, says WHICH tool appeared,
which one vanished, and which prompt section changed its text.

WHY PER ITEM AND NOT ONE HASH

One catalogue hash detects a change and tells you nothing about it — and worse, it
cannot see a swap: remove one tool, add another, and the count is identical. That is
the same reasoning `tests/test_retrieval_gate.py` applies to its frozen per-question
vector, where recall@6 reads the same whether the same 86 questions are answered or a
different 86. The shape is deliberately copied from there.

WHAT THIS IS NOT

Not a runtime surface. `DOC 01 §35` of the design corpus wants a tool-catalogue hash
carried in each turn's header, alongside the workbook hash and the corpus snapshot id;
that belongs to the phase that adds the header, and building it here — with nothing
reading it — would be one more half-feature in a repository that already has several.
The helpers are written so that phase can lift them, not so this one can claim it.
"""
from __future__ import annotations

import hashlib
import json
import typing
from pathlib import Path
from typing import Any

SNAPSHOT_PATH = Path(__file__).resolve().parent / "baseline_f0.json"


def _digest(obj: Any, *, chars: int = 16) -> str:
    """A stable short digest of any JSON-serialisable structure."""
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:chars]


def tool_catalogue() -> dict[str, str]:
    """Every advertised tool, mapped to a digest of its own schema.

    Keyed by name so a diff names the tool. The value covers the schema, not just
    the name: a parameter quietly added or a required field dropped is a contract
    change even though the catalogue still lists the same thirty-four tools.
    """
    from app import tool_schemas

    out: dict[str, str] = {}
    for entry in tool_schemas.TOOLS:
        name = entry.get("function", {}).get("name")
        if name:
            out[str(name)] = _digest(entry, chars=12)
    return out


def tool_cost_classes() -> dict[str, str]:
    """Each tool's declared cost class — what the affordability gate prices it at."""
    from app import tool_schemas

    return {name: str(cls) for name, cls in sorted(tool_schemas.TOOL_COST_CLASS.items())}


def prompt_sections() -> dict[str, dict[str, Any]]:
    """Every system-prompt section: its order, its gating tools, and a text digest.

    `DOC 05 §4` is explicit that a prompt held without identity cannot be rolled back
    by version — "no guardar 'prompt actual' sin identidad". This is that identity,
    per section rather than for the whole rendered string, so a change names itself.
    """
    from app import prompts

    return {
        section.name: {
            "order": section.order,
            "requires": sorted(section.requires or ()),
            "text": _digest(section.text, chars=12),
        }
        for section in prompts.SECTIONS
    }


def evidence_lanes() -> list[str]:
    """The lane vocabulary the evidence model can actually mint."""
    from app import evidence

    return sorted(typing.get_args(evidence.Lane))


def snapshot() -> dict[str, Any]:
    """The whole live baseline, in the shape the frozen file holds."""
    catalogue = tool_catalogue()
    sections = prompt_sections()
    return {
        "tool_count": len(catalogue),
        "tools": catalogue,
        "tool_cost_classes": tool_cost_classes(),
        "prompt_section_count": len(sections),
        "prompt_sections": sections,
        "prompt_fingerprint": _digest(sections),
        "catalogue_fingerprint": _digest(catalogue),
        "evidence_lanes": evidence_lanes(),
    }


def frozen() -> dict[str, Any] | None:
    """The committed baseline, or None when it is absent."""
    if not SNAPSHOT_PATH.is_file():
        return None
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


def drift(live: dict[str, Any], was: dict[str, Any], key: str) -> dict[str, list[str]]:
    """What moved in one mapping, by name: added, removed, changed.

    The three lists are the point. "The catalogue changed" is not actionable; "the
    catalogue lost `check_compliance` and gained `check_criteria`" is.
    """
    now_map = live.get(key) or {}
    old_map = was.get(key) or {}
    now_keys, old_keys = set(now_map), set(old_map)
    return {
        "added": sorted(now_keys - old_keys),
        "removed": sorted(old_keys - now_keys),
        "changed": sorted(
            name for name in now_keys & old_keys if now_map[name] != old_map[name]),
    }


def write_snapshot() -> dict[str, Any]:
    """Re-freeze the baseline. Run deliberately, and say in the commit what moved."""
    live = snapshot()
    SNAPSHOT_PATH.write_text(
        json.dumps(live, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return live


if __name__ == "__main__":  # pragma: no cover - a maintenance entry point
    state = write_snapshot()
    print(f"wrote {SNAPSHOT_PATH.name}: {state['tool_count']} tools, "
          f"{state['prompt_section_count']} prompt sections")

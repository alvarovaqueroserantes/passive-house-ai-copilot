"""The counts `docs/backend.md` states about this codebase, derived from it.

WHY THIS EXISTS

`docs/README.md`'s rule is *when a document and the code disagree, the code wins*.
The module map is the one place in `backend.md` where the disagreement is
**arithmetic**, so it can be settled rather than argued — and it had drifted four
times by hand. Its own prose admitted three of them (*the previous figures had
drifted by one, two and one respectively*), and when this file was written the
fourth was live: `cognition/` read 25 in one sentence and 26 in the table against
28 on disk, because two phases added a module and updated neither.

This is `tests/test_handoff_counts.py` applied to the other document a new session
reads first. It is the same species of rot and the same remedy.

WHAT IT DOES NOT CHECK

Whether the modules are *described* correctly. A row can name every file and
explain each one wrongly, and no test finds that.
"""
from __future__ import annotations

import pathlib
import re

APP = pathlib.Path(__file__).resolve().parents[1] / "app"
DOC = pathlib.Path(__file__).resolve().parents[2] / "docs" / "backend.md"


def _modules(package: str = "") -> set[str]:
    """Module file names in a package, excluding `__init__.py` — the doc's own rule."""
    directory = APP / package if package else APP
    return {p.name for p in directory.glob("*.py") if p.name != "__init__.py"}


def _text() -> str:
    return DOC.read_text(encoding="utf-8")


def test_the_module_map_sentence_counts_match_the_directories():
    """*78 modules in `ai-svc/app/`, plus `cognition/` (28), …* — the first
    paragraph of the module map, and the line a reader calibrates on."""
    match = re.search(
        r"(\d+) modules in `ai-svc/app/`, plus `cognition/` \((\d+)\), "
        r"`tool_specs/` \((\d+)\) and `harness/` \((\d+)\)", _text())
    assert match, "the module-map sentence changed shape; this guard now checks nothing"
    stated = {"": int(match.group(1)), "cognition": int(match.group(2)),
              "tool_specs": int(match.group(3)), "harness": int(match.group(4))}
    actual = {name: len(_modules(name)) for name in stated}
    assert stated == actual, f"stated {stated}, on disk {actual}"


def test_every_package_row_states_its_own_size_correctly():
    """The table's `(N)` per package. A second copy of the same fact."""
    actual = {"cognition": len(_modules("cognition")),
              "decision_models": len(_modules("decision_models")),
              "tool_specs": len(_modules("tool_specs")),
              "harness": len(_modules("harness"))}
    wrong = []
    for package, count in actual.items():
        for stated in re.findall(rf"`{package}/` \((\d+)\)", _text()):
            if int(stated) != count:
                wrong.append((package, int(stated), count))
    assert wrong == [], f"(package, stated, actual): {wrong}"


def test_the_enumerated_modules_are_the_modules_that_exist():
    """The list is where a count and reality come apart **silently**.

    A row can say the right number and name the wrong files, and nobody notices
    until somebody goes looking for a module the document promised. Both directions
    are reported, because a missing name and an invented one are different mistakes:
    the first is a phase that forgot its documentation, the second is a file
    somebody deleted and a sentence nobody did.
    """
    problems: dict[str, dict[str, list[str]]] = {}
    for package in ("cognition", "decision_models"):
        # A TABLE row, anchored on the leading pipe. The first version took the
        # first line mentioning the package and got the module-map *sentence*,
        # which names no files — so it reported all 28 as missing. A detector that
        # matches the wrong line is louder than one that matches nothing, and
        # easier to mistake for a real finding.
        row = next((line for line in _text().splitlines()
                    if line.startswith("|") and f"`{package}/` (" in line), "")
        assert row, f"no table row for {package}/"
        listed = set(re.findall(r"`([a-z_]+\.py)`", row))
        actual = _modules(package)
        missing, invented = sorted(actual - listed), sorted(listed - actual)
        if missing or invented:
            problems[package] = {"not listed": missing, "listed but gone": invented}
    assert problems == {}, problems

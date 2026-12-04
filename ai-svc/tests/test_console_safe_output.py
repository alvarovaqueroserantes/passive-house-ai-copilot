"""A corpus script must not succeed and then die printing its own receipt.

MEASURED 2026-09-10, building the X7.7 index. `embed_index.py` wrote a 10.3 MB
`vectors.npz` and a fresh manifest after ten minutes of embedding, then raised
`UnicodeEncodeError` on the very next line — a `->` written as U+2192, which a
Windows console (cp1252) cannot encode. The work was done; only the receipt was
unprintable, and the run read as a failure.

That is worse than a cosmetic bug in this repository specifically. These scripts
rebuild the corpus, and the corpus is tracked: an operator who reads a traceback
as "the index did not build" re-runs a ten-minute job, or worse, concludes the
pipeline is broken and reaches for `build_corpus.py`, which
`corpus-rebuild-destroys-the-corpus` records as overwriting 5,740 chunks with a
few hundred.

WHAT THIS DOES NOT BAN. `·` (U+00B7) is in cp1252 at 0xB7 and prints fine, so
banning "non-ASCII" outright would have deleted eleven harmless separators and
taught the next person that the rule is arbitrary. The rule is the ENCODING, and
the test asks the codec rather than guessing.
"""
from __future__ import annotations

import io
import pathlib

REPO = pathlib.Path(__file__).resolve().parents[2]

#: Every tree holding scripts an operator runs by hand and reads the output of.
#: `ai-svc/app/` is deliberately absent: it logs, and the log sink is UTF-8.
_SCRIPT_ROOTS = ("data/rag", "infra", "ai-svc/scripts")

#: The console encoding that actually bites. A Windows terminal is cp1252 unless
#: somebody has set otherwise, and nobody has.
_CONSOLE_ENCODING = "cp1252"


def _unprintable(text: str) -> list[str]:
    out = []
    for ch in text:
        if ord(ch) < 128:
            continue
        try:
            ch.encode(_CONSOLE_ENCODING)
        except UnicodeEncodeError:
            out.append(f"U+{ord(ch):04X}")
    return out


def test_no_script_prints_a_character_a_windows_console_cannot_encode():
    offenders = []
    for root in _SCRIPT_ROOTS:
        for path in sorted((REPO / root).rglob("*.py")):
            for number, line in enumerate(
                    io.open(path, encoding="utf-8").read().splitlines(), 1):
                if "print(" not in line:
                    continue
                # The COMMENT is not printed, so it is not this test's business.
                code = line.split("#", 1)[0]
                bad = _unprintable(code)
                if bad:
                    offenders.append(
                        f"{path.relative_to(REPO).as_posix()}:{number} {bad} "
                        f"-> {code.strip()[:70]}")

    assert not offenders, (
        "these print() calls would raise UnicodeEncodeError on a Windows "
        "console, after whatever work the script had already completed:\n  "
        + "\n  ".join(offenders))


def test_the_rule_is_the_codec_and_not_a_ban_on_non_ascii():
    """ANTI-VACUITY, and it is what keeps the rule from being over-applied.

    If `_unprintable` simply flagged `ord(ch) > 127`, the test above would pass
    for the wrong reason and the fix would be to strip eleven `·` separators that
    print perfectly well. It asks the codec, so a character cp1252 has is allowed
    and one it lacks is not.
    """
    assert _unprintable("·") == [], "U+00B7 is in cp1252 and must not be flagged"
    assert _unprintable("→") == ["U+2192"]
    assert _unprintable("─") == ["U+2500"]
    assert _unprintable("plain ascii") == []

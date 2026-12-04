"""Proof-carrying numbers: every figure in an answer, looked up in the Evidence Ledger.

THE GAP, MEASURED
-----------------
The 2026-09-30 live agent evaluation (v2, k=3, 171 attempts; alvarovaqueroserantes/phcopilot#195)
found 40 attempts across 22 of 57 rows publishing a number no Evidence Ledger entry
backs — a 175 mm insulation thickness copied out of a ``read_file`` render, for one.
``brain._value_mismatches`` looks only at a figure standing immediately before a
citation, and says so in its own docstring: *zero here does NOT establish that uncited
prose or arithmetic is correct*. An uncited figure passed every check the platform had.

WHAT THIS MODULE DOES
---------------------
After Proof-Carrying Numbers (arXiv 2509.06902): every number in the prose is
classified, deterministically and offline, as exactly one of

    exempt    not a claim about the evidence (a year, a standard's name, an ordinal,
              a count, a number the user wrote);
    backed    some ledger ref accounts for it under one of the TYPED rules below;
    unbacked  no ref does.

No model is consulted: whether a number is supported is System 0's question
(``DOC 18 §7.6``), and a judge that can be talked into "supports" is not a check.

THE TYPED RULES — tried in this order, first match wins
-------------------------------------------------------
    exact       the written value IS the ref's value.
    rounded     the ref's value at the precision the answer WROTE: within half a unit
                of the last written place, or a truncated decimal tail (80.9877 ->
                "80.98"). Only for a figure of two or more significant digits — "1"
                is not an honest rounding of 0.6, and a rule that accepted it would
                bless the very error ("n50 is 1") it exists to catch. The model is
                shown values at 4 dp (``brain._compact_ref``), so a copied display
                value is this rule's commonest case.
    unit_alias  the same after a conversion licensed by the WRITTEN unit: an SI prefix
                inside one dimension (mm/cm/m, W/kW, kWh/MWh), or a fraction written
                as "%". Spelling aliases (h-1 = 1/h, kWh/m²a = kWh/(m²a)) are not
                conversions: they are ``brain._UNIT_ALIASES``, the platform's one
                canonical unit table, and they apply everywhere.
    tolerance   within ``within_tolerance`` — the tolerance ``brain._value_mismatches``
                applies to a cited figure, defined once, here — ONLY when a qualifier
                word stands just before the figure ("about", "≈", "ca.", "etwa",
                "rund", "aprox."). Without one, "80.5" is a claim about 80.5.
    sign        an unsigned figure matching a NEGATIVE ref's magnitude, licensed by a
                direction word ("reduces by 1.37", "44.42 above"). Only a ref whose
                label declares its convention ("after minus before", "limit minus
                value", "value minus limit") can be licensed, and the word must AGREE
                with the sign: without a declared convention the direction a word
                names cannot be judged, and #197's rule is that such a rule is not let
                near a sign. The licensing word must sit in the figure's OWN clause as
                the publication boundary's margin sign rule bounds it
                (`brain._direction_windows`: a conjunction, an aside, another figure
                or citation ends it) — a word borrowed from another clause backs
                nothing. A disagreeing word anywhere in the wider clause is a
                conflict even when the magnitude matches: "rises by 1.37" against a
                change of −1.37 is the claim this rule exists to refuse.
    quoted      the figure appears in the quoted text of a passage/document/web ref,
                or in a textual value: a corpus criterion lives in the passage, not
                in a cell. Exact value only. Numbers are NEVER read out of a label:
                cf2a6de took quotable numbers out of labels so that a label could not
                serve as evidence for them.

The unit is compared whenever both sides state one: 15 kWh/(m²a) is not backed by a
15 W/m² ref. A token such as "9,726" — grouping in English, a decimal in Spanish or
German — is read ONCE, in the answer's language (``lang``, `brain._answer_lang`), by
the rule the publication boundary reads it with (`numeric_text.normalise_number`,
#200). Reading it both ways let a figure wrong by a factor of 1000 in the reader's own
convention count as backed. The user's own numbers are read the same way. Evidence
text (a passage, a textual value) is not the answer's prose and keeps the platform's
default reading.

THE EXEMPTIONS
--------------
    question     any number the user wrote in the conversation (exact value): no ledger
                 can hold what no tool produced. The 2026-09-29 record failed P1 on the
                 0.10 the user asked about, restated five times.
    year         a four-digit 1900-2100 written with no unit.
    standard     the number of a standard: ISO 52016-1, EN 12831, DIN 4108-2.
    version      PHPP 10.6, version 9.
    ordinal      1st, 2.º, 3er, and a number labelled as a position: step 2,
                 Variante 3, página 12, § 4.2.
    list_marker  "1." or "2)" opening a line.
    identifier   digits glued to a word that is no unit — "99ud-Compact".
    duration     a number of seconds or minutes — a tool's runtime is operational.
    count        a bare integer up to 12 with no unit — "3 variants". A decimal point or
                 a unit makes it a measurement again: "12.0 kWh/(m2a)" was the
                 fabrication the eval harness's first version waved through on its
                 value, so this reads the WRITTEN form, never the value.

TELEMETRY FIRST, AND PER NUMBER
-------------------------------
``check`` never changes an answer. The loop records the counts on ``done.usage``
(``unbacked_numbers``, ``number_rules``, ...). ``act`` — mark or strip — runs only when
``PLATFORM_BRAIN_NUMBER_CHECK`` says so, and the default is ``telemetry`` until the
false-flag rate has been measured on recorded turns. It acts per NUMBER, never on the
whole answer: one figure withholding an entire reply is what the same evaluation
counted 33 times as ``integrity_fallback``.

A *false flag* is a number this module calls unbacked that IS in the ledger, or that is
not a claim at all. A number a tool printed but never published as a ref is a TRUE
flag: the invariant is that a number rests on evidence a reader can open.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Optional, Sequence

from .numeric_text import NUMBER_TOKEN, normalise_number

#: ``PLATFORM_BRAIN_NUMBER_CHECK``. Anything else reads as ``telemetry``: a typo must never
#: start rewriting answers.
MODES = ("off", "telemetry", "mark", "strip")
RULES = ("exact", "rounded", "unit_alias", "tolerance", "sign", "quoted")
EXEMPTIONS = ("question", "year", "standard", "version", "ordinal", "list_marker", "count",
              "identifier", "duration")

#: How many unbacked numbers a turn reports in full. A cap on the detail, never on the
#: count — the rule ``brain.MAX_MISMATCH_DETAILS`` follows, with the same number.
MAX_DETAILS = 8

#: The platform's numeric tolerance for a figure against its evidence, relative with an
#: absolute floor. ``brain._value_mismatches`` applies it to every cited figure; here it
#: applies only behind a qualifier word.
RELATIVE_TOLERANCE = 0.02
ABSOLUTE_TOLERANCE = 0.05


def within_tolerance(stated: float, target: float) -> bool:
    """Is ``stated`` within the platform's tolerance of ``target``? Defined once."""
    return abs(stated - target) <= max(abs(target) * RELATIVE_TOLERANCE, ABSOLUTE_TOLERANCE)


# ── the grammar ───────────────────────────────────────────────────────────────

#: A number as a token of prose, on ``numeric_text.NUMBER_TOKEN`` — the platform's one
#: home for the figure grammar. The lookbehind stops a figure starting inside a word, a
#: unit, a coordinate, a date or a range: the 2 of "m2", the 1 of "h-1" and of
#: "ISO 52016-1", the 40 of "Heating!M40", the 09 of "2026-09-30" and the 15 of "10-15"
#: are not figures. The lookahead stops a partial read of a longer numeral.
_TOKEN = re.compile(rf"(?<![\w.,/:−–\-]){NUMBER_TOKEN}(?![.,]?\d)")

#: What may follow a figure as its unit: the shape ``brain._FIGURE_THEN_CITE_STRICT``
#: reads, so both checks see the same unit for the same figure.
_UNIT = re.compile(r"[*_]{0,2}[   ]?(?P<unit>%|[A-Za-zµ°²³⁻¹·/()\-−.,~0-9]{1,18})")

#: A citation standing right after a figure (or its unit).
_CITE = re.compile(r"[*_]{0,2}\s*\[(?P<ref>[a-z][0-9a-f]+)\]")

#: Spans that hold no prose figure: inline code, URLs, a markdown link's target.
_MASK = re.compile(r"`[^`\n]*`|https?://\S+|\]\([^)\s]*\)")

_BREAK = re.compile(r"[;!?\n]|(?<!\d)[.,](?!\d)|\s[-–—]\s")

_ORDINAL_SUFFIX = re.compile(
    r"(?:st|nd|rd|th|er|re|do|da|ro|ra|to|ta|vo|va|mo|ma|no|na|\.?º|\.?ª)(?![A-Za-zÀ-ÿ])",
    re.IGNORECASE)

#: A word that makes the number after it a POSITION, not a quantity. EN / ES / DE.
_POSITION_WORD = re.compile(
    r"(?:\b(?:step|option|variant|scenario|case|row|line|column|page|pp?\.|section|"
    r"chapter|table|figure|fig\.|item|stage|phase|annex|appendix|round|attempt|priority|"
    r"rank|no\.|nr\.|"
    r"paso|opción|opcion|variante|escenario|caso|fila|línea|linea|columna|página|pagina|"
    r"pág\.|sección|seccion|capítulo|capitulo|tabla|figura|etapa|fase|anexo|apartado|"
    r"prioridad|"
    r"schritt|szenario|fall|zeile|spalte|seite|abschnitt|kapitel|tabelle|abbildung|abb\.|"
    r"stufe|anhang|priorität|rang)|[#§]|n\.?\s?º)\s*$",
    re.IGNORECASE)

#: The number of a standard. Case-SENSITIVE on purpose: "en 2026" is Spanish.
_STANDARD = re.compile(
    r"\b(?:ISO|EN|DIN|ÖNORM|ONORM|SIA|ASHRAE|UNE|BS|NF|CEN|IEC|VDI|prEN|CTE|NBN|UNI|"
    r"ANSI|GEG|EnEV)(?:[  /-]+(?:EN|ISO|IEC|TS|TR|V))*[  ]*$")

_VERSION = re.compile(r"(?:\bPHPP[  ]*(?:v|version[  ]*)?|"
                      r"\b(?:version|versión|ausgabe|release)[  ]*)$", re.IGNORECASE)

_LIST_PREFIX = re.compile(r"(?:^|\n)[ \t]*(?:[>*+\-][ \t]+)*#*[ \t]*$")

_QUALIFIER = re.compile(
    r"(?:\b(?:about|approximately|approx\.?|around|roughly|nearly|almost|circa|ca\.|some|"
    r"aproximadamente|aprox\.?|alrededor\s+de|cerca\s+de|unos|unas|casi|del\s+orden\s+de|"
    r"en\s+torno\s+a|etwa|rund|ungefähr|ungefaehr|annähernd|knapp|fast|zirka|in\s+etwa|"
    r"um\s+die)|[~≈≃∼])[^\w\n]{0,3}(?:[^\W\d]+[^\w\n]{1,3}){0,2}$",
    re.IGNORECASE)

_UP_WORDS = (
    r"increase[sd]?|increasing|rise[sn]?|rising|rose|raise[sd]?|raising|higher|more|above|"
    r"over|exceed(?:s|ed|ing)?|up(?!\s+to\b)|grows?|grew|"
    r"aumenta[rn]?|aumento|sube[n]?|subida|mayor|más|encima|supera[rn]?|superior|"
    r"incrementa[rn]?|incremento|"
    r"steigt|steigen|anstieg|erhöh\w*|höher|hoeher|mehr|über|oberhalb|überschreit\w*|zunahme")
_DOWN_WORDS = (
    r"decrease[sd]?|decreasing|reduce[sdn]?|reducing|reduction|drop(?:s|ped)?|"
    r"fall(?:s|en)?|fell|lower(?:s|ed)?|less|below|under|sav(?:es|ed|ing|ings)|down|"
    r"short|cuts?|"
    r"disminuye[n]?|disminución|disminucion|reducción|reduccion|baja[n]?|bajada|menor|"
    r"menos|debajo|inferior|ahorr\w*|cae[n]?|"
    r"sinkt|sinken|senkung|reduziert|reduktion|verringer\w*|niedriger|weniger|unter|"
    r"unterhalb|einspar\w*|spart|fällt")
_UP = re.compile(rf"(?<!\w)(?:{_UP_WORDS})(?!\w)", re.IGNORECASE)
_DOWN = re.compile(rf"(?<!\w)(?:{_DOWN_WORDS})(?!\w)", re.IGNORECASE)
_DIRECTION_WORD = re.compile(rf"(?:{_UP_WORDS}|{_DOWN_WORDS})", re.IGNORECASE)

#: A ref label that declares what its sign means, as the toolkit writes it
#: (``toolkit.read_file`` margins and excesses, ``evaluate_change`` / ``sweep_changes``
#: deltas). The map is direction word -> the sign that word asserts.
_CONVENTIONS = (
    (re.compile(r"after\s+minus\s+before", re.IGNORECASE), {"up": 1, "down": -1}),
    (re.compile(r"limit\s+minus\s+value", re.IGNORECASE), {"up": -1, "down": 1}),
    (re.compile(r"value\s+minus\s+limit", re.IGNORECASE), {"up": 1, "down": -1}),
)

#: Conversions inside one dimension, licensed by what is written. canonical -> (base, factor).
_SCALE = {"mm": ("m", 1e-3), "cm": ("m", 1e-2), "m": ("m", 1.0),
          "w": ("w", 1.0), "kw": ("w", 1e3),
          "kwh": ("kwh", 1.0), "mwh": ("kwh", 1e3)}

_DURATION_WORDS = frozenset({
    "s", "sec", "secs", "second", "seconds", "min", "mins", "minute", "minutes",
    "segundo", "segundos", "minuto", "minutos", "sekunde", "sekunden", "minute", "minuten",
})

_MARKS = {"en": " (unverified)", "es": " (sin verificar)", "de": " (nicht verifiziert)"}
_STRIPS = {"en": "(value withheld: no evidence)",
           "es": "(valor omitido: sin evidencia)",
           "de": "(Wert ausgelassen: kein Beleg)"}


def is_direction_word(word: str) -> bool:
    """Is ``word`` one of the direction words? It is then not a unit, either."""
    return bool(word) and bool(_DIRECTION_WORD.fullmatch(word.strip()))


def _unit_key(value: Any) -> Optional[str]:
    # The canonical table lives in `brain`, beside the publication boundary that has
    # withheld answers over its gaps. Imported at call time, as `cognition.claims` does:
    # `brain` imports this module, not the other way round.
    from . import brain

    return brain._unit_key(value)


# ── figures ───────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Reading:
    """One honest parse of a written number."""

    value: float
    decimals: int
    significant: int


@dataclass(frozen=True)
class Figure:
    """A number as written in the prose, with its unit and any citation beside it."""

    start: int
    end: int
    #: End of the recognised unit, or ``end`` when there is none.
    unit_end: int
    raw: str
    readings: tuple[Reading, ...]
    signed: bool
    unit_raw: Optional[str] = None
    unit: Optional[str] = None
    cited: Optional[str] = None
    #: Where the adjacent citation ends, or ``None`` when there is none: the figure's
    #: own clause is read on from there, as the publication boundary reads it.
    cite_end: Optional[int] = None
    #: The word right after the number, whatever it is, and whether it was glued on
    #: ("99ud", "175mm"): what the identifier and duration exemptions read.
    suffix: Optional[str] = None
    glued: bool = False


def _reading(text: str) -> Reading:
    digits = text.lstrip("-")
    integer, _, fraction = digits.partition(".")
    significant = len((integer + fraction).lstrip("0")) or 1
    return Reading(float(text), len(fraction), significant)


def _readings(raw: str, lang: Optional[str] = None) -> tuple[Reading, ...]:
    try:
        return (_reading(normalise_number(raw, lang=lang)),)
    except ValueError:
        return ()


def readings(raw: str, *, lang: Optional[str] = None) -> tuple[Reading, ...]:
    """The parse of a written number in ``lang`` — the publication boundary's one
    reading (`numeric_text.normalise_number`); empty when it is not a number."""
    return _readings(raw, lang)


def _clean_unit(raw: str) -> str:
    unit = raw.rstrip(".,;:")
    while unit.endswith(")") and unit.count(")") > unit.count("("):
        unit = unit[:-1]
    return unit


def scan(text: str, *, lang: Optional[str] = None) -> list[Figure]:
    """Every number in ``text``, in order, each with its unit and adjacent citation.

    ``lang`` is the language ``text`` is read in: it decides a lone "d,ddd" only."""
    text = text or ""
    masked = _MASK.sub(lambda m: " " * len(m.group(0)), text)
    out: list[Figure] = []
    pos = 0
    while True:
        match = _TOKEN.search(masked, pos)
        if match is None:
            return out
        raw, end = match.group(0), match.end()
        readings = _readings(raw, lang)
        if not readings:
            pos = end
            continue
        unit_raw = unit = suffix = None
        unit_end = end
        after = _UNIT.match(masked, end)
        if after is not None:
            suffix = _clean_unit(after.group("unit")) or None
            key = _unit_key(after.group("unit"))
            if key is not None:
                unit_raw = _clean_unit(after.group("unit"))
                unit = key
                unit_end = after.start("unit") + len(unit_raw)
        cite = (_CITE.match(masked, after.end()) if after is not None else None) \
            or _CITE.match(masked, end)
        out.append(Figure(start=match.start(), end=end, unit_end=unit_end, raw=raw,
                          readings=readings, signed=raw[0] in "+−–-",
                          unit_raw=unit_raw, unit=unit,
                          cited=cite.group("ref") if cite else None,
                          cite_end=cite.end() if cite else None,
                          suffix=suffix,
                          glued=after is not None and after.start("unit") == end))
        # A recognised unit is consumed whole: the 1 of "0.6 1/h" is not a figure.
        pos = unit_end if unit else end


# ── exemptions ────────────────────────────────────────────────────────────────

def _exemption(fig: Figure, text: str, asked: set[float]) -> Optional[str]:
    if any(_same(r.value, q) for r in fig.readings for q in asked):
        return "question"
    if fig.unit is not None:
        return None
    prefix = text[max(0, fig.start - 24):fig.start]
    suffix = text[fig.end:fig.end + 3]
    if _LIST_PREFIX.search(text[max(0, fig.start - 12):fig.start]) and re.match(r"[.)](?:\s|$)", suffix):
        return "list_marker"
    if _ORDINAL_SUFFIX.match(text, fig.end) or _POSITION_WORD.search(prefix):
        return "ordinal"
    # Adjudicated on the 2026-09-30 live run. "99ud-Compact", "01ud-Flora": digits
    # glued to a word that is no unit are part of a name. "about 55 s of tool time":
    # a tool's runtime is an operational statement, not a claim about the building.
    if fig.glued and fig.suffix and fig.suffix[0].isalpha():
        return "identifier"
    if fig.suffix and fig.suffix.lower() in _DURATION_WORDS:
        return "duration"
    if _STANDARD.search(prefix):
        return "standard"
    if _VERSION.search(prefix):
        return "version"
    if re.fullmatch(r"(?:19|20)\d\d|2100", fig.raw):
        return "year"
    if re.fullmatch(r"\d{1,2}", fig.raw) and int(fig.raw) <= 12:
        return "count"
    return None


# ── the ledger ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class _Evidence:
    ref_id: str
    unit: Optional[str]
    values: tuple[float, ...]
    quoted: tuple[tuple[float, Optional[str]], ...]
    convention: Optional[dict]


def _walk(value: Any, values: list, quoted: list, depth: int = 0) -> None:
    if depth > 4:
        return
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        values.append(float(value))
    elif isinstance(value, str):
        try:
            values.append(float(normalise_number(value.strip())))
        except ValueError:
            quoted.extend((r.value, f.unit) for f in scan(value) for r in f.readings)
    elif isinstance(value, dict):
        for child in value.values():
            _walk(child, values, quoted, depth + 1)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _walk(child, values, quoted, depth + 1)


def _evidence(ledger: Sequence[dict]) -> list[_Evidence]:
    out = []
    for ref in ledger or ():
        if not isinstance(ref, dict) or not ref.get("ref_id"):
            continue
        values: list[float] = []
        quoted: list[tuple[float, Optional[str]]] = []
        _walk(ref.get("value"), values, quoted)
        text = ref.get("text")
        if isinstance(text, str) and (ref.get("kind") in ("passage", "document")
                                      or ref.get("lane") == "web"):
            quoted.extend((r.value, f.unit) for f in scan(text) for r in f.readings)
        label = str(ref.get("label") or "")
        convention = next((c for rx, c in _CONVENTIONS if rx.search(label)), None)
        out.append(_Evidence(str(ref["ref_id"]), _unit_key(ref.get("unit")),
                             tuple(values), tuple(quoted), convention))
    return out


# ── the typed rules ───────────────────────────────────────────────────────────

def _same(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def _rounds_to(reading: Reading, true: float) -> bool:
    """Could ``true`` be written as ``reading`` — rounded, or a truncated decimal tail?"""
    resolution = 10.0 ** -reading.decimals
    eps = 1e-9 * max(1.0, abs(reading.value), abs(true))
    if abs(reading.value - true) <= 0.5 * resolution + eps:
        return True
    # Truncation only of a decimal tail: "15" for 15.9 is not an honest shortening.
    return (reading.decimals >= 2 and (reading.value >= 0) == (true >= 0)
            and 0 <= abs(true) - abs(reading.value) < resolution + eps)


def _agrees(reading: Reading, target: float, qualified: bool) -> Optional[str]:
    if _same(reading.value, target):
        return "exact"
    if reading.significant >= 2 and _rounds_to(reading, target):
        return "rounded"
    if qualified and within_tolerance(reading.value, target):
        return "tolerance"
    return None


def holds(raw: str, value: Any, *, lang: Optional[str] = None) -> bool:
    """Does the written number ``raw`` state ``value`` — exactly, or at its written precision?

    The two strict rules only: no tolerance, no sign, no conversion. It is what "the
    ref holds this figure" means for ``brain._swap_miscitations``. ``raw`` is read in
    ``lang``, the answer's language, as the boundary that re-checks the swap reads it.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return any(_agrees(r, float(value), qualified=False) for r in _readings(raw, lang))


def _targets(fig_unit: Optional[str], ref_unit: Optional[str],
             value: float) -> list[tuple[float, bool]]:
    """``value`` expressed in the written unit, and whether that took a conversion."""
    out = []
    if fig_unit is None or ref_unit is None or fig_unit == ref_unit:
        out.append((value, False))
    else:
        mine, theirs = _SCALE.get(fig_unit), _SCALE.get(ref_unit)
        if mine and theirs and mine[0] == theirs[0]:
            out.append((value * theirs[1] / mine[1], True))
    if fig_unit == "%" and ref_unit in (None, "%"):
        out.append((value * 100.0, True))
    return out


def _match(fig: Figure, ev: _Evidence, qualified: bool, direction: Optional[str],
           own: Optional[str] = None) -> tuple[Optional[str], bool]:
    """The rule by which ``ev`` backs ``fig``, and whether a sign conflict was seen.

    ``direction`` is the word read in the wider clause (`_direction`), which can only
    ever raise a conflict; ``own`` the word in the figure's own clause
    (`_own_direction`), which alone can license a sign."""
    conflict = False
    for reading in fig.readings:
        for value in ev.values:
            for target, converted in _targets(fig.unit, ev.unit, value):
                rule = _agrees(reading, target, qualified)
                by_sign = False
                if rule is None and not fig.signed and target < 0 <= reading.value:
                    magnitude = _agrees(reading, -target, qualified)
                    if magnitude and ev.convention and direction \
                            and ev.convention[direction] != -1:
                        conflict = True
                    elif (magnitude and ev.convention and own
                          and ev.convention[own] == -1):
                        # Licensed: a declared convention the word agrees with, the
                        # word in the figure's own clause. No convention, or a word
                        # only in another clause, licenses nothing (#197).
                        rule, by_sign = magnitude, True
                if rule is None:
                    continue
                # A WRITTEN sign that agrees is never overruled by a word: in "el margen
                # (límite menos valor) es −51,0", "menos" is "minus", not a direction.
                if (ev.convention and direction and target != 0 and not by_sign
                        and not fig.signed
                        and ev.convention[direction] != (1 if target > 0 else -1)):
                    conflict = True
                    continue
                return ("sign" if by_sign else "unit_alias" if converted else rule), conflict
        for quoted, quoted_unit in ev.quoted:
            if fig.unit and quoted_unit and fig.unit != quoted_unit:
                continue
            if _same(reading.value, quoted):
                return "quoted", conflict
    return None, conflict


def _clause(text: str, start: int, end: int) -> str:
    left = text[max(0, start - 80):start]
    breaks = list(_BREAK.finditer(left))
    left = left[breaks[-1].end():] if breaks else left
    right = text[end:end + 60]
    stop = _BREAK.search(right)
    return left + text[start:end] + (right[:stop.start()] if stop else right)


def _direction(text: str, fig: Figure) -> Optional[str]:
    clause = _clause(text, fig.start, fig.unit_end)
    up, down = bool(_UP.search(clause)), bool(_DOWN.search(clause))
    return None if up == down else ("up" if up else "down")


def _own_direction(text: str, fig: Figure) -> Optional[str]:
    """The direction word in the figure's OWN clause, bounded exactly as the
    publication boundary's margin sign rule bounds it (`brain._direction_windows`,
    #197): read on from the citation's end when there is one. ``None`` when there is
    none there, or when both directions are."""
    from . import brain                  # at call time: `brain` imports this module

    before, after = brain._direction_windows(text, fig.start, fig.cite_end or fig.unit_end)
    up = bool(_UP.search(before) or _UP.search(after))
    down = bool(_DOWN.search(before) or _DOWN.search(after))
    return None if up == down else ("up" if up else "down")


def _qualified(text: str, fig: Figure) -> bool:
    # Cut only at hard clause ends: the dot of "ca." and "aprox." is the qualifier's
    # own, and the two-word window above is what keeps a qualifier from reaching
    # across a sentence (its words may not hold a digit).
    prefix = re.split(r"[;!?\n]", text[max(0, fig.start - 40):fig.start])[-1]
    return bool(_QUALIFIER.search(prefix))


# ── the verdict ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Verdict:
    figure: Figure
    #: ``exempt`` | ``backed`` | ``unbacked``
    status: str
    #: The exemption, the rule, or why unbacked (``no_ledger_entry`` / ``sign_conflict``).
    reason: str
    ref: Optional[str] = None

    def detail(self) -> dict:
        f = self.figure
        return {"figure": f.raw, "unit": f.unit_raw, "reason": self.reason,
                "cited": f.cited, "at": f.start}


@dataclass(frozen=True)
class Report:
    verdicts: tuple[Verdict, ...] = ()

    @property
    def unbacked(self) -> tuple[Verdict, ...]:
        return tuple(v for v in self.verdicts if v.status == "unbacked")

    def summary(self) -> dict:
        """The telemetry the loop writes to ``usage``. Every key, every turn."""
        return {
            "numbers_checked": sum(1 for v in self.verdicts if v.status != "exempt"),
            "unbacked_numbers": len(self.unbacked),
            "number_rules": dict(sorted(Counter(
                v.reason for v in self.verdicts if v.status == "backed").items())),
            "number_exemptions": dict(sorted(Counter(
                v.reason for v in self.verdicts if v.status == "exempt").items())),
            "unbacked_number_details": [v.detail() for v in self.unbacked[:MAX_DETAILS]],
        }


def check(answer: str, ledger: Sequence[dict], questions: Iterable[str] = (), *,
          lang: Optional[str] = None) -> Report:
    """Classify every number in ``answer`` against ``ledger``. Never changes anything.

    ``lang`` is the language the answer is read in (`brain._answer_lang`): the same
    reading the publication boundary gives the same figure (#200). The user's own
    numbers are read in it too. ``ledger`` must already exclude every ref the turn
    withdrew (`brain._proof_refs`): a ref here can back a number.
    """
    text = answer or ""
    figures = scan(text, lang=lang)
    if not figures:
        return Report()
    evidence = _evidence(ledger)
    by_id = {ev.ref_id: ev for ev in evidence}
    asked = {r.value for q in questions or () for f in scan(str(q or ""), lang=lang)
             for r in f.readings}
    verdicts = []
    for fig in figures:
        exempt = _exemption(fig, text, asked)
        if exempt:
            verdicts.append(Verdict(fig, "exempt", exempt))
            continue
        qualified, direction = _qualified(text, fig), _direction(text, fig)
        own = _own_direction(text, fig)
        cited = by_id.get(fig.cited) if fig.cited else None
        ordered = ([cited] if cited else []) + [ev for ev in evidence if ev is not cited]
        conflict, found = False, None
        for ev in ordered:
            rule, clash = _match(fig, ev, qualified, direction, own)
            conflict |= clash
            if rule:
                found = Verdict(fig, "backed", rule, ev.ref_id)
                break
        verdicts.append(found or Verdict(
            fig, "unbacked", "sign_conflict" if conflict else "no_ledger_entry"))
    return Report(tuple(verdicts))


def act(answer: str, report: Report, mode: str, lang: str = "en") -> tuple[str, int]:
    """Mark or strip each UNCITED unbacked number of ``answer``.

    ``report`` must be of ``answer``. Per number, never the whole answer; any mode but
    ``mark``/``strip`` is a no-op. A cited figure is the publication boundary's to
    judge (``brain._value_mismatches``, with its tolerance): it already passed there,
    and stripping it would leave its citation pointing at nothing.
    """
    targets = [v for v in report.unbacked if v.figure.cited is None]
    if mode not in ("mark", "strip") or not targets:
        return answer, 0
    lang = lang if lang in _MARKS else "en"
    out = answer
    for verdict in sorted(targets, key=lambda v: v.figure.start, reverse=True):
        f = verdict.figure
        if mode == "mark":
            out = out[:f.unit_end] + _MARKS[lang] + out[f.unit_end:]
        else:
            out = out[:f.start] + _STRIPS[lang] + out[f.unit_end:]
    return out, len(targets)


# ── what a ref IS, and what the prose says a figure is ─────────────────────────
#
# For `brain._swap_miscitations`. A value match cannot tell a right number behind a
# wrong id from a wrong number behind a right id — "rises from 28.16 [before] to
# 31.49 [after]" has correct ids and a false claim — so a swap also needs the prose
# to say what the figure is. A ref's SUBJECT is the quantity its label names; its
# ROLE is which reading of that quantity it holds. Both come from the labels the
# toolkit writes (`read_file`'s limits/margins/excesses, `evaluate_change`'s
# before/after/change refs), never from a model.

ROLES = ("value", "limit", "margin", "excess", "before", "after", "delta")

#: STRONG role words only, and only where they stand: immediately before the figure
#: (`announced_roles` walks back over `_FILLERS`) or between the figure and its
#: citation. Review, round two: a role word anywhere in the clause ("n50 is well
#: below the limit at 0.4"), and the short prepositions ("to", "from", "von",
#: "auf", "um", "hasta", "by"), each let a wrong number be re-pointed. They are gone.
_ROLE_WORDS = {
    "limit": r"limits?|criteri(?:on|a|o|os)|requirements?|threshold|maximum|límite|limite|"
             r"requisito|umbral|máximo|maximo|exigencia|grenzwert\w*|kriterium|anforderung\w*|"
             r"schwellenwert|höchstwert",
    "margin": r"margins?|headroom|reserve|margen|holgura|reserva|spielraum|puffer",
    "excess": r"excess|exceso|überschreitung",
    "before": r"before|baseline|current(?:ly)?|existing|original(?:ly)?|previously|antes|"
              r"actual(?:mente)?|anterior|inicial|existente|vorher|bisher|ursprünglich\w*|"
              r"aktuell\w*",
    "after": r"after|new|resulting|después|despues|nuev[oa]s?|resultante|nachher|danach|neu\w*",
    "delta": r"changes?|reductions?|increases?|savings?|difference|delta|cambio|reducción|"
             r"reduccion|aumento|disminución|disminucion|diferencia|ahorro|änderung|"
             r"veränderung|reduktion|senkung|erhöhung|differenz|einsparung",
}
#: Between a figure and its citation a direction word says which side of a limit it
#: is on ("44.42 above [ref]") — there, and only there.
_GAP_WORDS = {
    "excess": r"above|over|exceed\w*|encima|supera\w*|über|oberhalb",
    "margin": r"below|under|debajo|unter|unterhalb",
}
_ROLE_RES = {role: re.compile(rf"(?:{words})", re.IGNORECASE) for role, words in _ROLE_WORDS.items()}
_GAP_RES = {role: re.compile(rf"(?<!\w)(?:{words})(?!\w)", re.IGNORECASE)
            for role, words in {**_ROLE_WORDS, **{k: _ROLE_WORDS[k] + "|" + v
                                                  for k, v in _GAP_WORDS.items()}}.items()}
_ROLE_SYMBOLS = {"limit": ("≤", "<="), "delta": ("Δ",)}
#: Words that may stand between a role word and its figure: "limit OF 15",
#: "the new VALUE IS 28.16", "Grenzwert VON 15", "margen DE 0,4".
_FILLERS = frozenset({
    "is", "was", "are", "were", "be", "of", "at", "the", "a", "an", "value", "values",
    "figure", "level", "de", "del", "la", "el", "es", "era", "fue", "valor", "von", "ist",
    "war", "beträgt", "betrug", "liegt", "bei", "der", "die", "das", "wert", "=", ":",
})

#: Words in a label that say which READING it is, or what it is made of — not
#: which quantity. Dropped before two subjects are compared.
_NOT_SUBJECT = frozenset({
    "before", "after", "the", "change", "changes", "minus", "value", "limit", "workbook",
    "fallback", "from", "not", "margin", "excess", "above", "delta", "variant", "input",
    "applied", "any", "traced", "cell", "kwh", "m2a", "kkh", "and", "for", "with",
})


def ref_role(ref: dict) -> str:
    """Which reading of its quantity a ref holds, from the label the toolkit wrote."""
    label = str(ref.get("label") or "").lower()
    field = str(ref.get("field") or "").lower()
    # Every delta the toolkit mints says so: "<kpi> change (after minus before)",
    # "<kpi> delta variant N (after minus before)". A bare "change" does not —
    # "<kpi> before the change" is a BEFORE value.
    if "after minus before" in label or re.search(r"\bdelta\b", label):
        return "delta"
    if "value minus limit" in label or "excess above" in label:
        return "excess"
    if "limit minus value" in label or "margin" in label:
        return "margin"
    if re.search(r"\blimit\b", label):
        return "limit"
    if field == "before" or re.search(r"\bbefore\b", label):
        return "before"
    if field == "after" or re.search(r"\bafter\b", label):
        return "after"
    return "value"


def ref_subject(ref: dict) -> frozenset:
    """The quantity a ref's label names, as a set of words; empty when it names none."""
    label = re.sub(r"\[[^\]]*\]", " ", str(ref.get("label") or "").lower())
    return frozenset(t for t in re.split(r"[^0-9a-zà-ÿ]+", label)
                     if len(t) > 2 and t not in _NOT_SUBJECT)


def ref_identifiers(ref: dict) -> frozenset:
    """What tells two readings of one quantity apart: EW-1, variant 2, n50, v1.xlsx.

    Review, round two: dropping short and digit-bearing words reduced the EW-1 and
    EW-2 walls to one subject, and variant 1 to variant 2. A unit ("m2") is not an
    identifier.
    """
    label = str(ref.get("label") or "").lower()
    ids = set(re.findall(r"[\w.-]+\.xls[xm]?", label))
    ids |= {f"variant{n}" for n in re.findall(r"\bvariant\s*(\d+)", label)}
    for token in re.findall(r"(?<![\w-])[a-zäöü]{1,4}-?\d+[a-z]?(?![\w-])",
                            re.sub(r"[_\[\]!()]", " ", label)):
        if _unit_key(token) is None:
            ids.add(token.replace("-", ""))
    return frozenset(ids)


def same_subject(a: dict, b: dict) -> bool:
    """Do two refs name the same quantity? One label's words must contain the other's,
    and whatever identifies a reading (a wall, a variant, a file) must be identical."""
    sa, sb = ref_subject(a), ref_subject(b)
    return (bool(sa) and bool(sb) and (sa <= sb or sb <= sa)
            and ref_identifiers(a) == ref_identifiers(b))


def announced_roles(text: str, start: int, end: int) -> frozenset:
    """The readings the prose announces for the figure at ``text[start:end]``.

    Two places only. Immediately before the figure: walking back over `_FILLERS`
    ("limit of 15", "the new value is 28.16"), the next word must be a strong role
    word — "meets the criterion WITH 15" announces nothing. And between the figure
    and its citation, where a direction word counts too ("44.42 above [ref]").
    """
    found: set = set()
    words = re.findall(r"[^\s()\[\],;]+", text[max(0, start - 80):start])
    for word in reversed(words[-4:]):
        bare = word.strip(".:").lower()
        if word in ("=", ":") or bare in _FILLERS:
            continue
        found |= {role for role, rx in _ROLE_RES.items() if rx.fullmatch(bare)}
        found |= {role for role, marks in _ROLE_SYMBOLS.items() if bare in marks}
        break
    gap = text[start:end]
    found |= {role for role, rx in _GAP_RES.items() if rx.search(gap)}
    found |= {role for role, marks in _ROLE_SYMBOLS.items() if any(m in gap for m in marks)}
    return frozenset(found)

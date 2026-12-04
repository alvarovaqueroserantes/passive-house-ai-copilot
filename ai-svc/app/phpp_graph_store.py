"""Cross-turn persistence for compiled PHPP graphs + the full knowledge model (SQLite + gzip).

The ``query_phpp_graph`` copilot tool compiles a PHPP workbook into a ``GraphModel``
(formula dependency DAG) and a ``KnowledgeModel`` (named ranges, validations, labels)
via ``phpp_bridge.compile_graph`` / ``phpp_bridge.build_knowledge``. Recompiling a
large workbook on every turn is expensive, so this store keeps the compiled artifacts
on disk keyed by the platform's ``file_id``, so a compiled graph + named ranges survive
a process restart and can be answered from cache.

Design (mirrors projects.py / conversations.py):
- stdlib ``sqlite3``, WAL mode, a shared lock + singleton connection, schema self-heals
  on connect (including in-place ``ALTER TABLE`` migrations for older DBs). Shares the
  same DB file as conversations/projects (``settings.DB_PATH``).
- The ``GraphModel`` is serialized to gzip JSON (``data/phpp_graphs/{key}.json.gz``) via
  ``GraphModel.save()``; the full ``KnowledgeModel`` (labels, validations, cell_names,
  domains, sheets — everything but ``named_ranges``, which is queryable relationally) is
  serialized alongside it as a second gzip JSON sidecar,
  ``data/phpp_graphs/{key}.knowledge.json.gz``. The DB stores only the two paths +
  metadata + one row per named range (queryable without deserializing either artifact).
- ``{key}`` is the workbook's ``content_sha256`` when known, NOT the per-upload
  ``file_id``. Re-uploading a byte-identical workbook under a new ``file_id`` (a common
  occurrence — the same session file gets re-uploaded across turns/restarts) then reuses
  the same on-disk artifacts instead of writing a fresh multi-MB copy every time;
  ``delete()`` only unlinks an artifact once no other ``file_id`` row still points at it.

Knowledge-model completeness (see ``docs/phpp-graph.md``):
- ``phpp.extract.build_knowledge`` (openpyxl-based) already assembles labels,
  cell_names, domains, sheets and a *first pass* at validations — but openpyxl silently
  drops ``x14:`` extension data validations (a documented openpyxl limitation) and never
  resolves a named-range-backed dropdown's ``formula1`` to actual option strings.
  ``_extract_validations_from_xml`` re-derives the validations list by reading the raw
  worksheet XML (+ ``x14`` extLst) directly, resolves named-range/range-backed
  ``formula1`` values, and reads back real option strings — see its docstring.
- A missing knowledge sidecar (an artifact written before this module existed, or one
  that failed to write) is a loud, logged condition, never a silent empty vocabulary:
  ``load()`` returns ``full_knowledge=None`` with a warning, and callers (``phpp_brain``)
  treat that as "rebuild the knowledge layer", not "the workbook has no labels".
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import re
import sqlite3
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Optional

from . import sqlite_store
from .settings import env_int, settings

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None

# Gzip GraphModel + knowledge-sidecar artifacts live next to the SQLite file, under
# data/phpp_graphs/.
DB_PATH = settings.DB_PATH
GRAPHS_DIR = Path(DB_PATH).parent / "phpp_graphs"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS phpp_imports (
    file_id        TEXT PRIMARY KEY,
    source_name    TEXT,
    content_sha256 TEXT,
    template_type  TEXT,
    phpp_version   TEXT,
    language       TEXT,
    graph_path     TEXT,
    knowledge_path TEXT,
    meta_json      TEXT,
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS phpp_named_ranges (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id    TEXT NOT NULL REFERENCES phpp_imports(file_id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    sheet      TEXT,
    coord      TEXT,
    cells_json TEXT,
    is_range   INTEGER DEFAULT 0,
    domain     TEXT,
    size       INTEGER
);
CREATE INDEX IF NOT EXISTS idx_nr_file ON phpp_named_ranges(file_id, name);
"""

# Columns added after the original schema shipped — self-healed via ALTER TABLE so an
# existing DB file upgrades in place instead of needing a manual migration.
_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("phpp_imports", "ALTER TABLE phpp_imports ADD COLUMN knowledge_path TEXT"),
)


def _now() -> float:
    return time.time()


def _migrate(conn: sqlite3.Connection) -> None:
    for table, ddl in _MIGRATIONS:
        m = re.search(r"ADD COLUMN (\w+)", ddl)
        if not m:
            continue
        cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if m.group(1) not in cols:
            conn.execute(ddl)


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is not None:
        return _conn
    # The pragmas are stated, not defaulted — see app/sqlite_store.py.
    #
    # There is deliberately NO ``conversations.guard_production_db`` here, and
    # that is not an omission: conftest.py records the reason — a refusal in this
    # store turns five tests in ``test_phpp_graph_levers.py`` into skips, because
    # their module-scoped ``reference_session`` reads a real ``phpp_imports`` row.
    #
    # ``busy_timeout_ms=5000`` is what this store has always run, but only because
    # it omitted ``timeout=`` and got the sqlite3 module default (measured:
    # ``sqlite3.connect`` with no ``timeout=`` reads back ``busy_timeout 5000``,
    # ``timeout=10.0`` reads back 10000). It is written out so the difference from
    # the 10000 its four siblings use is a visible number rather than a missing
    # keyword; raising it is a behaviour change and does not ride a move.
    conn = sqlite_store.connect(
        DB_PATH,
        check_same_thread=False,
        busy_timeout_ms=5000,
        journal_mode="WAL",
        foreign_keys=True,
    )
    conn.executescript(_SCHEMA)  # idempotent — self-heals on first connect
    _migrate(conn)
    conn.commit()
    _conn = conn
    return conn


def init_db() -> None:
    with _lock:
        _connect()


def _graph_path(key: str) -> Path:
    return GRAPHS_DIR / f"{key}.json.gz"


def _knowledge_path(key: str) -> Path:
    return GRAPHS_DIR / f"{key}.knowledge.json.gz"


def _storage_key(file_id: str, meta: dict) -> str:
    """The key artifacts are written under: content hash when known, else ``file_id``.

    This is the dedup mechanism: two different ``file_id`` uploads of byte-identical
    workbook content share one on-disk graph + knowledge artifact.
    """
    return meta.get("content_sha256") or file_id


def _named_ranges_of(knowledge) -> dict:
    """Return the ``name -> metadata`` dict from a KnowledgeModel or plain dict.

    Accepts the ``KnowledgeModel`` returned by ``phpp_bridge.build_knowledge`` (which
    carries ``.named_ranges``) or a plain dict with a ``"named_ranges"`` key, so the
    store does not hard-couple to the brain's dataclass.
    """
    if knowledge is None:
        return {}
    if hasattr(knowledge, "named_ranges"):
        return knowledge.named_ranges or {}
    if isinstance(knowledge, dict):
        return knowledge.get("named_ranges") or {}
    return {}


# `cell_context` carries the row label, column header and unit per cell — the words
# a person uses for a number. Leaving it out of this tuple silently dropped it on
# every store round-trip, so a restored session could report that something
# contributed 5,004 kWh/a and not that it was the windows.
_FULL_KNOWLEDGE_FIELDS = ("labels", "validations", "cell_names", "domains", "sheets",
                          "cell_context")


def _full_knowledge_payload(knowledge) -> dict:
    """Everything in a KnowledgeModel except ``named_ranges`` (stored relationally).

    Prefers ``KnowledgeModel.to_payload()`` (the shape ``phpp.extract`` already
    produces) over re-deriving field access by hand, so this store stays a consumer of
    that contract rather than a second implementation of it.
    """
    if knowledge is not None and hasattr(knowledge, "to_payload"):
        payload = dict(knowledge.to_payload())
        payload.pop("named_ranges", None)
        for field in _FULL_KNOWLEDGE_FIELDS:
            payload.setdefault(field, {} if field != "validations" else [])
        return payload
    if isinstance(knowledge, dict):
        return {f: knowledge.get(f, ({} if f != "validations" else [])) for f in _FULL_KNOWLEDGE_FIELDS}
    return {f: ({} if f != "validations" else []) for f in _FULL_KNOWLEDGE_FIELDS}


def _write_gzip_json(path: Path, obj: Any) -> None:
    """Atomic gzip-JSON write (tmp + rename), mirroring ``GraphModel.save``'s pattern."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def _read_gzip_json(path: Path) -> Optional[Any]:
    """Read a gzip-JSON artifact, or ``None`` (+ warning) when missing/corrupt.

    Never raises: a knowledge sidecar is a best-effort cache, and its absence must be
    a loud, logged degrade (caller rebuilds), never a silent empty result mistaken for
    "this workbook genuinely has no labels".
    """
    if not path.exists():
        logger.warning("phpp_graph_store: knowledge sidecar missing at %s", path)
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:  # noqa: BLE001
        logger.warning("phpp_graph_store: knowledge sidecar at %s is corrupt: %s", path, exc)
        return None


def _load_graph(path: Path):
    """Rehydrate a ``GraphModel`` from its gzip JSON artifact.

    Goes through ``phpp_bridge`` so the anti-corruption layer stays the only module
    that imports ``phpp.*``; the bridge promoted the brain to an importable package at
    its own import time, so we just reach its already-bound module handle.
    """
    from . import phpp_bridge

    if phpp_bridge._graph_engine is None:
        raise phpp_bridge.BrainUnavailable("phpp-graph extraction brain not importable")
    if not path.exists():
        # A row can outlive its artifact — the cache was cleared, the file was moved,
        # a partial write was rolled back. That is a miss, and the caller recompiles.
        # Raising instead made a deleted cache crash every caller, which is the same
        # mistake as restoring a session whose sidecar predates a field.
        logger.warning("phpp_graph_store: graph artifact missing at %s — treating "
                       "as a cache miss so it recompiles", path)
        return None
    return phpp_bridge._graph_engine.GraphModel.load(path)


# ── raw-XML data-validation extraction ──────────────────────────────────────────────
#
# openpyxl's ``ws.data_validations.dataValidation`` (used by ``phpp.extract``) drops
# Excel's ``x14:`` extension validations entirely (a documented openpyxl limitation —
# it warns "Data Validation extension is not supported and will be removed" on load)
# and never resolves a dropdown's ``formula1`` (often a bare defined name, e.g.
# ``PHPP_Daten_Status``) to the actual option strings a user sees. Both matter here:
# on the real PHPP_EN_V10.6 workbook, 3 of 230 validations are x14-only, and ~155 of
# the 199 list-type ones are named-range-backed. This reads the raw worksheet XML
# (+ the x14 extLst) directly, so nothing openpyxl drops is lost.

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_X14_NS = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
_XM_NS = "http://schemas.microsoft.com/office/excel/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

# A formula1 that is a plain cell/range reference, optionally sheet-qualified
# (``$BB$1032:$BB$1034``, ``Data!$J$331:$J$358``) — as opposed to a bare defined name
# (``PHPP_Daten_Status``, no digits) or a formula (``IF(...)``, has parens/commas).
_CELL_RANGE_RE = re.compile(
    r"^(?:(?:'(?P<sheet_q>[^']+)')|(?P<sheet_u>[A-Za-z_][A-Za-z0-9_.]*))?!?"
    r"\$?(?P<c1>[A-Z]{1,3})\$?(?P<r1>\d+)"
    r"(?::\$?(?P<c2>[A-Z]{1,3})\$?(?P<r2>\d+))?$"
)

_MAX_OPTIONS = 200  # cap read-back option strings per validation (e.g. a 989-row list)


def _sheet_file_map(zf: zipfile.ZipFile) -> tuple[dict[str, str], ET.Element]:
    """``{sheet name: "xl/worksheets/sheetN.xml"}`` from workbook.xml + its rels."""
    wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
    rels_xml = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    rel_map = {
        rel.get("Id"): rel.get("Target")
        for rel in rels_xml.findall(f"{{{_PKG_REL_NS}}}Relationship")
    }
    sheets: dict[str, str] = {}
    sheets_el = wb_xml.find(f"{{{_MAIN_NS}}}sheets")
    if sheets_el is None:
        return sheets, wb_xml
    for sh in sheets_el.findall(f"{{{_MAIN_NS}}}sheet"):
        name = sh.get("name")
        rid = sh.get(f"{{{_REL_NS}}}id")
        target = rel_map.get(rid)
        if name and target:
            # Targets are relative to xl/ ("worksheets/sheet1.xml") in most writers, but
            # some (e.g. openpyxl) emit a package-absolute path ("/xl/worksheets/...").
            target = target.lstrip("/")
            sheets[name] = target if target.startswith("xl/") else f"xl/{target}"
    return sheets, wb_xml


def _defined_names_from_xml(wb_xml: ET.Element) -> dict[str, str]:
    out: dict[str, str] = {}
    dn_el = wb_xml.find(f"{{{_MAIN_NS}}}definedNames")
    if dn_el is None:
        return out
    for dn in dn_el.findall(f"{{{_MAIN_NS}}}definedName"):
        name = dn.get("name")
        if name and not name.startswith("_xlnm"):
            out[name] = "".join(dn.itertext()).strip()
    return out


def _resolve_formula1(formula1: Optional[str], current_sheet: str,
                       defined_names: dict[str, str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Resolve a validation's ``formula1`` to ``(sheet, "A1:B2", named_range_used)``.

    Three outcomes: a direct (same-sheet or cross-sheet) range reference; a bare
    identifier that matches a workbook defined name, resolved through it (the
    "named-range-backed" case); or an unresolvable formula (``IF(...)``, ``INDEX(...)``
    etc.) — all three all return ``(None, None, None)`` only for the last case.
    """
    text = (formula1 or "").strip()
    if not text:
        return None, None, None
    raw = text.lstrip("=")
    m = _CELL_RANGE_RE.match(raw)
    if m and m.group("c1") and m.group("r1"):
        sheet_name = m.group("sheet_q") or m.group("sheet_u") or current_sheet
        c1, r1, c2, r2 = m.group("c1"), m.group("r1"), m.group("c2"), m.group("r2")
        ref = f"{c1}{r1}" if not c2 else f"{c1}{r1}:{c2}{r2}"
        return sheet_name, ref, None
    ident = raw.strip("'\"")
    target = defined_names.get(ident)
    if target:
        m2 = re.match(r"^(?:'([^']+)'|([^!]+))!(.+)$", target)
        if m2:
            sheet_name = (m2.group(1) or m2.group(2)).strip()
            ref = m2.group(3).replace("$", "")
            return sheet_name, ref, ident
    return None, None, None


def _parse_range(ref: str) -> tuple[int, int, int, int]:
    """``"J331:J358"`` or ``"D331"`` -> ``(min_row, max_row, min_col, max_col)`` (1-based)."""
    from openpyxl.utils import column_index_from_string, range_boundaries

    if ":" in ref:
        min_col, min_row, max_col, max_row = range_boundaries(ref)
    else:
        m = re.match(r"^([A-Z]{1,3})(\d+)$", ref)
        col = column_index_from_string(m.group(1))
        row = int(m.group(2))
        min_col = max_col = col
        min_row = max_row = row
    return min_row, max_row, min_col, max_col


def _read_options(values_wb, sheet: str, ref: str) -> Optional[list]:
    """Read back option strings for a resolved validation-source range (capped, best-effort)."""
    try:
        ws = values_wb[sheet]
    except Exception:  # noqa: BLE001 — sheet renamed/missing since the ref was written
        return None
    try:
        min_row, max_row, min_col, max_col = _parse_range(ref)
    except Exception:  # noqa: BLE001
        return None
    capped_max_row = min(max_row, min_row + _MAX_OPTIONS - 1)
    out = []
    try:
        for row in ws.iter_rows(min_row=min_row, max_row=capped_max_row,
                                 min_col=min_col, max_col=max_col, values_only=True):
            for v in row:
                if v not in (None, ""):
                    out.append(v)
    except Exception:  # noqa: BLE001 — never let a bad range break the whole extraction
        return None
    return out or None


def _extract_validations_from_xml(path: str | Path) -> list[dict]:
    """The full, resolved data-validation list for ``path`` (raw XML, x14 included).

    Each entry: ``{sheet, target_ranges, type, formula1, formula2, allow_blank,
    source: "main"|"x14", named_range, resolved_sheet, resolved_ref, options}``.
    ``named_range`` is set exactly when ``formula1`` was a bare defined name (the
    "named-range-backed" case); ``options`` is the read-back list of option strings
    when the source resolved to a concrete cell range (capped at 200).
    """
    path = Path(path)
    out: list[dict] = []
    with zipfile.ZipFile(path) as zf:
        sheets, wb_xml = _sheet_file_map(zf)
        defined_names = _defined_names_from_xml(wb_xml)
        for sheet_name, target in sheets.items():
            try:
                data = zf.read(target)
            except KeyError:
                continue
            root = ET.fromstring(data)
            for dv in root.findall(f"{{{_MAIN_NS}}}dataValidations/{{{_MAIN_NS}}}dataValidation"):
                f1_el = dv.find(f"{{{_MAIN_NS}}}formula1")
                f2_el = dv.find(f"{{{_MAIN_NS}}}formula2")
                f1 = f1_el.text if f1_el is not None else None
                f2 = f2_el.text if f2_el is not None else None
                rs, ref, named = _resolve_formula1(f1, sheet_name, defined_names)
                out.append({
                    "sheet": sheet_name,
                    "target_ranges": (dv.get("sqref") or "").split(),
                    "type": dv.get("type"),
                    "formula1": f1, "formula2": f2,
                    "allow_blank": dv.get("allowBlank") == "1",
                    "source": "main",
                    "named_range": named, "resolved_sheet": rs, "resolved_ref": ref,
                })
            for ext in root.findall(f"{{{_MAIN_NS}}}extLst/{{{_MAIN_NS}}}ext"):
                for dv in ext.findall(f"{{{_X14_NS}}}dataValidations/{{{_X14_NS}}}dataValidation"):
                    f1_el = dv.find(f"{{{_X14_NS}}}formula1/{{{_XM_NS}}}f")
                    sqref_el = dv.find(f"{{{_XM_NS}}}sqref")
                    f1 = f1_el.text if f1_el is not None else None
                    sqref = sqref_el.text if sqref_el is not None else ""
                    rs, ref, named = _resolve_formula1(f1, sheet_name, defined_names)
                    out.append({
                        "sheet": sheet_name,
                        "target_ranges": sqref.split(),
                        "type": dv.get("type"),
                        "formula1": f1, "formula2": None,
                        "allow_blank": dv.get("allowBlank") == "1",
                        "source": "x14",
                        "named_range": named, "resolved_sheet": rs, "resolved_ref": ref,
                    })

    # Resolve option strings for list-type validations that resolved to a concrete
    # range. One extra openpyxl (read-only, data-only) pass, scoped to just the
    # resolved ranges via iter_rows — cheap even for the ~200 validations this finds.
    resolvable = [v for v in out if v["type"] == "list" and v["resolved_ref"]]
    if resolvable:
        try:
            import openpyxl
            values_wb = openpyxl.load_workbook(path, data_only=True, read_only=True, keep_links=False)
            try:
                for v in resolvable:
                    v["options"] = _read_options(values_wb, v["resolved_sheet"], v["resolved_ref"])
            finally:
                values_wb.close()
        except Exception as exc:  # noqa: BLE001 — options are a best-effort enrichment
            logger.warning("phpp_graph_store: could not read back validation options for %s: %s", path, exc)
            for v in resolvable:
                v.setdefault("options", None)
    for v in out:
        v.setdefault("options", None)
    return out


def save(file_id: str, graph, knowledge, meta: Optional[dict] = None, *,
         source_path: Optional[str | Path] = None) -> None:
    """Persist a compiled graph + full knowledge model keyed by ``file_id`` (idempotent).

    Writes the ``GraphModel`` and the knowledge sidecar under a content-hash key when
    ``meta["content_sha256"]`` is set (falls back to ``file_id`` otherwise, preserving
    prior behaviour for callers that don't know the hash), stores their paths +
    metadata in ``phpp_imports``, and one row per named range in ``phpp_named_ranges``.
    Re-saving the same ``file_id`` replaces prior rows but preserves the original
    ``created_at``.

    ``source_path``, when given, triggers the raw-XML validation re-extraction
    (:func:`_extract_validations_from_xml`), which supersedes whatever validations
    ``knowledge`` carried (openpyxl's, missing x14 + unresolved options). A failure
    there degrades loudly (logged) to the openpyxl-derived validations, never silently.
    """
    now = _now()
    meta = meta or {}
    key = _storage_key(file_id, meta)

    GRAPHS_DIR.mkdir(parents=True, exist_ok=True)
    gpath = _graph_path(key)
    if not gpath.exists():
        # Content-addressed: identical bytes already produced identical graph JSON —
        # this is the dedup payoff (skip rewriting a multi-MB artifact on a re-upload).
        graph.save(gpath)

    full_knowledge = _full_knowledge_payload(knowledge)
    if source_path is not None:
        try:
            xml_validations = _extract_validations_from_xml(source_path)
            if xml_validations:
                full_knowledge["validations"] = xml_validations
        except Exception as exc:  # noqa: BLE001 — degrade loudly, keep openpyxl's list
            logger.warning(
                "phpp_graph_store: raw-XML validation extraction failed for %s (%s) — "
                "keeping the openpyxl-derived validations (x14 extensions will be "
                "missing, dropdown options unresolved)", source_path, exc,
            )

    kpath = _knowledge_path(key)
    _write_gzip_json(kpath, full_knowledge)

    with _lock:
        conn = _connect()
        # Preserve created_at across an idempotent re-save.
        created = now
        prev = conn.execute(
            "SELECT created_at FROM phpp_imports WHERE file_id = ?", (file_id,)
        ).fetchone()
        if prev is not None:
            created = prev["created_at"]
        # Delete children first so the REPLACE below never cascades them away.
        conn.execute("DELETE FROM phpp_named_ranges WHERE file_id = ?", (file_id,))
        conn.execute(
            "INSERT OR REPLACE INTO phpp_imports"
            " (file_id, source_name, content_sha256, template_type, phpp_version,"
            "  language, graph_path, knowledge_path, meta_json, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                file_id,
                meta.get("source_file") or meta.get("source_name"),
                meta.get("content_sha256"),
                meta.get("template_type"),
                meta.get("phpp_version"),
                meta.get("language"),
                str(gpath),
                str(kpath),
                json.dumps(meta, ensure_ascii=False),
                created,
                now,
            ),
        )
        for name, nr in _named_ranges_of(knowledge).items():
            cells = nr.get("cells") or []
            conn.execute(
                "INSERT INTO phpp_named_ranges"
                " (file_id, name, sheet, coord, cells_json, is_range, domain, size)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (
                    file_id,
                    name,
                    nr.get("sheet"),
                    cells[0] if len(cells) == 1 else None,
                    json.dumps(cells, ensure_ascii=False),
                    1 if nr.get("is_range") else 0,
                    nr.get("domain"),
                    nr.get("size", len(cells)),
                ),
            )
        conn.commit()
    _seed_concept_bindings(file_id, meta, _named_ranges_of(knowledge).keys())


def _seed_concept_bindings(file_id: str, meta: dict, names) -> None:
    """Bind F4's concepts to this workbook's defined names, after the import lands.

    F4 built `workbook_bindings` and `seed_from_named_ranges` and nothing in production
    called the second one, so every concept's Brain A facet was empty on a real file —
    which made a supplier research mission impossible to plan, because `DOC 06 §3`
    refuses one with no workbook anchor. This is the missing half.

    Keyed on the storage key rather than `file_id`, so two byte-identical uploads share
    one set of bindings exactly as they share one graph artifact.

    It cannot fail the import. A workbook whose concepts do not bind is a workbook with
    fewer answerable questions; a workbook that would not import because a binding
    table refused a row is a customer who cannot use the product.
    """
    try:
        from .cognition import bindings as _bindings
        _bindings.sync_registry()
        _bindings.seed_from_named_ranges(_storage_key(file_id, meta or {}),
                                         [str(n) for n in names])
    except Exception:  # pragma: no cover - never at the cost of an import
        logger.warning("concept bindings were not seeded for %s", file_id, exc_info=True)


def load_metadata(file_id: str) -> Optional[dict]:
    """Read import metadata without deserialising the graph or knowledge sidecar.

    Capability/layout checks run on every request, including warm sessions. A
    full PHPP graph can contain hundreds of thousands of nodes; loading it here
    turned a SQLite lookup into seconds of CPU and memory work per tool call.
    This is metadata, not a claim that the graph artifact is ready to query.
    """
    with _lock:
        row = _connect().execute(
            "SELECT meta_json FROM phpp_imports WHERE file_id = ?", (file_id,)
        ).fetchone()
        if row is None or not _compiler_matches(row["meta_json"]):
            return None
        return json.loads(row["meta_json"]) if row["meta_json"] else {}


def load(file_id: str) -> Optional[dict]:
    """Return ``{"graph", "knowledge", "full_knowledge", "meta"}`` for a saved import.

    ``knowledge`` is the lightweight ``name -> {sheet, coord, cells, domain, size}``
    dict rebuilt from ``phpp_named_ranges``. ``full_knowledge`` is the sidecar payload
    (``labels``, ``validations``, ``cell_names``, ``domains``, ``sheets``) — ``None``
    (with a logged warning) when the sidecar is missing or corrupt, so a caller can
    tell "no sidecar was ever written" apart from "this workbook has no labels".
    Returns ``None`` when ``file_id`` has no row at all.
    """
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT * FROM phpp_imports WHERE file_id = ?", (file_id,)
        ).fetchone()
        if row is None:
            return None
        if not _compiler_matches(row["meta_json"]):
            # Built by a different compiler. Rehydrating it would answer with a
            # graph the current parser would not produce.
            return None
        graph_path = row["graph_path"]
        knowledge_path = row["knowledge_path"] if "knowledge_path" in row.keys() else None
        meta_json = row["meta_json"]
        nr_rows = conn.execute(
            "SELECT name, sheet, coord, cells_json, is_range, domain, size"
            " FROM phpp_named_ranges WHERE file_id = ? ORDER BY name",
            (file_id,),
        ).fetchall()

    graph = _load_graph(Path(graph_path))
    if graph is None:
        # The row outlived its artifact. Returning the row without a graph would hand
        # callers a session that looks restored and answers nothing.
        return None
    knowledge = {
        r["name"]: {
            "sheet": r["sheet"],
            "coord": r["coord"],
            "cells": json.loads(r["cells_json"]) if r["cells_json"] else [],
            "domain": r["domain"],
            "size": r["size"],
        }
        for r in nr_rows
    }
    full_knowledge = _read_gzip_json(Path(knowledge_path)) if knowledge_path else None
    # A sidecar written before a field existed restores a session that is missing it,
    # and nothing downstream can tell that apart from a workbook that genuinely has
    # none. That is how the label work shipped and stayed invisible: every restore
    # dropped `cell_context` and the transmission rows came back as "=". Treat an
    # incomplete sidecar as a miss so the caller recompiles rather than answering
    # from a vocabulary-less graph.
    if full_knowledge and full_knowledge.get("labels") and not full_knowledge.get("cell_context"):
        logger.warning(
            "phpp_graph_store: knowledge sidecar for %s predates cell_context "
            "(%d labels, no per-cell context) — treating as stale so it rebuilds",
            file_id, len(full_knowledge.get("labels") or {}),
        )
        full_knowledge = None
    return {
        "graph": graph,
        "knowledge": knowledge,
        "full_knowledge": full_knowledge,
        "meta": json.loads(meta_json) if meta_json else {},
    }


def delete(file_id: str) -> None:
    """Remove a saved import: DB row (CASCADE removes named ranges) + artifacts.

    The graph/knowledge artifacts are content-hash-keyed and may be shared with other
    ``file_id`` rows (re-uploads of the same workbook) — they are only unlinked once
    this was the last row referencing them.
    """
    with _lock:
        conn = _connect()
        row = conn.execute(
            "SELECT graph_path, knowledge_path FROM phpp_imports WHERE file_id = ?",
            (file_id,),
        ).fetchone()
        conn.execute("DELETE FROM phpp_imports WHERE file_id = ?", (file_id,))
        conn.commit()
        if row is None:
            return
        for path_str in (row["graph_path"], row["knowledge_path"]):
            if not path_str:
                continue
            still_used = conn.execute(
                "SELECT 1 FROM phpp_imports WHERE graph_path = ? OR knowledge_path = ?",
                (path_str, path_str),
            ).fetchone()
            if not still_used:
                Path(path_str).unlink(missing_ok=True)


def _compiler_of(meta_json: Optional[str]) -> Optional[str]:
    try:
        return (json.loads(meta_json) or {}).get("compiler") if meta_json else None
    except (ValueError, TypeError):
        return None


def _compiler_matches(meta_json: Optional[str]) -> bool:
    """Whether a stored row was built by the compiler running now.

    A row with NO ``compiler`` is treated as a match, not as a miss. Those are
    the artifacts written before this field existed; failing them would recompile
    every workbook in the store on the deploy that introduced the check, which is
    a self-inflicted outage rather than a correctness fix. They age out through
    the LRU, and the next save records the tag.
    """
    stored = _compiler_of(meta_json)
    if stored is None:
        return True
    try:
        from . import phpp_bridge
    except Exception:  # noqa: BLE001 - the bridge is optional at import time
        return True
    return stored == phpp_bridge.COMPILER_TAG


def has(file_id: str) -> bool:
    """Whether a usable artifact exists — usable INCLUDING by this compiler.

    `graph_status` reports readiness from this, so a row built by a previous
    compiler must answer False here or the upload flow tells the user the graph
    is ready and the next query recompiles anyway.
    """
    with _lock:
        conn = _connect()
        r = conn.execute(
            "SELECT meta_json FROM phpp_imports WHERE file_id = ?", (file_id,)
        ).fetchone()
    return r is not None and _compiler_matches(r["meta_json"])


# ── bounded growth ───────────────────────────────────────────────────────────

#: Keep at most this many compiled-graph artifacts on disk.
#:
#: A miss is not data loss — `load()` returns None and the next request
#: recompiles, measured at 88 s — but it is 88 s of somebody's turn, so the cap
#: is generous rather than tight. 64 artifacts at the reference workbook's
#: 13.5 MB is ~900 MB, which is the order of magnitude worth bounding on a
#: single VPS. Set `PLATFORM_PHPP_GRAPHS_KEEP=0` to disable the LRU half entirely;
#: the orphan half always runs, because an orphan is never worth keeping.
GRAPHS_KEEP = env_int("PLATFORM_PHPP_GRAPHS_KEEP", 64)


def sweep_artifacts(*, keep: Optional[int] = None) -> dict:
    """Collect compiled-graph artifacts nothing references. Never raises.

    WHY THIS EXISTS. `data/phpp_graphs/` had no bound of any kind. Artifacts are
    removed only by `delete()`, which is reached only from `DELETE /files/{id}` —
    a route with no caller in `web/src`, so in practice nothing has ever removed
    one. Every distinct workbook anybody has ever uploaded is still on that disk,
    on the same disk the database and the backups live on.

    TWO COLLECTORS, AND THE ORDER MATTERS.

    1. ORPHANS: a file under `GRAPHS_DIR` that no `phpp_imports` row names. That
       is the result of a `delete()` that removed the row and then failed to
       unlink, or of a schema key that moved. An orphan is unreachable by
       construction — nothing can ever load it — so removing one costs nothing
       and this half is not configurable.

    2. THE LRU, over what is left. This one CAN cost: it removes an artifact a
       live row still names, and the next request for that workbook pays the
       88 s recompile. `load()` already treats a missing file as a miss
       (`_read_graph` returns None), so the behaviour is correct — just slow.
       That is why the cap is 64 rather than something tight, and why it is the
       half an operator can switch off.

    The refcount rule from `delete()` is preserved: artifacts are content-hash
    keyed, so several rows can name one file. A file is only removed when NO row
    names it.
    """
    report = {"swept": False, "root": str(GRAPHS_DIR), "orphans": 0,
              "lru": 0, "bytes": 0, "kept": 0, "errors": 0}
    limit = GRAPHS_KEEP if keep is None else int(keep)
    try:
        if not GRAPHS_DIR.is_dir():
            report["swept"] = True      # nothing compiled yet is a clean sweep
            return report

        with _lock:
            conn = _connect()
            rows = conn.execute(
                "SELECT graph_path, knowledge_path FROM phpp_imports").fetchall()
        referenced = {str(Path(p)) for row in rows
                      for p in (row["graph_path"], row["knowledge_path"]) if p}

        on_disk = [p for p in GRAPHS_DIR.iterdir() if p.is_file()]
        report["swept"] = True

        survivors = []
        for path in on_disk:
            if str(path) in referenced:
                survivors.append(path)
                continue
            try:
                size = path.stat().st_size
                path.unlink()
                report["orphans"] += 1
                report["bytes"] += size
            except OSError:
                report["errors"] += 1

        if limit > 0 and len(survivors) > limit:
            survivors.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for path in survivors[limit:]:
                try:
                    size = path.stat().st_size
                    path.unlink()
                    report["lru"] += 1
                    report["bytes"] += size
                except OSError:
                    report["errors"] += 1
            report["kept"] = limit
        else:
            report["kept"] = len(survivors)

        if report["orphans"] or report["lru"]:
            logger.info("phpp_graphs swept: %d orphan(s), %d over the cap of %d, "
                        "%d bytes freed", report["orphans"], report["lru"],
                        limit, report["bytes"])
        return report
    except Exception:  # noqa: BLE001 — a sweep never breaks the caller
        logger.exception("phpp_graphs sweep failed")
        report["errors"] += 1
        return report

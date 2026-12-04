"""Build-time pre-compilation: compile the PHPP workbook into a serialized
dependency graph + semantic knowledge layer, cached under build/ for fast
runtime instantiation without re-parsing the 9MB workbook on every request.
"""
from __future__ import annotations

import gzip
import json
import time
from pathlib import Path

import openpyxl

from . import build_manifest
from .config import REPO_ROOT, WORKBOOK_REFERENCE
from .extract import KnowledgeModel, build_knowledge
from .graph_engine import GraphModel, compile_workbook

BUILD_DIR = REPO_ROOT / "build"
GRAPH_CACHE = BUILD_DIR / "compiled_graph.json.gz"
KNOWLEDGE_CACHE = BUILD_DIR / "knowledge.json.gz"
#: Not ``*.json.gz``: ``tests/test_compact_graph.py`` globs that pattern for graphs.
MANIFEST = BUILD_DIR / "build_manifest.json"
PACKAGE_DIR = Path(__file__).resolve().parent


def build_graph(force: bool = False) -> GraphModel:
    BUILD_DIR.mkdir(exist_ok=True)
    if GRAPH_CACHE.exists() and not force:
        print(f"[build] Loading cached graph from {GRAPH_CACHE.name}")
        return GraphModel.load(GRAPH_CACHE)

    print(f"[build] Compiling {WORKBOOK_REFERENCE.name} ...")
    t0 = time.time()
    model = compile_workbook(
        path=WORKBOOK_REFERENCE,
        data_only_path=WORKBOOK_REFERENCE,  # same file has cached values
    )
    dt = time.time() - t0
    print(f"[build] Compiled {model.node_count} nodes, {model.edge_count} edges in {dt:.1f}s")
    print(f"[build] Taxonomy: {model.taxonomy_summary()}")
    model.save(GRAPH_CACHE)
    print(f"[build] Saved -> {GRAPH_CACHE.name}")
    return model


def build_knowledge_cache(model: GraphModel | None = None,
                          force: bool = False) -> KnowledgeModel:
    BUILD_DIR.mkdir(exist_ok=True)
    if KNOWLEDGE_CACHE.exists() and not force:
        print(f"[build] Loading cached knowledge from {KNOWLEDGE_CACHE.name}")
        with gzip.open(KNOWLEDGE_CACHE, "rt", encoding="utf-8") as f:
            payload = json.load(f)
        return _knowledge_from_payload(payload)

    model = model or build_graph()
    print(f"[build] Building semantic knowledge layer (named ranges + validations + labels) ...")
    t0 = time.time()
    wb = openpyxl.load_workbook(WORKBOOK_REFERENCE, data_only=False, read_only=False)
    # Cached values too: PHPP row labels are themselves formulas mirroring another
    # sheet, so without this pass the label layer reads formula strings.
    vwb = openpyxl.load_workbook(WORKBOOK_REFERENCE, data_only=True, read_only=False)
    km = build_knowledge(model, wb, vwb)
    wb.close()
    vwb.close()
    dt = time.time() - t0
    print(f"[build] Knowledge: {len(km.named_ranges)} named ranges, "
          f"{len(km.validations)} validations, {len(km.labels)} labels in {dt:.1f}s")
    with gzip.open(KNOWLEDGE_CACHE, "wt", encoding="utf-8") as f:
        json.dump(km.to_payload(), f)
    print(f"[build] Saved -> {KNOWLEDGE_CACHE.name}")
    return km


def _knowledge_from_payload(payload: dict) -> KnowledgeModel:
    km = KnowledgeModel()
    km.named_ranges = payload.get("named_ranges", {})
    km.cell_names = payload.get("cell_names", {})
    km.validations = payload.get("validations", [])
    km.labels = payload.get("labels", {})
    km.domains = payload.get("domains", {})
    km.sheets = payload.get("sheets", {})
    return km


def build_all(force: bool = False) -> tuple[GraphModel, KnowledgeModel]:
    """Build both artefacts; a FORCED build also writes the manifest that vouches for them.

    An unforced call may load either artefact from disk, so it never writes one:
    it cannot know what those files were built from.
    """
    if not force:
        model = build_graph()
        return model, build_knowledge_cache(model=model)
    BUILD_DIR.mkdir(exist_ok=True)
    inputs = build_manifest.current_inputs(PACKAGE_DIR, WORKBOOK_REFERENCE)
    build_manifest.discard(MANIFEST)
    model = build_graph(force=True)
    km = build_knowledge_cache(model=model, force=True)
    build_manifest.write(MANIFEST, inputs, [GRAPH_CACHE, KNOWLEDGE_CACHE])
    print(f"[build] Manifest -> {MANIFEST.name}")
    return model, km


def build_if_stale() -> bool:
    """Rebuild both artefacts unless the manifest proves they match what a build would
    write now. Returns whether it built. The canonical gate calls this, every run."""
    inputs = build_manifest.current_inputs(PACKAGE_DIR, WORKBOOK_REFERENCE)
    reasons = build_manifest.stale_reasons(MANIFEST, inputs,
                                           [GRAPH_CACHE, KNOWLEDGE_CACHE])
    if not reasons:
        print(f"[build] Reusing {GRAPH_CACHE.name} and {KNOWLEDGE_CACHE.name}: the "
              f"manifest matches (source {inputs['source_sha256'][:12]}, workbook "
              f"{inputs['workbook_sha256'][:12]}, {inputs['parser']}, schema "
              f"{inputs['schema']})")
        return False
    print("[build] Rebuilding: " + "; ".join(reasons))
    build_all(force=True)
    return True


def build_exact_values(force: bool = False) -> dict:
    """Step 4: recalculate with LibreOffice and merge exact values into the graph.

    Re-serializes the compiled graph so the stored artifact carries live,
    LibreOffice-verified exact values (not just the cached snapshot).
    """
    from .recalc import recalc_and_merge
    model = build_graph(force=force)
    print(f"[build] Recalculating {WORKBOOK_REFERENCE.name} with LibreOffice ...")
    report = recalc_and_merge(model, WORKBOOK_REFERENCE, out_path=GRAPH_CACHE)
    print(f"[build] Merged {report['merged']} exact values "
          f"({report['identical']} identical, {report['changed']} changed).")
    if report["changed"]:
        print(f"[build] WARNING: {report['changed']} cells had stale cached values.")
        for d in report["diffs"][:10]:
            print(f"    {d['coord']}: cached={d['cached']!r} recalc={d['recalc']!r}")
    print(f"[build] Saved exact values -> {GRAPH_CACHE.name}")
    return report


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(prog="python -m phpp.build", description=(
        "Compile the reference workbook into build/. Rebuilds unconditionally "
        "unless --if-stale is given."))
    parser.add_argument("--if-stale", action="store_true", help=(
        "reuse the artefacts when build/build_manifest.json matches the current "
        "source, workbook, parser and schema; rebuild otherwise"))
    if parser.parse_args().if_stale:
        build_if_stale()
    else:
        build_all(force=True)

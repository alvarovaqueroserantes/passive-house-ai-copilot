"""C0 probe — verify the Brain C answer-publication gap (and, after C1, its fix).

Run with an explicit scratch DB so it never touches the production file:

    PLATFORM_SEMANTIC_GRAPH_ENABLED=1 PLATFORM_DB_PATH=$(mktemp -d)/probe.sqlite3 \
        .venv/bin/python scripts/probe_brain_c_publication.py

It seeds one owner/project, records an airtightness decision through
``project_history.record_block``, runs ``toolkit.query_semantic_graph`` for the
``project_context`` lane, and reports:

  (a) whether a ``project_context_ref`` was minted (owner == author, kind=record,
      lane=project_context, carries approval_state);
  (b) what ``material_claims.descriptor_for_ref`` does with that ref TODAY;
  (c) how many refs surfaced and their approval_state distribution.

No product behaviour changes here — this is measurement only.
"""
from __future__ import annotations

import collections
import os
import sys
from pathlib import Path

# Running as ``python scripts/probe_...py`` puts scripts/ on the path, not the
# ai-svc root that holds the ``app`` package. Add it so the probe imports the
# same modules the server does.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    if os.environ.get("PLATFORM_SEMANTIC_GRAPH_ENABLED") != "1":
        print("REFUSING: set PLATFORM_SEMANTIC_GRAPH_ENABLED=1 for this probe.")
        return 2
    db = os.environ.get("PLATFORM_DB_PATH", "")
    if not db or "production" in db or db.endswith("arx.sqlite3"):
        print(f"REFUSING: set PLATFORM_DB_PATH to a scratch file, not {db!r}.")
        return 2

    from app import evidence, toolkit  # noqa: F401
    from app.settings import settings
    from app.cognition import project_history, temporal
    from app import memory
    import app.material_claims as material_claims

    print(f"settings.SEMANTIC_GRAPH_ENABLED = {settings.SEMANTIC_GRAPH_ENABLED}")
    print(f"settings.DB_PATH               = {settings.DB_PATH}")
    assert settings.SEMANTIC_GRAPH_ENABLED, "flag not read as enabled"

    memory.init_db()
    temporal.init_db()

    owner = "alvaro@example.com"
    project = "proj-casa-madrid"

    fact_id = project_history.record_block(
        scope=project, label="decisions_log",
        value="n50 airtightness target 0.45 1/h, tightened after the blower door",
        owner=owner)
    print(f"\nrecord_block -> fact_id = {fact_id!r}")
    assert fact_id, "record_block recorded nothing"

    ctx = {"owner": owner, "project_id": project}
    out = toolkit.query_semantic_graph({"query_type": "project_context"}, ctx)
    if out.get("error"):
        print(f"query_semantic_graph ERROR: {out['error']}")
        return 1

    refs = out["evidence"]
    print(f"\n(c) refs surfaced = {len(refs)}")
    approvals = collections.Counter(r.get("approval_state") for r in refs)
    print(f"(c) approval_state distribution = {dict(approvals)}")

    # (a) a project_context_ref is minted with the right shape
    material = {"owner": owner, "project_id": project, "workbooks": {}}
    print("\n--- per-ref ---")
    for r in refs:
        print(f"  ref_id={r['ref_id']} kind={r.get('kind')} lane={r.get('lane')} "
              f"author={r.get('author')} owner={r.get('source_owner')} "
              f"approval_state={r.get('approval_state')} value={r.get('value')!r}")
        assert r["kind"] == "record", "not a record kind"
        assert r["lane"] == "project_context", "not the project_context lane"
        assert r["source_owner"] == r["author"] == owner, "owner != author"
        assert r.get("approval_state"), "no approval_state on the ref"

        # (b) TODAY descriptor_for_ref drops it (no record x project_context branch)
        desc = material_claims.descriptor_for_ref(r, material)
        authority = None if desc is None else desc.get("authority")
        print(f"      descriptor_for_ref -> {authority if desc else None}")

    minted = bool(refs)
    dropped = all(material_claims.descriptor_for_ref(r, material) is None for r in refs)
    citable = [material_claims.descriptor_for_ref(r, material) for r in refs]
    citable = [c for c in citable if c is not None]

    print("\n=== C0 SUMMARY ===")
    print(f"(a) project_context_ref minted (owner==author, record, project_context, "
          f"approval_state): {minted}")
    print(f"(b) descriptor_for_ref returns None for every C ref TODAY: {dropped}")
    print(f"    -> citable QUALITATIVE claims from C refs: {len(citable)}")
    print(f"(c) refs = {len(refs)}; approval_state = {dict(approvals)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

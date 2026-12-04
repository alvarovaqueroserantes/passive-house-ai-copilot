"""Data freshness must date the CRAWL, not the checkout (R2.10, 2026-09-07).

`get_freshness()` dated the three BODYE extracts by the mtime of the file on disk.
An mtime answers "when did these bytes land here", and the answer is the checkout
in a clone and the image build in the container — so the deployed service reported
a July crawl as gathered today, and reset that claim on every deploy. A staleness
check that cannot fire is not a check, and this one had 90 days to fire in and
never got more than a few.

The dates now come from `bodye_extracted_data/PROVENANCE.json`, written by whoever
gathered the data (`scripts/stamp_provenance.py`). The mtime survives only as the
fallback for a source with no recorded date, and the reply says which of the two
answered so the two claims are not wearing one field name.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from app import data as data_mod

REPO = Path(__file__).resolve().parents[2]
LIVE_PROVENANCE = REPO / "bodye_extracted_data" / "PROVENANCE.json"


from app import data as _bodye_data  # noqa: E402
import pytest
pytestmark = pytest.mark.skipif(
    not _bodye_data.BODYE_LOADER_AVAILABLE,
    reason="needs the BODYE reference loader, which is not part of the public copy",
)

@pytest.fixture
def fake_extracts(tmp_path, monkeypatch):
    """Three extract files touched to NOW — the shape a fresh clone has."""
    sources = {}
    for key in ("components", "buildings", "climates"):
        p = tmp_path / f"{key}.json"
        p.write_text("{}", encoding="utf-8")
        sources[key] = {"path": p, "count": 1}
    monkeypatch.setattr(data_mod, "_FRESHNESS_SOURCES", sources)
    monkeypatch.setattr(data_mod, "_PROVENANCE_PATH", tmp_path / "PROVENANCE.json")
    data_mod._provenance.cache_clear()
    yield tmp_path
    data_mod._provenance.cache_clear()


def _write_provenance(root: Path, when: str) -> None:
    (root / "PROVENANCE.json").write_text(json.dumps({
        "sources": {k: {"extracted_at": when, "basis": "recorded"}
                    for k in ("components", "buildings", "climates")}
    }), encoding="utf-8")
    data_mod._provenance.cache_clear()


def test_a_freshly_checked_out_extract_reports_the_crawl_date(fake_extracts):
    """The files were written a moment ago; the crawl was 400 days ago.

    This is the deployment case exactly: `docker build` gives every file in the
    image the same recent timestamp, and it says nothing whatever about the data.
    """
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=400)).isoformat()
    _write_provenance(fake_extracts, old)

    fresh = data_mod.get_freshness()
    for key in ("components", "buildings", "climates"):
        assert fresh[key]["last_updated"] == old, (
            f"{key} reported {fresh[key]['last_updated']} — that is the file's "
            "mtime, i.e. when this checkout happened, not when the data was gathered")
        assert fresh[key]["basis"] == "recorded"
        assert fresh[key]["stale"] is True, (
            f"{key} is 400 days old and reported fresh; the staleness threshold is "
            f"{data_mod.FRESHNESS_STALE_DAYS} days")


def test_without_a_recorded_date_it_falls_back_and_says_so(fake_extracts):
    """No provenance is a reason to say 'this is only an mtime', not to hide it."""
    fresh = data_mod.get_freshness()
    for key in ("components", "buildings", "climates"):
        assert fresh[key]["basis"] == "file_mtime", (
            "a date that is only a filesystem timestamp must not be reported the "
            "same way as one the crawler recorded")
        assert fresh[key]["stale"] is False   # just written


def test_a_corrupt_provenance_file_does_not_break_the_health_probe(fake_extracts):
    (fake_extracts / "PROVENANCE.json").write_text("{ not json", encoding="utf-8")
    data_mod._provenance.cache_clear()
    fresh = data_mod.get_freshness()
    assert set(fresh) >= {"components", "buildings", "climates", "knowledge_chunks"}
    assert fresh["components"]["basis"] == "file_mtime"


# ── the file that actually ships ──────────────────────────────────────────────

def test_the_repository_records_a_date_for_every_extract_it_ships():
    """A source in `_FRESHNESS_SOURCES` and not in PROVENANCE.json silently
    reverts to the mtime this whole unit exists to stop trusting."""
    doc = json.loads(LIVE_PROVENANCE.read_text(encoding="utf-8"))
    recorded = set(doc.get("sources") or {})
    shipped = set(data_mod._FRESHNESS_SOURCES)
    assert shipped <= recorded, (
        f"no crawl date recorded for {sorted(shipped - recorded)}; add it to "
        "bodye_extracted_data/PROVENANCE.json or the platform will date it by mtime")


def test_every_recorded_date_parses_and_is_not_in_the_future():
    doc = json.loads(LIVE_PROVENANCE.read_text(encoding="utf-8"))
    now = dt.datetime.now(dt.timezone.utc)
    for name, entry in (doc.get("sources") or {}).items():
        when = dt.datetime.fromisoformat(entry["extracted_at"])
        assert when.tzinfo is not None, f"{name}: {entry['extracted_at']} has no timezone"
        assert when <= now, f"{name} claims to have been gathered in the future"
        assert entry.get("basis") in {"recorded", "lower_bound_from_git"}, (
            f"{name} has basis {entry.get('basis')!r}; a date whose origin is not "
            "stated is a date a reader cannot weigh")

"""
In-memory BODYE reference-data services for the MVP backend.

Loads bodye_extracted_data/ once at startup (reusing the validated parsers in
data/load_bodye_extract.py) and serves search / filter / nearest / stats / benchmark.
No database required to run — the extract is small enough to hold in memory. The
Postgres/PostGIS path (data/schema.sql) is the production target.
"""
from __future__ import annotations
import datetime as dt
import json
import math
import os
from pathlib import Path
import sys
from functools import lru_cache
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parents[2]
# Images bundle executable code outside /srv/data: the persistent app_data
# volume can contain an older loader and shadows anything baked at that path.
# Both directories have the same depth, preserving the loader's extract root.
_BODYE_LOADER_DIR = REPO / "runtime_data"
if not (_BODYE_LOADER_DIR / "load_bodye_extract.py").is_file():
    _BODYE_LOADER_DIR = REPO / "data"  # source checkout / offline ingestion
sys.path.insert(0, str(_BODYE_LOADER_DIR))
try:
    from load_bodye_extract import (  # noqa: E402  (validated loader — reused as parser lib)
        parse_buildings, parse_climate, parse_components, parse_manufacturers,
        sanitize_building, BUILDING_FIELD_BOUNDS as FIELD_BOUNDS,
    )
    BODYE_LOADER_AVAILABLE = True
except ImportError:
    # The loader lives in data/ (or runtime_data/) and is not part of the public copy. The
    # service still starts and serves empty reference data; tests that need it are skipped.
    BODYE_LOADER_AVAILABLE = False
    FIELD_BOUNDS: dict = {}

    def parse_manufacturers() -> list:
        return []

    def parse_components() -> list:
        return []

    def parse_climate() -> list:
        return []

    def parse_buildings() -> list:
        return []

    def sanitize_building(building: dict) -> None:
        return None

from . import engine  # noqa: E402
from . import epw as _epw  # noqa: E402
from . import era5 as _era5  # noqa: E402
from . import geocode  # noqa: E402
from .settings import env_int, settings  # noqa: E402

_MONTHS = engine.MONTHS

# EPW directory — configurable via env; defaults to data/epw/ under the repo root
_EPW_DIR: str | None = os.environ.get("PLATFORM_EPW_DIR", None) or None
if _EPW_DIR is None:
    _candidate = Path(__file__).resolve().parents[2] / "data" / "epw"
    if _candidate.is_dir():
        _EPW_DIR = str(_candidate)


class Store:
    """Loaded once; holds the whole extract + indexes."""

    def __init__(self) -> None:
        self.manufacturers = parse_manufacturers()
        self.components = parse_components()
        self.climate = parse_climate()
        self.buildings = parse_buildings()
        for building in self.buildings:
            sanitize_building(building)
        # Geocode buildings using climate station lookups (DEBT-14).
        # Adds _lat, _lon, _country_iso to each building dict in-place.
        self._geocoder = geocode.Geocoder(self.climate)
        _geocoded = 0
        for b in self.buildings:
            b["_country_iso"] = geocode.to_iso(b.get("country", ""))
            coords = self._geocoder.resolve(
                b.get("city", ""), b.get("country", ""), b.get("state", ""),
            )
            if coords:
                b["_lat"] = coords[0]
                b["_lon"] = coords[1]
                _geocoded += 1
        self._geocode_stats = dict(self._geocoder.stats)
        self._geocode_stats["total_buildings"] = len(self.buildings)
        self._geocode_stats["geocoded"] = _geocoded

        self.by_pk = {c["pk"]: c for c in self.components}
        # building id is not guaranteed unique → last-wins index for detail lookups
        self.by_id = {str(b.get("id")): b for b in self.buildings if b.get("id") is not None}
        # climate id is a per-country code (not unique) → key by uid = "country:id"
        self.climate_by_uid = {c["uid"]: c for c in self.climate}
        self._geo = [(c["uid"], c["lat"], c["lon"], "bodye") for c in self.climate
                     if c["lat"] is not None and c["lon"] is not None]
        # EPW fallback: load index for "model anywhere"
        self._epw_index: list[dict] = _epw.build_index(
            _EPW_DIR) if _EPW_DIR else []
        self._epw_by_uid = {e["uid"]: e for e in self._epw_index}
        for e in self._epw_index:
            self._geo.append((e["uid"], e["lat"], e["lon"], "epw"))

        # Embedding-based component search — lazy-loads the same encoder the RAG
        # pipeline uses (`settings.RAG_MODEL`, bge-small-en-v1.5 by default).
        # ~2.2 MB for 1,441 × 384 float32. The previous note here said "multilingual"
        # and "1,441 x 1024", both left over from the e5-large experiment that was
        # measured and rejected; bge-small is English-only and 384-dimensional.
        self._comp_embeddings: list[list[float]] | None = None
        self._comp_embedder: object | None = None

    def _ensure_embeddings(self) -> None:
        """Lazy-load the embedding model and compute component embeddings on first use."""
        if self._comp_embeddings is not None:
            return
        try:
            from fastembed import TextEmbedding
            import numpy as np
            # The prefix belongs to the MODEL, not to this loop — see
            # settings.RAG_DOC_INSTRUCTION. Empty for BGE, "passage: " for E5.
            doc = settings.RAG_DOC_INSTRUCTION
            texts = [f"{doc}{c.get('name','')} {c.get('manufacturer','')} {c.get('type','')}"
                     for c in self.components]
            model = TextEmbedding(settings.RAG_MODEL)
            self._comp_embedder = model
            vecs = list(model.embed(texts, batch_size=256))
            self._comp_embeddings = [v.tolist() for v in vecs]
        except Exception:
            self._comp_embeddings = None  # stay disabled on failure
            self._comp_embedder = None

    # ── components ──────────────────────────────────────────────────────────
    def component_categories(self) -> list[dict]:
        from collections import Counter
        return [{"type": t, "count": n}
                for t, n in Counter(c["type"] for c in self.components).most_common()]

    def search_components(self, ctype=None, q=None, manufacturer=None, limit=50) -> list[dict]:
        ql = (q or "").lower()
        # Embedding-based search when a query is given and the model is available
        # (falls back to exact substring matching on failure — same as before).
        if ql and self._comp_embeddings is None:
            self._ensure_embeddings()
        if ql and self._comp_embeddings is not None:
            try:
                import numpy as np
                model = self._comp_embedder
                # Same rule as rag._points(); empty for the shipped BGE encoder.
                q_vec = next(model.embed([f"{settings.RAG_QUERY_INSTRUCTION}{q}"]))
                q_np = np.array(q_vec)
                norms = np.linalg.norm(self._comp_embeddings, axis=1)
                q_norm = np.linalg.norm(q_np)
                sims = np.dot(self._comp_embeddings, q_np) / (norms * q_norm + 1e-10)
                ranked = np.argsort(-sims)
                out = []
                seen = set()
                for idx in ranked:
                    c = self.components[int(idx)]
                    if ctype and c.get("type") != ctype:
                        continue
                    if manufacturer and (c.get("manuf_slug") != manufacturer
                                         and manufacturer.lower() not in (c.get("manufacturer") or "").lower()):
                        continue
                    pk = c.get("pk")
                    if pk in seen:
                        continue
                    seen.add(pk)
                    out.append(_component_summary(c))
                    if len(out) >= limit:
                        break
                if out:
                    return out
            except Exception:
                pass  # embedding search failed → fall through to substring

        # Substring fallback (exact match on name or manufacturer)
        out = []
        for c in self.components:
            if ctype and c["type"] != ctype:
                continue
            if manufacturer and (c.get("manuf_slug") != manufacturer
                                 and manufacturer.lower() not in (c.get("manufacturer") or "").lower()):
                continue
            if ql and ql not in (c["name"] or "").lower() and ql not in (c.get("manufacturer") or "").lower():
                continue
            out.append(_component_summary(c))
            if len(out) >= limit:
                break
        return out

    def get_component(self, pk: str) -> Optional[dict]:
        return self.by_pk.get(pk)

    # ── climate ─────────────────────────────────────────────────────────────
    def search_climate(self, q=None, country=None, limit=50) -> list[dict]:
        """Filter the climate corpus by free text and/or country.

        ``q`` is matched against the same joined haystack ``search_buildings`` uses —
        station name, country, station id and uid. Matching the name alone made the
        1,009-station corpus unreachable through its own arguments: "DE" and "0003c"
        are how PHPP itself names a station, and neither is a name.
        ``country`` is an ISO 3166-1 alpha-2 code, normalised so a vehicle-registration
        code (D, A, E) resolves to its ISO equivalent instead of matching nothing.
        """
        ql = (q or "").lower()
        iso = geocode.to_iso(country).upper() if country else None
        out = []

        def _hay(rec: dict) -> str:
            return " ".join(str(rec.get(k) or "") for k in
                            ("name", "country", "id", "uid")).lower()

        # BODYE certified datasets first
        for c in self.climate:
            if iso and (c.get("country") or "").upper() != iso:
                continue
            if ql and ql not in _hay(c):
                continue
            out.append(_climate_summary(c))
            if len(out) >= limit:
                break
        # EPW fallback stations
        for e in self._epw_index:
            if iso and (e.get("country") or "").upper() != iso:
                continue
            if ql and ql not in _hay(e):
                continue
            out.append({"uid": e["uid"], "name": e["name"], "country": e.get("country", "--"),
                        "lat": e.get("lat"), "lon": e.get("lon"), "source": "epw"})
            if len(out) >= limit:
                break
        return out[:limit]

    def get_climate(self, uid: str) -> Optional[dict]:
        if uid.startswith("EPW:"):
            entry = self._epw_by_uid.get(uid)
            if entry:
                return _epw.parse_epw(entry["path"])
            return None
        if uid.startswith("ERA5:"):
            # parse "ERA5:lat,lon" and look up the grid
            parts = uid[5:].split(",")
            if len(parts) == 2:
                try:
                    return _era5.lookup(float(parts[0]), float(parts[1]))
                except (ValueError, TypeError):
                    return None
            return None
        return self.climate_by_uid.get(uid)

    def nearest_climate(self, lat: float, lon: float) -> Optional[dict]:
        # Prefer PostGIS ST_Distance when Postgres is available (cluster-safe,
        # index-accelerated, handles any number of stations).  Fall back to the
        # in-memory haversine loop for SQLite / offline mode.
        from . import db as _db  # local import to avoid init-order tangle

        if _db.USE_POSTGRES:
            try:
                import asyncio

                pg_result = asyncio.run(_db.pg_nearest_climate(lat, lon))
                if pg_result:
                    # Check tiers: BODYE <= 50 km, EPW <= 100 km
                    src = pg_result.get("source", "bodye")
                    dist = pg_result.get("distance_km", 999)
                    if (src == "bodye" and dist <= 50.0) or (src == "epw" and dist <= 100.0):
                        return pg_result
                    # Closest PG station is outside tier thresholds → try ERA5
            except Exception:
                pass  # PostGIS query failed → fall through to haversine

        best_bodye: tuple[float, str] | None = None
        best_epw: tuple[float, str] | None = None
        for uid, clat, clon, src in self._geo:
            d = _haversine(lat, lon, clat, clon)
            if src == "bodye":
                if best_bodye is None or d < best_bodye[0]:
                    best_bodye = (d, uid)
            else:
                if best_epw is None or d < best_epw[0]:
                    best_epw = (d, uid)
        # Three-tier fallback: BODYE (certified) → EPW (design-stage) → ERA5 (reanalysis)
        if best_bodye and best_bodye[0] <= 50.0:
            uid, dist = best_bodye[1], best_bodye[0]
            s = _climate_summary(self.climate_by_uid[uid])
        elif best_epw and best_epw[0] <= 100.0:
            uid, dist = best_epw[1], best_epw[0]
            entry = self._epw_by_uid[uid]
            parsed = _epw.parse_epw(entry["path"])
            s = _climate_summary(parsed) if parsed else {"uid": uid, "name": entry.get("name", "?"), "country": entry.get("country", "--"), "lat": entry.get("lat"), "lon": entry.get("lon"), "source": "epw"}
        elif best_bodye:
            uid, dist = best_bodye[1], best_bodye[0]
            s = _climate_summary(self.climate_by_uid[uid])
        elif best_epw:
            uid, dist = best_epw[1], best_epw[0]
            entry = self._epw_by_uid[uid]
            parsed = _epw.parse_epw(entry["path"])
            s = _climate_summary(parsed) if parsed else {"uid": uid, "name": entry.get("name", "?"), "country": entry.get("country", "--"), "lat": entry.get("lat"), "lon": entry.get("lon"), "source": "epw"}
        else:
            # ERA5 fallback — always available globally
            era5_profile = _era5.lookup(lat, lon)
            if era5_profile:
                s = _climate_summary(era5_profile)
                s["distance_km"] = 0.0
                return s
            return None
        s["distance_km"] = round(dist, 1)
        return s


    def resolve_phpp_climate(self, climate_uid: str) -> Optional[dict]:
        """Resolve a PHPP station UID to a climate database entry.

        Parameters
        ----------
        climate_uid : str
            A raw PHPP station UID string, e.g. "NL0003c-De Bilt",
            "DE-001a-Berlin", "DE001a", or already in canonical
            "COUNTRY:ID" format like "NL:0003c".

        Returns
        -------
        dict or None
            The full climate record if found, or None if unresolvable.
        """
        import re as _re
        raw = climate_uid.strip()

        # Already canonical format: "COUNTRY:ID"
        if ":" in raw:
            entry = self.climate_by_uid.get(raw)
            if entry:
                return entry
            m = _re.match(r"^([A-Z]{2}):(\d+)([a-z]?)$", raw)
            if m:
                country = m.group(1)
                base_id = m.group(2)
                for s in ("a", "b", "c", "d", "e", "f"):
                    try_uid = f"{country}:{base_id}{s}"
                    entry = self.climate_by_uid.get(try_uid)
                    if entry:
                        return entry

        # Parse from PHPP format
        country = None
        station_id = None
        name = None

        # Pattern 1: "NL0003c-De Bilt"
        m = _re.match(r"^([A-Z]{2})[-\s]?(\d+[a-z]?)(?:[-\s]+(.+))?$", raw)
        if m:
            country = m.group(1)
            station_id = m.group(2)
            name = m.group(3) if m.group(3) else None

        # Pattern 2: "DE-001a-Berlin"
        if country is None:
            m = _re.match(r"^([A-Z]{2})[-\s](\d+[a-z]?)[-\s]+(.+)$", raw)
            if m:
                country = m.group(1)
                station_id = m.group(2)
                name = m.group(3)

        # Pattern 3: "DE_Berlin" (no station ID)
        if country is None:
            m = _re.match(r"^([A-Z]{2})[_\s-]+(.+)$", raw)
            if m:
                country = m.group(1)
                name = m.group(2)
                id_m = _re.match(r"(\d+[a-z]?)", m.group(2))
                if id_m:
                    station_id = id_m.group(1)

        # Exact UID lookup
        if country and station_id:
            canonical = f"{country}:{station_id}"
            entry = self.climate_by_uid.get(canonical)
            if entry:
                return entry
            m = _re.match(r"(\d+)([a-z]?)", station_id)
            if m:
                base_id = m.group(1)
                for s in ("a", "b", "c", "d", "e", "f"):
                    if f"{base_id}{s}" == station_id:
                        continue
                    try_uid = f"{country}:{base_id}{s}"
                    entry = self.climate_by_uid.get(try_uid)
                    if entry:
                        return entry

        # Search by name
        if name:
            name_lower = name.lower()
            best = None
            for entry in self.climate:
                entry_name = (entry.get("name") or "").lower()
                if not entry_name:
                    continue
                if country and (entry.get("country") or "").upper() != country:
                    continue
                if name_lower in entry_name:
                    return entry
                if entry_name in name_lower:
                    best = entry
            if best:
                return best

        if name and country is None:
            name_lower = name.lower()
            for entry in self.climate:
                entry_name = (entry.get("name") or "").lower()
                if name_lower in entry_name:
                    return entry

        return None

    # ── buildings (benchmark corpus) ─────────────────────────────────────────

    # ── buildings (benchmark corpus) ─────────────────────────────────────────
    def _country_match(self, b: dict, country: str) -> bool:
        """True if *b* is in *country*, handling ISO/vehicle dual-coding."""
        filter_iso = geocode.to_iso(country).upper()
        b_iso = (b.get("_country_iso") or "").upper()
        b_orig = (b.get("country") or "").upper()
        return b_iso == filter_iso or b_orig == filter_iso or b_orig == country.upper()

    def building_stats(self, country=None, build_type=None) -> dict:
        rows = [b for b in self.buildings
                if (not country or self._country_match(b, country))
                and (not build_type or b.get("build_type") == build_type)]
        return {
            "n": len(rows),
            "heating_demand_kwh_m2a": _dist(_clean(rows, "heating_demand_kwh_m2a")),
            "primary_energy_kwh_m2a": _dist(_clean(rows, "primary_energy_kwh_m2a")),
            "n50_ach": _dist(_clean(rows, "n50_ach")),
        }

    def search_buildings(self, q=None, country=None, construction_type=None,
                         sort=None, order="asc", limit=60, offset=0) -> dict:
        """Filter/sort/paginate the certified-building corpus -> compact summaries."""
        ql = (q or "").lower()
        rows = []
        for b in self.buildings:
            if country and not self._country_match(b, country):
                continue
            if construction_type and (b.get("construction_type") or "") != construction_type:
                continue
            if ql:
                hay = " ".join(str(b.get(k) or "") for k in
                               ("city", "country", "object_type", "construction_type", "id")).lower()
                if ql not in hay:
                    continue
            rows.append(b)
        total = len(rows)
        if sort:
            bounds = FIELD_BOUNDS.get(sort)

            def _key(b):
                v = b.get(sort)
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    return (1, 0.0)
                if not math.isfinite(v) or bounds and not (bounds[0] <= v <= bounds[1]):
                    return (1, 0.0)
                return (0, -v if order == "desc" else v)
            rows.sort(key=_key)  # missing stays last in BOTH directions
        page = rows[offset:offset + max(1, limit)]
        return {"total": total, "count": len(page), "buildings": [_building_summary(b) for b in page]}

    def search_buildings_by_proximity(self, lat: float, lon: float, radius_km: float = 200.0,
                                      construction_type=None, sort=None, order="asc",
                                      limit=60, offset=0) -> dict:
        """Search buildings within *radius_km* of (*lat*, *lon*) by haversine distance.

        Only buildings with geocoded coordinates are considered.  Returns the same
        shape as ``search_buildings()``.  Callers should fall back to
        ``search_buildings(country=...)`` when this returns zero results.
        """
        rows: list[tuple[float, dict]] = []
        for b in self.buildings:
            blat = b.get("_lat")
            blon = b.get("_lon")
            if blat is None or blon is None:
                continue
            if construction_type and (b.get("construction_type") or "") != construction_type:
                continue
            d = _haversine(lat, lon, blat, blon)
            if d <= radius_km:
                rows.append((d, b))
        total = len(rows)
        rows.sort(key=lambda x: x[0])  # sort by distance ascending
        if sort and sort != "_distance":
            bounds = FIELD_BOUNDS.get(sort)

            def _key(item):
                v = item[1].get(sort)
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    return (1, 0.0)
                if not math.isfinite(v) or bounds and not (bounds[0] <= v <= bounds[1]):
                    return (1, 0.0)
                return (0, -v if order == "desc" else v)
            rows.sort(key=_key)
        page = rows[offset:offset + max(1, limit)]
        summaries = []
        for _, b in page:
            s = _building_summary(b)
            # Include the computed distance when geo-proximity was used
            d = _haversine(lat, lon, b.get("_lat", 0), b.get("_lon", 0))
            s["_distance_km"] = round(d, 1)
            summaries.append(s)
        return {"total": total, "count": len(summaries), "buildings": summaries,
                "radius_km": radius_km, "method": "haversine"}

    def get_building(self, bid: str) -> Optional[dict]:
        return self.by_id.get(str(bid))

    def climate_points(self) -> list[dict]:
        """All climate stations with coordinates — for the world map. Includes EPW fallback
        stations with a source badge."""
        pts = [{"uid": c["uid"], "name": c.get("name"), "country": c.get("country"),
                "lat": c["lat"], "lon": c["lon"], "source": "bodye"}
               for c in self.climate if c["lat"] is not None and c["lon"] is not None]
        for e in self._epw_index:
            pts.append({"uid": e["uid"], "name": e.get("name"), "country": e.get("country", "--"),
                        "lat": e.get("lat"), "lon": e.get("lon"), "source": "epw"})
        return pts

    def buildings_by_country(self) -> list[dict]:
        """Certified-building count + median heating/PE per country (desc by count).

        Uses canonical ISO country codes so vehicle-registration codes (D, A, F, …)
        are unified with their ISO equivalents (DE, AT, FR, …).
        """
        from collections import defaultdict
        acc: dict[str, dict] = defaultdict(lambda: {"heat": [], "pe": []})
        for b in self.buildings:
            c = (b.get("_country_iso") or b.get("country") or "??").upper()
            if b.get("heating_demand_kwh_m2a") is not None:
                acc[c]["heat"].append(b["heating_demand_kwh_m2a"])
            if b.get("primary_energy_kwh_m2a") is not None:
                acc[c]["pe"].append(b["primary_energy_kwh_m2a"])
        lo, hi = FIELD_BOUNDS["heating_demand_kwh_m2a"]
        out = []
        for c, v in acc.items():
            n = sum(1 for b in self.buildings
                    if ((b.get("_country_iso") or b.get("country") or "??").upper()) == c)
            heat = sorted(x for x in v["heat"] if lo <= x <= hi)
            out.append({"country": c, "count": n,
                        "median_heating": round(heat[len(heat) // 2], 1) if heat else None})
        return sorted(out, key=lambda x: -x["count"])

    def histogram(self, field: str = "heating_demand_kwh_m2a", bins: int = 24,
                  lo: float = 0.0, hi: float = 60.0, country=None) -> dict:
        """Binned distribution, optionally filtered to a country cohort."""
        fb_lo, fb_hi = FIELD_BOUNDS.get(field, (float("-inf"), float("inf")))
        vals = [b.get(field) for b in self.buildings
                if (not country or self._country_match(b, country))]
        vals = [v for v in vals
                if isinstance(v, (int, float)) and lo <= v <= hi and fb_lo <= v <= fb_hi]
        width = (hi - lo) / bins
        counts = [0] * bins
        for v in vals:
            idx = min(int((v - lo) / width), bins - 1)
            counts[idx] += 1
        return {"field": field, "lo": lo, "hi": hi, "bins": bins, "n": len(vals),
                "counts": counts,
                "edges": [round(lo + i * width, 1) for i in range(bins + 1)]}

    def benchmark(self, heating: Optional[float] = None,
                  country: Optional[str] = None,
                  construction_type: Optional[str] = None) -> dict:
        """Percentile rank of a design's heating demand vs certified buildings
        (lower is better → we report the fraction of buildings that do worse).
        Optionally restricted to a peer cohort (country and/or construction type)."""
        lo, hi = FIELD_BOUNDS["heating_demand_kwh_m2a"]
        vals = [b["heating_demand_kwh_m2a"] for b in self.buildings
                if b["heating_demand_kwh_m2a"] is not None
                and (not country or self._country_match(b, country))
                and (not construction_type
                     or (b.get("construction_type") or "").lower() == construction_type.lower())
                and lo <= b["heating_demand_kwh_m2a"] <= hi]
        vals.sort()
        result = {"n": len(vals), "reference": _dist(vals),
                  "cohort": {"country": country, "construction_type": construction_type}}
        if heating is not None and vals:
            better_than = sum(1 for v in vals if v > heating)
            result["your_heating_demand"] = heating
            result["percentile"] = round(100.0 * better_than / len(vals), 1)  # % you beat
            result["meets_ph_classic"] = heating <= engine.HEATING_DEMAND_MAX
        return result

    def buildings_by_construction(self) -> list[dict]:
        """Certified-building count + median heating by construction type (peer-cohort insight)."""
        from collections import defaultdict
        acc: dict[str, list] = defaultdict(list)
        lo, hi = FIELD_BOUNDS["heating_demand_kwh_m2a"]
        for b in self.buildings:
            ct = (b.get("construction_type") or "Unknown").strip() or "Unknown"
            v = b.get("heating_demand_kwh_m2a")
            acc[ct].append(v if isinstance(v, (int, float)) and lo <= v <= hi else None)
        out = []
        for ct, vs in acc.items():
            heat = sorted(x for x in vs if x is not None)
            out.append({"construction_type": ct, "count": len(vs),
                        "median_heating": round(heat[len(heat) // 2], 1) if heat else None})
        return sorted(out, key=lambda x: -x["count"])


def _clean(rows: list[dict], field: str) -> list[float]:
    """Extract a field across rows, dropping None and out-of-bounds outliers."""
    lo, hi = FIELD_BOUNDS.get(field, (float("-inf"), float("inf")))
    out = []
    for b in rows:
        v = b.get(field)
        if isinstance(v, (int, float)) and lo <= v <= hi:
            out.append(float(v))
    return out


def _component_summary(c: dict) -> dict:
    return {
        "pk": c["pk"], "cert_id": c["cert_id"], "type": c["type"], "name": c["name"],
        "manufacturer": c.get("manufacturer"), "climate_zone": c.get("climate_zone"),
        "certified_since": c.get("certified_since"), "specs": c.get("specs", {}),
        "detail_url": c.get("detail_url"),
    }


def _climate_summary(c: dict) -> dict:
    s = {"uid": c["uid"], "name": c.get("name"), "country": c.get("country"),
         "lat": c["lat"], "lon": c["lon"]}
    if c.get("source"):
        s["source"] = c["source"]
    if c.get("source_note"):
        s["source_note"] = c["source_note"]
    if "id" in c:
        s["id"] = c["id"]
    if "altitude_m" in c:
        s["altitude_m"] = c["altitude_m"]
    return s


def _building_summary(b: dict) -> dict:
    s = {
        "id": str(b.get("id")), "city": b.get("city"), "country": b.get("country"),
        "object_type": b.get("object_type"), "construction_type": b.get("construction_type"),
        "build_type": b.get("build_type"), "area_m2": b.get("area_m2"),
        "heating_demand_kwh_m2a": b.get("heating_demand_kwh_m2a"),
        "cooling_demand_kwh_m2a": b.get("cooling_demand_kwh_m2a"),
        "primary_energy_kwh_m2a": b.get("primary_energy_kwh_m2a"),
        "n50_ach": b.get("n50_ach"), "year_built": b.get("year_built"), "certified": b.get("certified"),
    }
    if b.get("data_quality"):
        s["data_quality"] = b["data_quality"]
    if b.get("_lat") is not None and b.get("_lon") is not None:
        s["lat"] = b["_lat"]
        s["lon"] = b["_lon"]
    return s


def _dist(values) -> dict:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return {"n": 0}
    n = len(vals)
    return {
        "n": n,
        "min": round(vals[0], 1),
        "p25": round(vals[n // 4], 1),
        "median": round(vals[n // 2], 1),
        "p75": round(vals[3 * n // 4], 1),
        "max": round(vals[-1], 1),
        "mean": round(sum(vals) / n, 1),
    }


def _haversine(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def climate_to_engine(rec: dict) -> engine.Climate:
    """Build an engine.Climate from a parsed climate record (monthly JSONB block)."""
    m = rec["monthly"]

    def block(prefix):
        return [float(m[f"{prefix}_{mn}"]) for mn in _MONTHS]

    # PWE-T5: Extract country-specific PER factors from the climate record.
    # The per_factors dict has keys per_factor_1..per_factor_5 corresponding to
    # the BODYE energy-carrier groups (electricity, displacement, fossil, biomass,
    # district heating).  When absent (EPW/ERA5 records), None is passed through.
    per_factors = rec.get("per_factors")

    return engine.Climate(
        id=rec.get("id") or rec.get("uid", "?"),
        name=rec.get("name"), country=rec.get("country"),
        ext_temp=block("Text"),
        rad_north=block("radN"), rad_east=block("radE"), rad_south=block("radS"),
        rad_west=block("radW"), rad_horizontal=block("radHoriz"),
        heating_design_temp=min(block("Text")),
        lat=float(rec.get("lat", 50.0)),
        lon=float(rec.get("lon", 0.0)),
        sky_temp=block("skytemp") if f"skytemp_{_MONTHS[0]}" in m else None,
        epw_file_path=rec.get("epw_file_path"),
        per_factors=per_factors,
    )


# ── Freshness tracking ────────────────────────────────────────────────────────
# `env_int` and not `int(os.environ.get(...))`: blank is `int("")`, which raises
# at import, and `app.main` imports this module at module scope. See settings.py.
FRESHNESS_STALE_DAYS: int = env_int("PLATFORM_DATA_STALE_DAYS", 90)

# Paths to source data files used as the authoritative freshness signal.
# File modification time is the primary signal; manifest.json provides the knowledge
# index timestamp.  Falls back to "unknown" if the file is absent.
_REPO = Path(__file__).resolve().parents[2]
_EXTRACT_ROOT = _REPO / "bodye_extracted_data"
_KNOWLEDGE_ROOT = _REPO / "data" / "knowledge"

_FRESHNESS_SOURCES: dict[str, dict] = {
    "components": {
        "path": _EXTRACT_ROOT / "components" / "master_components.json",
        "count": 1441,
    },
    "buildings": {
        "path": _EXTRACT_ROOT / "buildings" / "buildings.csv",
        "count": 6388,
    },
    "climates": {
        "path": _EXTRACT_ROOT / "climate" / "climate_datasets.json",
        "count": 1009,
    },
}


def _file_mtime_iso(path: Path) -> str | None:
    """Return the modification time of *path* as an ISO-8601 string, or None."""
    try:
        ts = path.stat().st_mtime
        return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat()
    except (FileNotFoundError, OSError):
        return None


def _is_stale(last_updated: str | None, threshold_days: int = FRESHNESS_STALE_DAYS) -> bool:
    """Return True if *last_updated* is older than *threshold_days*."""
    if not last_updated:
        return True  # no data → treat as stale
    try:
        ts = dt.datetime.fromisoformat(last_updated)
        age = (dt.datetime.now(dt.timezone.utc) - ts).days
        return age > threshold_days
    except (ValueError, TypeError):
        return True


#: When each BODYE extract was gathered, as recorded by whatever gathered it.
_PROVENANCE_PATH = _EXTRACT_ROOT / "PROVENANCE.json"


@lru_cache(maxsize=1)
def _provenance() -> dict:
    """``bodye_extracted_data/PROVENANCE.json``'s ``sources`` map, or ``{}``.

    Cached: this is read on every ``/health`` probe, and the container probes every
    30 s. Cleared by ``_provenance.cache_clear()`` in the tests that write one.
    """
    try:
        with open(_PROVENANCE_PATH, encoding="utf-8") as fh:
            return dict(json.load(fh).get("sources") or {})
    except (FileNotFoundError, json.JSONDecodeError, ValueError, TypeError):
        return {}


def get_freshness() -> dict:
    """Return per-source data freshness: count, last_updated, basis, and stale flag.

    Sources: components, buildings, climates (the crawl date each records in
    ``PROVENANCE.json``, falling back to the extract file's mtime) and
    knowledge_chunks (manifest.json ``updated`` field). Stale means the last update
    was more than ``FRESHNESS_STALE_DAYS`` ago (default 90).

    WHY THE PROVENANCE FILE AND NOT THE MTIME. An mtime answers "when did these
    bytes land on this disk". In a fresh clone that is the checkout; in the deployed
    container it is the image build. So production dated a July crawl to whenever it
    was last deployed and reported it fresh — and would have gone on doing so
    indefinitely, because every deploy reset the clock. A staleness check that
    cannot fire is not a check.

    ``basis`` says which of the two answered, so a reader can tell a recorded crawl
    date from a filesystem timestamp standing in for one. It is part of the reply
    rather than a log line because ``last_updated`` is otherwise two different
    claims wearing the same field name.
    """
    result: dict[str, dict] = {}
    prov = _provenance()
    for key, src in _FRESHNESS_SOURCES.items():
        recorded = (prov.get(key) or {}).get("extracted_at")
        when = recorded or _file_mtime_iso(src["path"])
        result[key] = {
            "count": src["count"],
            "last_updated": when or "unknown",
            "basis": ((prov.get(key) or {}).get("basis") or "recorded") if recorded
                     else ("file_mtime" if when else "unknown"),
            "stale": _is_stale(when),
        }

    # Knowledge corpus — read the manifest timestamp
    manifest_path = _KNOWLEDGE_ROOT / "manifest.json"
    knowledge: dict = {"count": 0, "index_built_at": "unknown", "stale": True}
    try:
        with open(manifest_path) as fh:
            manifest = json.load(fh)
        knowledge["count"] = int(manifest.get("chunks_total", 0))
        knowledge["index_built_at"] = manifest.get("updated", "unknown")
        knowledge["stale"] = _is_stale(manifest.get("updated"))
    except (FileNotFoundError, json.JSONDecodeError, ValueError):
        pass
    result["knowledge_chunks"] = knowledge

    return result


@lru_cache(maxsize=1)
def get_store() -> Store:
    return Store()

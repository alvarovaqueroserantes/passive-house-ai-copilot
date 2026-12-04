"""
Geocoding for the BODYE certified-building corpus.

Resolves building city + country -> approximate (lat, lon) by matching against
BODYE climate station names and coordinates.  Used by the Store to enrich building
records so that comparable-building queries can filter by true geographic
proximity (haversine <= 200 km) instead of a coarse country proxy.

When a city cannot be matched to any station, the building gets no coordinates
and will be excluded from proximity searches (but still reachable via country
proxy when the proximity search comes up empty).
"""

from __future__ import annotations

import re
from typing import Optional


# -- Country-code mapping -------------------------------------------------------
# Building data uses (mostly) European vehicle-registration codes; climate data
# uses ISO-3166-1 alpha-2.  Countries that already match are passed through.
# Bi-directional: VEHICLE_TO_ISO for geocoding, ISO_TO_VEHICLE for country-proxy
# fallback in search_buildings().

VEHICLE_TO_ISO: dict[str, str] = {
    "A": "AT",     # Austria
    "D": "DE",     # Germany
    "E": "ES",     # Spain
    "F": "FR",     # France
    "I": "IT",     # Italy
    "N": "NO",     # Norway
    "S": "SE",     # Sweden
    "L": "LU",     # Luxembourg
    "UK": "GB",    # United Kingdom
    "KA": "GE",    # Georgia (Sakartvelo) -- vehicle code KA
    "ZY": "XK",    # Kosovo -- vehicle code ZY (disputed)
}

ISO_TO_VEHICLE: dict[str, str] = {v: k for k, v in VEHICLE_TO_ISO.items()}


def to_iso(building_country: str) -> str:
    """Convert a building-record country code to ISO 3166-1 alpha-2."""
    return VEHICLE_TO_ISO.get(building_country, building_country)


def to_vehicle(iso_country: str) -> str:
    """Convert an ISO 3166-1 alpha-2 code to the vehicle-registration code."""
    return ISO_TO_VEHICLE.get(iso_country, iso_country)


def _normalise(s: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace for fuzzy matching."""
    s = s.lower().strip()
    s = re.sub(r"[^a-z0-9]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


class Geocoder:
    """Resolves city + country -> (lat, lon) using climate station lookups.

    Multi-tier strategy:
      1. Exact normalised match between city and station name
      2. Contains match (city contains station name or vice versa)
      3. First-token match (handles compound names like "Nuernberg/ Neunhof")
      4. Country centroid fallback (average of all stations in that country)
      5. None -- caller falls back to country-proxy matching
    """

    def __init__(self, climate_records: list[dict]) -> None:
        # country_iso -> [(norm_name, lat, lon)]
        stations_by_country: dict[str, list[tuple[str, float, float]]] = {}
        for c in climate_records:
            iso = c.get("country", "")
            name = c.get("name", "")
            lat = c.get("lat")
            lon = c.get("lon")
            if not iso or not name or lat is None or lon is None:
                continue
            stations_by_country.setdefault(iso, []).append(
                (_normalise(name), float(lat), float(lon))
            )
        self._stations = stations_by_country

        # Country centroids (average of all station coords in each country)
        self._centroids: dict[str, tuple[float, float]] = {}
        for iso, stns in stations_by_country.items():
            lats = [s[1] for s in stns]
            lons = [s[2] for s in stns]
            self._centroids[iso] = (
                sum(lats) / len(lats),
                sum(lons) / len(lons),
            )

        # Track match stats for observability
        self.stats: dict[str, int] = {"exact": 0, "contains": 0, "first_token": 0,
                                       "centroid": 0, "miss": 0}

    def resolve(self, city: str, country: str, state: str = "") -> Optional[tuple[float, float]]:
        """Return (lat, lon) for a building city+country, or None.

        *state* is ignored for now (future: state-level centroid refinement).
        """
        if not city or not country:
            self.stats["miss"] += 1
            return None

        iso = to_iso(country.strip())
        stations = self._stations.get(iso)
        if not stations:
            self.stats["miss"] += 1
            return None

        c_norm = _normalise(city)
        if not c_norm or len(c_norm) < 2:
            self.stats["miss"] += 1
            return None

        # Tier 1 -- exact normalised match
        for norm_name, lat, lon in stations:
            if norm_name == c_norm:
                self.stats["exact"] += 1
                return (lat, lon)

        # Tier 2 -- contains match (min 3 chars to avoid false positives)
        for norm_name, lat, lon in stations:
            if len(norm_name) >= 3 and (norm_name in c_norm or c_norm in norm_name):
                self.stats["contains"] += 1
                return (lat, lon)

        # Tier 3 -- first-token match ("Nuernberg/ Neunhof" -> "Nuernberg")
        city_tokens = c_norm.split()
        if city_tokens and len(city_tokens[0]) >= 3:
            first_token = city_tokens[0]
            for norm_name, lat, lon in stations:
                stn_tokens = norm_name.split()
                if stn_tokens and stn_tokens[0] == first_token:
                    self.stats["first_token"] += 1
                    return (lat, lon)

        # Tier 4 -- country centroid
        centroid = self._centroids.get(iso)
        if centroid:
            self.stats["centroid"] += 1
            return centroid

        self.stats["miss"] += 1
        return None

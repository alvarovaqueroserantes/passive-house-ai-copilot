"""
Module-junction thermal bridge library (ψ linear bridges + χ point bridges).

This catalog provides a structured, searchable mapping of junction thermal bridges
— the #1 correctness gap for modular construction.  It supplements the engine's
existing Σ ψ·L (linear) term with Σ χ·n (point) entries for discrete connectors,
lifting lugs, anchors, and service penetrations.

Seeded from:
- BODYE Certified Component database (83 connector records across facadeanchor,
  balconyconnection, wallcolumnconnection, roofparapet categories).
- Conservative engineering defaults where product-specific ψ/χ values are not
  available from the public certification listing.

Every entry carries a `source` tag indicating provenance:
    "Certified Passive House component — ..."  → product from BODYE cert DB
    "conservative engineering default — indicative, verify with FEM" → placeholder

Catalog data: `data/junction_catalog.json` (28 entries, 6 parametric junction types).

Usage:
    from app.junction_catalog import load_catalog, filter_by_type, filter_by_construction
    catalog = load_catalog()
    verticals = filter_by_type(catalog, "vertical")
    timber_entries = filter_by_construction(catalog, "timber_frame")
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import List, Optional

from .settings import REPO_DIR

# ── data model ──────────────────────────────────────────────────────────────────

JUNCTION_TYPES = ("vertical", "floor_ceiling", "base", "parapet", "corner", "lifting_lug")
CONSTRUCTION_TYPES = ("timber_frame", "light_steel", "steel_frame", "concrete")


@dataclass
class JunctionEntry:
    """One entry in the module-junction thermal bridge catalog.

    Each entry represents either a linear ψ bridge (psi, W/(m·K)) or a point χ
    bridge (chi, W/K) — mutually exclusive: exactly one of psi/chi is set.

    Typical use: the DFMA detailing agent or the copilot suggests junction entries
    based on construction type; the physics engine then consumes them as
    ThermalBridge (ψ·L) or PointThermalBridge (χ·n) instances.
    """
    junction_id: str                          # unique key, e.g. "module_vertical_timber"
    type: str                                 # vertical|floor_ceiling|base|parapet|corner|lifting_lug
    chi: Optional[float]                      # W/K, point thermal transmittance (None if linear)
    psi: Optional[float]                      # W/(m·K), linear thermal transmittance (None if point)
    description: str                          # human-readable description
    certified_product_ref: List[str] = field(default_factory=list)
    source: str = ""                          # provenance: cert DB, FEM model, or conservative default
    applies_to_construction: List[str] = field(default_factory=list)
    length_per_joint_m: Optional[float] = None  # typical length per joint instance (linear only)
    notes: str = ""

    def is_linear(self) -> bool:
        """True if this is a linear ψ bridge (has psi, not chi)."""
        return self.psi is not None

    def is_point(self) -> bool:
        """True if this is a point χ bridge (has chi, not psi)."""
        return self.chi is not None

    def is_certified(self) -> bool:
        """True if the entry is backed by a BODYE-certified product."""
        return "Certified Passive House component" in self.source

    def is_indicative(self) -> bool:
        """True if the value is a conservative default requiring FEM verification."""
        return "indicative" in self.source.lower()


# ── catalog loading ────────────────────────────────────────────────────────────

def _catalog_path() -> str:
    """Resolve the catalog JSON path using the repo-root constant from settings."""
    return str(REPO_DIR / "data" / "junction_catalog.json")


def load_catalog(path: Optional[str] = None) -> List[JunctionEntry]:
    """Load the full junction catalog from JSON.

    Args:
        path: Override path to catalog JSON (default: data/junction_catalog.json).

    Returns:
        List of JunctionEntry objects, one per catalog entry.
    """
    if path is None:
        path = _catalog_path()

    with open(path, "r") as f:
        raw = json.load(f)

    entries = []
    for item in raw.get("entries", []):
        entries.append(JunctionEntry(
            junction_id=item["junction_id"],
            type=item["type"],
            chi=item.get("chi"),
            psi=item.get("psi"),
            description=item.get("description", ""),
            certified_product_ref=item.get("certified_product_ref", []),
            source=item.get("source", ""),
            applies_to_construction=item.get("applies_to_construction", []),
            length_per_joint_m=item.get("length_per_joint_m"),
            notes=item.get("notes", ""),
        ))
    return entries


# ── query helpers ──────────────────────────────────────────────────────────────

def filter_by_type(catalog: List[JunctionEntry], junction_type: str) -> List[JunctionEntry]:
    """Return entries matching a given junction type (vertical, base, lifting_lug, etc.)."""
    return [e for e in catalog if e.type == junction_type]


def filter_by_construction(catalog: List[JunctionEntry], construction: str) -> List[JunctionEntry]:
    """Return entries applicable to a given construction type (timber_frame, steel_frame, etc.)."""
    return [e for e in catalog if construction in e.applies_to_construction]


def filter_certified(catalog: List[JunctionEntry]) -> List[JunctionEntry]:
    """Return entries backed by BODYE-certified products (not indicative defaults)."""
    return [e for e in catalog if e.is_certified()]


def get_all_types(catalog: List[JunctionEntry]) -> List[str]:
    """Return sorted list of unique junction types present in the catalog."""
    return sorted({e.type for e in catalog})


def catalog_summary(catalog: List[JunctionEntry]) -> dict:
    """Summary statistics for the catalog."""
    return {
        "total": len(catalog),
        "linear_psi": sum(1 for e in catalog if e.is_linear()),
        "point_chi": sum(1 for e in catalog if e.is_point()),
        "certified": sum(1 for e in catalog if e.is_certified()),
        "indicative": sum(1 for e in catalog if e.is_indicative()),
        "types": {t: sum(1 for e in catalog if e.type == t) for t in JUNCTION_TYPES},
    }

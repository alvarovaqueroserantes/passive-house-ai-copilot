"""Pydantic data models — the interface contracts shared across every layer.

These models define the exact shapes used by the physics engine, optimizer,
orchestrator, and the REST / WebSocket API. Keeping them here (rather than
ad-hoc dicts) is what enforces the docs' "contract-first" doctrine.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Design inputs (what a user/agent supplies)
# ---------------------------------------------------------------------------
class Envelope(BaseModel):
    """Opaque envelope component areas and U-values."""

    wall_area_m2: float = Field(..., gt=0, description="Exterior wall area (m2)")
    wall_u: float = Field(..., gt=0, description="Wall U-value (W/m2K)")
    roof_area_m2: float = Field(..., gt=0, description="Roof area (m2)")
    roof_u: float = Field(..., gt=0, description="Roof U-value (W/m2K)")
    floor_area_m2: float = Field(..., gt=0, description="Floor slab area (m2)")
    floor_u: float = Field(..., gt=0, description="Floor U-value (W/m2K)")
    thermal_bridge_coef: float = Field(
        0.0, ge=0, description="Sum of linear thermal bridges (W/K)"
    )


class WindowSpec(BaseModel):
    """A single fenestration group (aggregated by orientation)."""

    orientation: str = Field(..., description="N | S | E | W")
    area_m2: float = Field(..., gt=0, description="Total window area (m2)")
    uw: float = Field(..., gt=0, description="Composite U_w (W/m2K)")
    g_value: float = Field(..., gt=0, le=1, description="Solar g-value")
    overhang_depth_m: float = Field(
        0.0, ge=0, description="Horizontal overhang projection (m)"
    )
    shading_factor: float = Field(
        1.0, gt=0, le=1, description="Composite shading reduction factor F_s"
    )


class Ventilation(BaseModel):
    """Mechanical ventilation and airtightness parameters."""

    n50: float = Field(..., gt=0, description="Pressurization airtightness (1/h)")
    hr_efficiency: float = Field(
        ..., gt=0, le=1, description="Effective heat recovery efficiency"
    )
    design_air_change_rate: float = Field(
        0.4, gt=0, description="Mechanical design air change rate (1/h)"
    )
    wind_protection_e: float = Field(0.07, description="Wind protection coefficient")
    wind_protection_f: float = Field(15.0, description="Shielding coefficient f")


class Climate(BaseModel):
    """Monthly climate profile for the building site."""

    name: str = "Cool-temperate (reference)"
    monthly_temp_c: list[float] = Field(
        ..., description="12 mean outdoor temperatures (degC)"
    )
    monthly_solar_south_kwh_m2: list[float] = Field(
        ..., description="12 monthly global solar on south facade (kWh/m2)"
    )


class DesignInputs(BaseModel):
    """Complete set of leaf inputs for a building design."""

    treated_floor_area_m2: float = Field(..., gt=0, description="A_TFA (m2)")
    clear_height_m: float = Field(2.5, gt=0, description="Clear room height (m)")
    occupants: float = Field(..., gt=0, description="Number of occupants")
    internal_gains_w_m2: float = Field(
        2.1, description="Internal heat gains (W/m2) average"
    )
    envelope: Envelope
    windows: list[WindowSpec] = Field(default_factory=list)
    ventilation: Ventilation
    climate: Climate


# ---------------------------------------------------------------------------
# KPI / compliance results
# ---------------------------------------------------------------------------
class KpiResult(BaseModel):
    key: str
    label: str
    value: Optional[float]
    unit: str
    limit: Optional[float]
    compare: str = "<="
    status: Literal["COMPLIANT", "NON_COMPLIANT", "INFO"] = "INFO"


class ComplianceReport(BaseModel):
    overall_status: Literal["PASS", "FAIL"] = "FAIL"
    kpis: list[KpiResult] = Field(default_factory=list)
    non_compliant: list[dict[str, Any]] = Field(default_factory=list)
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Graph / schema layer
# ---------------------------------------------------------------------------
class CellNode(BaseModel):
    coordinate: str  # e.g. 'Verification!I36'
    sheet: str
    cell: str  # e.g. 'I36'
    value: Any = None
    formula: Optional[str] = None
    taxonomy: str = "LEAF_INPUT"  # LEAF_INPUT | INTERMEDIATE | TARGET_KPI
    category: str = "CATEGORY_A"  # CATEGORY_A | CATEGORY_B | CATEGORY_C
    in_degree: int = 0
    out_degree: int = 0
    named_range: Optional[str] = None


class SheetSchema(BaseModel):
    sheet_name: str
    total_nodes: int = 0
    leaf_inputs_count: int = 0
    formula_cells_count: int = 0
    target_kpi_count: int = 0
    fields: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Optimization
# ---------------------------------------------------------------------------
class Mutation(BaseModel):
    coordinate: str
    field_id: str
    previous_value: float
    updated_value: float
    agent_source: str = "Orchestrator"


class OptimizationStep(BaseModel):
    iteration: int
    mutations: list[Mutation] = Field(default_factory=list)
    kpis: dict[str, float] = Field(default_factory=dict)
    status: str = "OPTIMIZING"


class OptimizationResult(BaseModel):
    converged: bool
    iterations: int
    steps: list[OptimizationStep] = Field(default_factory=list)
    initial_kpis: dict[str, float] = Field(default_factory=dict)
    final_kpis: dict[str, float] = Field(default_factory=dict)
    compliance: Optional[ComplianceReport] = None

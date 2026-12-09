from __future__ import annotations

from datetime import date
from pydantic import BaseModel, ConfigDict, Field


class DemandSurge(BaseModel):
    medicine_id: str
    percentage: float = Field(gt=0, le=500)


class SupplierDelay(BaseModel):
    purchase_order_id: str
    delay_days: int = Field(gt=0, le=365)


class RouteOutage(BaseModel):
    route_id: str


class FacilityOutage(BaseModel):
    facility_id: str


class BatchExpiry(BaseModel):
    batch_id: str


class CrisisLabRunRequest(BaseModel):
    dataset_id: str | None = None
    demand_surges: list[DemandSurge] = Field(default_factory=list)
    supplier_delays: list[SupplierDelay] = Field(default_factory=list)
    route_outages: list[RouteOutage] = Field(default_factory=list)
    facility_outages: list[FacilityOutage] = Field(default_factory=list)
    batch_expiries: list[BatchExpiry] = Field(default_factory=list)


class CrisisLabSituation(BaseModel):
    description: str
    projected_unmet_demand_by_medicine: dict[str, float]
    network_service_level: float = Field(ge=0)
    quantity_transferred: int = Field(ge=0)
    transportation_cost: float = Field(ge=0)
    facilities_protected_from_projected_stockouts: int = Field(ge=0)
    expiry_risk_quantity_rescued: int = Field(ge=0)
    eligible_transfers: int = Field(ge=0)
    selected_transfers: int = Field(ge=0)


class CrisisLabTransfer(BaseModel):
    donor_facility_id: str
    receiver_facility_id: str
    medicine_id: str
    quantity_unit: str
    source_batch_id: str
    allocated_quantity: int = Field(ge=0)
    expected_arrival_date: date
    route_id: str
    transportation_cost: float = Field(ge=0)


class CrisisLabStrategyResult(CrisisLabSituation):
    strategy: str
    medicine_shortage_breakdown: dict[str, float]
    selected_transfer_details: list[CrisisLabTransfer]
    solver_status: str
    solver_message: str
    explanation: str


class CrisisLabDifference(BaseModel):
    strategy: str
    unmet_demand_absolute_change_from_disrupted: float
    unmet_demand_percentage_change_from_disrupted: float | None
    unmet_demand_absolute_change_from_baseline: float
    unmet_demand_percentage_change_from_baseline: float | None
    network_service_level_absolute_change_from_disrupted: float


class CrisisLabRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    run_id: str
    dataset_id: str
    is_synthetic: bool
    as_of_date: date
    simulation_timestamp: str
    baseline_situation: CrisisLabSituation
    disrupted_situation: CrisisLabSituation
    strategy_results: list[CrisisLabStrategyResult]
    differences: list[CrisisLabDifference]
    affected_facilities_and_medicines: list[str]
    solver_status: str
    assumptions: list[str]
    limitations: list[str]

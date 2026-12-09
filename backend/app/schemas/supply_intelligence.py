from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class InboundOrderRecord(BaseModel):
    order_id: str
    supplier_id: str
    supplier_name: str
    quantity: int = Field(ge=0)
    expected_on: date


class InventoryPositionRecord(BaseModel):
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    physical_on_hand_quantity: int = Field(ge=0)
    reserved_quantity: int = Field(ge=0)
    expired_quantity: int = Field(ge=0)
    unexpired_usable_quantity: int = Field(ge=0)
    confirmed_incoming_quantity: int = Field(ge=0)
    incoming_quantity_within_7_days: int = Field(ge=0)
    incoming_quantity_within_14_days: int = Field(ge=0)
    overdue_open_order_quantity: int = Field(ge=0)
    confirmed_inbound_orders: list[InboundOrderRecord]
    overdue_open_orders: list[InboundOrderRecord]
    average_recent_daily_demand: float = Field(ge=0)
    forecast_demand_next_7_days: float | None = Field(default=None, ge=0)
    forecast_demand_next_14_days: float | None = Field(default=None, ge=0)
    safeguarded_demand_next_7_days: float | None = Field(default=None, ge=0)
    safeguarded_demand_next_14_days: float | None = Field(default=None, ge=0)
    recent_demand_safeguard_applied: bool
    safety_stock: int = Field(ge=0)
    projected_available_inventory_14_days: float | None
    is_synthetic: bool


class InventoryPositionCollectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    dataset_id: str
    is_synthetic: bool
    as_of_date: date
    positions: list[InventoryPositionRecord]


class ExpiryStatus(str, Enum):
    EXPIRED = "expired"
    WITHIN_7_DAYS = "within_7_days"
    WITHIN_30_DAYS = "within_30_days"
    WITHIN_60_DAYS = "within_60_days"
    HEALTHY = "healthy"


class ExpiryBatchRecord(BaseModel):
    batch_id: str
    batch_code: str
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    expires_on: date
    days_until_expiry: int
    status: ExpiryStatus
    quantity_on_hand: int = Field(ge=0)
    quantity_reserved: int = Field(ge=0)
    unreserved_quantity: int = Field(ge=0)
    quantity_at_risk: int = Field(ge=0)
    estimated_wastage_quantity: float = Field(ge=0)
    is_synthetic: bool


class ExpiryFacilitySummary(BaseModel):
    facility_id: str
    facility_name: str
    batch_count: int = Field(ge=0)
    expired_batch_count: int = Field(ge=0)
    expired_quantity: int = Field(ge=0)
    at_risk_quantity_within_7_days: int = Field(ge=0)
    at_risk_quantity_within_30_days: int = Field(ge=0)
    at_risk_quantity_within_60_days: int = Field(ge=0)
    estimated_wastage_within_7_days: float = Field(ge=0)
    estimated_wastage_within_30_days: float = Field(ge=0)
    estimated_wastage_within_60_days: float = Field(ge=0)
    healthy_batch_count: int = Field(ge=0)


class ExpiryMedicineSummary(BaseModel):
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    batch_count: int = Field(ge=0)
    expired_batch_count: int = Field(ge=0)
    expired_quantity: int = Field(ge=0)
    at_risk_quantity_within_7_days: int = Field(ge=0)
    at_risk_quantity_within_30_days: int = Field(ge=0)
    at_risk_quantity_within_60_days: int = Field(ge=0)
    estimated_wastage_within_7_days: float = Field(ge=0)
    estimated_wastage_within_30_days: float = Field(ge=0)
    estimated_wastage_within_60_days: float = Field(ge=0)
    healthy_batch_count: int = Field(ge=0)


class ExpiryIntelligenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    dataset_id: str
    is_synthetic: bool
    as_of_date: date
    batches: list[ExpiryBatchRecord]
    facility_summaries: list[ExpiryFacilitySummary]
    medicine_summaries: list[ExpiryMedicineSummary]


class TransferEdgeRecord(BaseModel):
    donor_facility_id: str
    donor_facility_name: str
    receiver_facility_id: str
    receiver_facility_name: str
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    eligible_donor_batch_ids: list[str]
    maximum_transferable_quantity: int = Field(ge=0)
    receiver_shortage: float = Field(ge=0)
    donor_safety_stock: int = Field(ge=0)
    donor_usable_stock: int = Field(ge=0)
    route_id: str | None
    route_available: bool
    route_travel_time_hours: float | None = Field(default=None, ge=0)
    route_capacity: int | None = Field(default=None, ge=0)
    estimated_arrival_date: date | None
    batch_expiry_eligible: bool
    eligible: bool
    rejection_reasons: list[str]


class TransferEligibilityResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    dataset_id: str
    is_synthetic: bool
    as_of_date: date
    eligible_edge_count: int = Field(ge=0)
    rejected_edge_count: int = Field(ge=0)
    rejection_counts: dict[str, int]
    edges: list[TransferEdgeRecord]


class SupplierOptionRecord(BaseModel):
    supplier_id: str
    supplier_name: str
    lead_time_days: int = Field(ge=0)
    minimum_order_quantity: int = Field(ge=0)
    expected_delivery_date: date
    recommended: bool


class ProcurementRecommendationRecord(BaseModel):
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    current_usable_network_stock: int = Field(ge=0)
    safety_stock: int = Field(ge=0)
    forecast_network_demand_during_lead_time: float = Field(ge=0)
    planning_lead_time_days: int = Field(ge=0)
    confirmed_inbound_within_lead_time: int = Field(ge=0)
    overdue_open_order_quantity: int = Field(ge=0)
    estimated_procurement_gap: float = Field(ge=0)
    suggested_order_quantity: int = Field(ge=0)
    recommended_supplier_id: str | None
    recommended_supplier_name: str | None
    expected_delivery_date: date | None
    suitable_suppliers: list[SupplierOptionRecord]
    explanation: str


class ProcurementRecommendationsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    dataset_id: str
    is_synthetic: bool
    as_of_date: date
    recommendations: list[ProcurementRecommendationRecord]


class TransferOptimizationRequest(BaseModel):
    dataset_id: str | None = None
    facility_id: str | None = None
    medicine_id: str | None = None
    as_of_date: date | None = None


class OptimizationTransfer(BaseModel):
    donor_facility_id: str
    donor_facility_name: str
    receiver_facility_id: str
    receiver_facility_name: str
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    source_batch_id: str
    source_batch_code: str
    allocated_quantity: int = Field(ge=0)
    expected_arrival_date: date
    receiver_shortage_addressed: float = Field(ge=0)
    donor_stock_remaining: int = Field(ge=0)
    donor_safety_stock_retained: int = Field(ge=0)
    route_id: str
    travel_time_hours: float = Field(ge=0)
    transportation_cost: float = Field(ge=0)
    explanation: str


class OptimizationNetworkMetrics(BaseModel):
    projected_unmet_demand_by_medicine: dict[str, float]
    network_service_level: float = Field(ge=0)
    quantity_transferred_by_medicine: dict[str, int]
    transportation_cost: float = Field(ge=0)
    facilities_protected_from_projected_stockouts: int = Field(ge=0)
    expiry_risk_quantity_rescued: int = Field(ge=0)


class OptimizationStrategyResult(BaseModel):
    strategy: str
    projected_unmet_demand_by_medicine: dict[str, float]
    network_service_level: float = Field(ge=0)
    transportation_cost: float = Field(ge=0)
    quantity_transferred: int = Field(ge=0)
    quantity_transferred_by_medicine: dict[str, int]
    facilities_protected_from_projected_stockouts: int = Field(ge=0)
    expiry_risk_quantity_rescued: int = Field(ge=0)
    selected_transfers: list[OptimizationTransfer] = Field(default_factory=list)
    explanation: str


class UnselectedCandidateExplanation(BaseModel):
    donor_facility_id: str
    receiver_facility_id: str
    medicine_id: str
    source_batch_id: str
    route_id: str
    reason: str


class TransferOptimizationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    dataset_id: str
    is_synthetic: bool
    as_of_date: date
    solver_status: str
    solver_message: str
    objective_value: float | None = None
    selected_transfers: list[OptimizationTransfer]
    unselected_candidate_explanations: list[UnselectedCandidateExplanation]
    baseline_comparison: list[OptimizationStrategyResult]
    network_metrics: OptimizationNetworkMetrics
    assumptions: list[str]
    limitations: list[str]

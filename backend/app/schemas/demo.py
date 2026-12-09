from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


ReadinessStatus = Literal["healthy", "degraded", "unavailable", "not_checked"]


class ServiceCheck(BaseModel):
    status: ReadinessStatus
    detail: str
    duration_ms: float | None = None


class DatasetProvenance(BaseModel):
    dataset_id: str
    random_seed: int
    generator_version: str
    as_of_date: date
    generated_at: str
    facility_count: int
    medicine_count: int
    supplier_count: int
    historical_days: int
    is_synthetic: bool


class HealthResponse(BaseModel):
    checked_at: str
    overall_status: Literal["ready", "degraded", "unavailable"]
    api: ServiceCheck
    database: ServiceCheck
    dataset: ServiceCheck
    dataset_provenance: DatasetProvenance | None
    demo_baseline_restore_enabled: bool
    demo_baseline_restore_detail: str


class SystemReadinessResponse(HealthResponse):
    forecasting: ServiceCheck
    optimizer: ServiceCheck
    crisis_lab: ServiceCheck
    evaluation: ServiceCheck


class DemoBaselineRestoreRequest(BaseModel):
    confirmation: Literal["RESTORE SYNTHETIC DEMO BASELINE"]


class DemoBaselineRestoreResponse(BaseModel):
    dataset: DatasetProvenance
    validation_status: str
    inventory_batches_created: int = Field(ge=0)
    consumption_observations_created: int = Field(ge=0)
    routes_created: int = Field(ge=0)
    purchase_orders_created: int = Field(ge=0)
    restored_at: str

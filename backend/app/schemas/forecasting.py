from __future__ import annotations

from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class RiskLevel(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INSUFFICIENT_DATA = "insufficient_data"


class DataSufficiency(str, Enum):
    SUFFICIENT = "sufficient"
    INSUFFICIENT = "insufficient"


class MetricsResponse(BaseModel):
    mae: float = Field(ge=0)
    rmse: float = Field(ge=0)
    wape: float | None = Field(default=None, ge=0)
    wape_defined: bool


class MethodEvaluationResponse(BaseModel):
    forecast_method: str
    metrics: MetricsResponse


class EvaluationResponse(BaseModel):
    methods: list[MethodEvaluationResponse]
    selection_validation_methods: list[MethodEvaluationResponse]
    train_observations: int = Field(ge=0)
    test_observations: int = Field(ge=0)
    validation_train_observations: int = Field(ge=0)
    validation_observations: int = Field(ge=0)
    train_end_date: date
    test_start_date: date
    test_end_date: date
    validation_train_end_date: date
    validation_start_date: date
    validation_end_date: date


class DailyForecastPoint(BaseModel):
    forecast_date: date
    predicted_demand: float = Field(ge=0)


class ForecastRecord(BaseModel):
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    forecast_method: str | None
    forecast_generation_date: date
    forecast_horizon_days: int = Field(ge=0)
    predicted_daily_demand: list[DailyForecastPoint]
    predicted_demand_next_7_days: float | None = Field(default=None, ge=0)
    predicted_demand_next_14_days: float | None = Field(default=None, ge=0)
    historical_average_daily_demand: float = Field(ge=0)
    evaluation_metrics: MetricsResponse | None = None
    method_comparison: list[MethodEvaluationResponse] = Field(default_factory=list)
    evaluation: EvaluationResponse | None = None
    data_sufficiency_status: DataSufficiency
    historical_observations: int = Field(ge=0)
    limitations: list[str]


class ForecastCollectionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    dataset_id: str
    is_synthetic: bool
    as_of_date: date
    horizon_days: int
    forecasts: list[ForecastRecord]


class RiskFactorsResponse(BaseModel):
    usable_inventory: float = Field(ge=0)
    unexpired_on_hand_inventory: int = Field(ge=0)
    reserved_inventory_excluded: int = Field(ge=0)
    expired_inventory_excluded: int = Field(ge=0)
    recent_consumption_trend: str
    recent_consumption_trend_change_percent: float | None
    average_predicted_daily_demand: float = Field(ge=0)
    predicted_demand_next_7_days: float | None = Field(default=None, ge=0)
    predicted_demand_next_14_days: float | None = Field(default=None, ge=0)
    recent_demand_safeguard_applied: bool
    historical_observations: int = Field(ge=0)


class StockoutRiskRecord(BaseModel):
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    forecast_method: str | None
    risk_level: RiskLevel
    data_sufficiency_status: DataSufficiency
    usable_stock: float = Field(ge=0)
    average_predicted_daily_demand: float = Field(ge=0)
    estimated_days_of_stock: float | None = Field(default=None, ge=0)
    estimated_stockout_date: date | None
    predicted_demand_next_7_days: float | None = Field(default=None, ge=0)
    predicted_demand_next_14_days: float | None = Field(default=None, ge=0)
    expected_unmet_demand_over_forecast_horizon: float | None = Field(default=None, ge=0)
    projected_risk_level_after_confirmed_inbound: RiskLevel
    projected_stockout_date_after_confirmed_inbound: date | None
    projected_unmet_demand_after_confirmed_inbound: float | None = Field(default=None, ge=0)
    confirmed_inbound_quantity: int = Field(ge=0)
    incoming_quantity_within_7_days: int = Field(ge=0)
    incoming_quantity_within_14_days: int = Field(ge=0)
    overdue_open_order_quantity: int = Field(ge=0)
    recent_demand_safeguard_applied: bool
    forecast_horizon_days: int = Field(ge=0)
    risk_explanation: str
    contributing_factors: RiskFactorsResponse
    evaluation_metrics: MetricsResponse | None = None
    limitations: list[str]


class StockoutRiskCollectionResponse(BaseModel):
    dataset_id: str
    is_synthetic: bool
    as_of_date: date
    risks: list[StockoutRiskRecord]


class StockoutRiskDetailResponse(StockoutRiskRecord):
    dataset_id: str
    is_synthetic: bool
    as_of_date: date

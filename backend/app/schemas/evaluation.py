from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.crisis_lab import CrisisLabRunRequest


class EvaluationRunRequest(BaseModel):
    dataset_id: str | None = None


class EvaluationMetric(BaseModel):
    mae: float = Field(ge=0)
    rmse: float = Field(ge=0)
    wape: float | None = Field(default=None, ge=0)
    wape_defined: bool


class ForecastMethodResult(BaseModel):
    forecast_method: str
    metrics: EvaluationMetric
    evaluated_series_count: int = Field(ge=0)
    test_observations: int = Field(ge=0)


class ForecastGroupComparison(BaseModel):
    group_id: str
    group_name: str
    quantity_unit: str
    evaluated_series_count: int = Field(ge=0)
    insufficient_data_series_count: int = Field(ge=0)
    methods: list[ForecastMethodResult]
    best_by_test_mae: str | None


class RollingOriginMethodResult(BaseModel):
    forecast_method: str
    metrics: EvaluationMetric | None
    mae_difference_vs_sma7: float | None
    rmse_difference_vs_sma7: float | None
    evaluated_series_count: int = Field(ge=0)
    test_observations: int = Field(ge=0)


class RollingOriginUnitComparison(BaseModel):
    quantity_unit: str
    evaluated_series_count: int = Field(ge=0)
    insufficient_data_series_count: int = Field(ge=0)
    origins_per_series: int = Field(ge=0)
    methods: list[RollingOriginMethodResult]


class RollingOriginBenchmark(BaseModel):
    history_start_date: date
    history_end_date: date
    history_observations: int = Field(ge=0)
    horizon_days: int = Field(gt=0)
    step_days: int = Field(gt=0)
    minimum_training_observations: int = Field(gt=0)
    minimum_origins_per_series: int = Field(gt=0)
    evaluated_series_count: int = Field(ge=0)
    insufficient_data_series_count: int = Field(ge=0)
    insufficient_data_reasons: dict[str, int]
    aggregation_method: str
    by_quantity_unit: list[RollingOriginUnitComparison]


class ForecastSeriesResult(BaseModel):
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    historical_observations: int = Field(ge=0)
    data_status: Literal["evaluated", "insufficient_data"]
    insufficient_reason: str | None = None
    train_observations: int = Field(ge=0)
    validation_train_observations: int = Field(ge=0)
    validation_observations: int = Field(ge=0)
    test_observations: int = Field(ge=0)
    validation_start_date: date | None = None
    validation_end_date: date | None = None
    test_start_date: date | None = None
    test_end_date: date | None = None
    methods: list[ForecastMethodResult] = Field(default_factory=list)


class ForecastingBenchmark(BaseModel):
    evaluated_series_count: int = Field(ge=0)
    insufficient_data_series_count: int = Field(ge=0)
    insufficient_data_reasons: dict[str, int]
    evaluation_horizon_days: int = Field(gt=0)
    validation_horizon_days: int = Field(gt=0)
    minimum_training_observations: int = Field(gt=0)
    moving_average_window_days: int = Field(gt=0)
    by_quantity_unit: list[ForecastGroupComparison]
    by_medicine: list[ForecastGroupComparison]
    by_facility_and_unit: list[ForecastGroupComparison]
    series: list[ForecastSeriesResult]
    rolling_origin: RollingOriginBenchmark | None = None


class MedicineStrategyMetrics(BaseModel):
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    unmet_demand_by_strategy: dict[str, float]
    quantity_transferred_by_strategy: dict[str, int]
    expiry_rescue_quantity_by_strategy: dict[str, int]
    unmet_demand_improvement_vs_greedy_percent: dict[str, float | None]


class OptimizationStrategyMetrics(BaseModel):
    strategy: str
    solver_status: str
    network_service_level: float = Field(ge=0, le=1)
    transportation_cost: float = Field(ge=0)
    facilities_protected: int = Field(ge=0)
    explanation: str


class OptimizationBenchmark(BaseModel):
    solver_status: str
    solver_message: str
    runtime_ms: float = Field(ge=0)
    same_initial_snapshot: bool
    strategies: list[OptimizationStrategyMetrics]
    by_medicine: list[MedicineStrategyMetrics]
    expiry_wastage_assessment: str
    assumptions: list[str]
    limitations: list[str]


class AblationMedicineMetric(BaseModel):
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    unmet_demand: float
    transportation_cost: float
    expiry_rescue_quantity: int


class AblationExperiment(BaseModel):
    experiment_id: str
    label: str
    status: Literal["measured", "unsupported"]
    is_counterfactual: bool
    constraints_enabled: list[str]
    constraints_disabled: list[str]
    solver_status: str | None
    by_medicine: list[AblationMedicineMetric]
    explanation: str


class AblationStudy(BaseModel):
    experiments: list[AblationExperiment]
    limitations: list[str]


class CrisisStrategyMetrics(BaseModel):
    strategy: str
    solver_status: str
    network_service_level: float = Field(ge=0, le=1)
    transportation_cost: float = Field(ge=0)
    facilities_protected: int = Field(ge=0)
    unmet_demand_by_medicine: dict[str, float]
    quantity_transferred_by_medicine: dict[str, int]
    quantity_units_by_medicine: dict[str, str]
    explanation: str


class CrisisScenarioBenchmark(BaseModel):
    scenario_id: str
    label: str
    status: Literal["completed", "skipped", "failed"]
    configuration: CrisisLabRunRequest
    crisis_lab_run_id: str | None = None
    baseline_service_level: float | None = None
    disrupted_service_level: float | None = None
    strategies: list[CrisisStrategyMetrics]
    solver_status: str | None
    error: str | None = None
    limitations: list[str]


class CrisisBenchmark(BaseModel):
    scenarios: list[CrisisScenarioBenchmark]
    limitations: list[str]


class EvaluationConfiguration(BaseModel):
    algorithm_identifier: str
    forecasting_methods: list[str]
    forecasting_evaluation_horizon_days: int
    forecasting_validation_horizon_days: int
    forecasting_minimum_training_observations: int
    forecasting_moving_average_window_days: int
    forecasting_rolling_origin_horizon_days: int = 14
    forecasting_rolling_origin_step_days: int = 14
    forecasting_rolling_origin_minimum_origins: int = 2
    redistribution_strategies: list[str]
    crisis_scenarios: dict[str, CrisisLabRunRequest | None]
    ablation_mode: str
    deterministic_inputs: bool


class EvaluationRunSummary(BaseModel):
    run_id: str
    dataset_id: str
    dataset_seed: int
    generator_version: str
    as_of_date: date
    source_snapshot_hash: str
    executed_at: str
    is_synthetic: bool
    forecasting_evaluated_series: int
    forecasting_insufficient_series: int
    optimizer_solver_status: str
    crisis_scenario_count: int


class EvaluationRunListResponse(BaseModel):
    dataset_id: str
    is_synthetic: bool
    runs: list[EvaluationRunSummary]


class EvaluationRunResponse(EvaluationRunSummary):
    model_config = ConfigDict(from_attributes=True)

    configuration: EvaluationConfiguration
    forecasting: ForecastingBenchmark
    optimization: OptimizationBenchmark
    ablation: AblationStudy
    crisis: CrisisBenchmark


class ForecastingComparisonResponse(BaseModel):
    run_id: str
    dataset_id: str
    forecasting: ForecastingBenchmark


class OptimizationComparisonResponse(BaseModel):
    run_id: str
    dataset_id: str
    optimization: OptimizationBenchmark


class AblationResultsResponse(BaseModel):
    run_id: str
    dataset_id: str
    ablation: AblationStudy


class CrisisBenchmarkResponse(BaseModel):
    run_id: str
    dataset_id: str
    crisis: CrisisBenchmark

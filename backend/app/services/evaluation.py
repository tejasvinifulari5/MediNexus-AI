from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import time
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import (
    DailyConsumption,
    DatasetMetadata,
    EvaluationRun,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    TransportRoute,
)
from app.schemas.crisis_lab import (
    BatchExpiry,
    CrisisLabRunRequest,
    DemandSurge,
    FacilityOutage,
    RouteOutage,
    SupplierDelay,
)
from app.schemas.evaluation import (
    AblationExperiment,
    AblationMedicineMetric,
    AblationResultsResponse,
    AblationStudy,
    CrisisBenchmark,
    CrisisBenchmarkResponse,
    CrisisScenarioBenchmark,
    CrisisStrategyMetrics,
    EvaluationConfiguration,
    EvaluationMetric,
    EvaluationRunListResponse,
    EvaluationRunResponse,
    EvaluationRunSummary,
    ForecastGroupComparison,
    ForecastMethodResult,
    ForecastSeriesResult,
    ForecastingBenchmark,
    ForecastingComparisonResponse,
    MedicineStrategyMetrics,
    OptimizationBenchmark,
    OptimizationComparisonResponse,
    OptimizationStrategyMetrics,
    RollingOriginBenchmark,
    RollingOriginMethodResult,
    RollingOriginUnitComparison,
)
from app.services.crisis_lab import run_crisis_lab
from app.services.forecasting import (
    DEFAULT_EVALUATION_HORIZON,
    DEFAULT_MOVING_WINDOW,
    DEFAULT_ROLLING_ORIGIN_HORIZON,
    DEFAULT_ROLLING_ORIGIN_STEP,
    MINIMUM_HISTORY,
    MINIMUM_ROLLING_ORIGINS,
    ForecastMethod,
    evaluate_forecast_methods,
    evaluate_forecast_methods_rolling_origin,
)
from app.services.global_resource_optimizer import get_transfer_optimization
from app.services.transfer_approval import compute_optimizer_source_hash


_ALGORITHM_IDENTIFIER = "forecast-baselines-v1/rolling-origin-v1/global-resource-optimizer-v1/crisis-lab-v1"
_STRATEGIES = ("do_nothing", "greedy", "global_milp")
_ABLATION_CONSTRAINTS = [
    "source batch availability",
    "receiver projected shortage",
    "donor safety-stock surplus",
    "route-medicine transport capacity",
    "batch validity through estimated arrival",
]


class EvaluationConflict(ValueError):
    pass


def _round(value: float) -> float:
    return round(value, 6)


def _metric_result(method: str, metric: EvaluationMetric, count: int, observations: int) -> ForecastMethodResult:
    return ForecastMethodResult(
        forecast_method=method,
        metrics=metric,
        evaluated_series_count=count,
        test_observations=observations,
    )


def _forecasting_benchmark(
    session: Session,
    dataset_id: str,
    metadata: DatasetMetadata,
) -> ForecastingBenchmark:
    facilities = session.scalars(
        select(Facility)
        .where(Facility.dataset_id == dataset_id)
        .order_by(Facility.id)
    ).all()
    medicines = session.scalars(
        select(Medicine)
        .where(Medicine.dataset_id == dataset_id)
        .order_by(Medicine.id)
    ).all()
    rows = session.scalars(
        select(DailyConsumption)
        .where(DailyConsumption.dataset_id == dataset_id)
        .order_by(
            DailyConsumption.facility_id,
            DailyConsumption.medicine_id,
            DailyConsumption.consumption_date,
        )
    ).all()
    histories: dict[tuple[str, str], list[DailyConsumption]] = defaultdict(list)
    for row in rows:
        histories[(row.facility_id, row.medicine_id)].append(row)

    start_date = metadata.period_start
    expected_dates = [
        start_date + timedelta(days=offset)
        for offset in range(metadata.historical_days)
    ]
    series_results: list[ForecastSeriesResult] = []
    reason_counts: dict[str, int] = defaultdict(int)
    rolling_series_by_unit = defaultdict(list)
    rolling_series_count_by_unit: dict[str, int] = defaultdict(int)
    rolling_reason_counts: dict[str, int] = defaultdict(int)

    for facility in facilities:
        for medicine in medicines:
            rolling_series_count_by_unit[medicine.quantity_unit] += 1
            history = histories[(facility.id, medicine.id)]
            dates = [item.consumption_date for item in history]
            values = [item.quantity_requested for item in history]
            if dates != expected_dates:
                reason = "incomplete_daily_history"
                evaluation = None
                rolling_reason_counts[reason] += 1
            else:
                evaluation = evaluate_forecast_methods(values)
                rolling_evaluation = evaluate_forecast_methods_rolling_origin(
                    values,
                    horizon=DEFAULT_ROLLING_ORIGIN_HORIZON,
                    step=DEFAULT_ROLLING_ORIGIN_STEP,
                    minimum_training_observations=MINIMUM_HISTORY,
                    minimum_origins=MINIMUM_ROLLING_ORIGINS,
                )
                if rolling_evaluation is None:
                    rolling_reason_counts[
                        "insufficient_chronological_history"
                    ] += 1
                else:
                    rolling_series_by_unit[medicine.quantity_unit].append(
                        rolling_evaluation
                    )
                reason = (
                    "insufficient_chronological_history"
                    if evaluation is None
                    else None
                )
            if evaluation is None:
                reason_counts[reason or "insufficient_chronological_history"] += 1
                series_results.append(
                    ForecastSeriesResult(
                        facility_id=facility.id,
                        facility_name=facility.name,
                        medicine_id=medicine.id,
                        medicine_name=medicine.name,
                        quantity_unit=medicine.quantity_unit,
                        historical_observations=len(values),
                        data_status="insufficient_data",
                        insufficient_reason=reason,
                        train_observations=0,
                        validation_train_observations=0,
                        validation_observations=0,
                        test_observations=0,
                        methods=[],
                    )
                )
                continue

            methods = [
                ForecastMethodResult(
                    forecast_method=result.method.value,
                    metrics=EvaluationMetric(
                        mae=_round(result.metrics.mae),
                        rmse=_round(result.metrics.rmse),
                        wape=(
                            _round(result.metrics.wape)
                            if result.metrics.wape is not None
                            else None
                        ),
                        wape_defined=result.metrics.wape_defined,
                    ),
                    evaluated_series_count=1,
                    test_observations=evaluation.test_observations,
                )
                for result in evaluation.methods
            ]
            series_results.append(
                ForecastSeriesResult(
                    facility_id=facility.id,
                    facility_name=facility.name,
                    medicine_id=medicine.id,
                    medicine_name=medicine.name,
                    quantity_unit=medicine.quantity_unit,
                    historical_observations=len(values),
                    data_status="evaluated",
                    train_observations=evaluation.train_observations,
                    validation_train_observations=(
                        evaluation.validation_train_observations
                    ),
                    validation_observations=evaluation.validation_observations,
                    test_observations=evaluation.test_observations,
                    validation_start_date=dates[evaluation.validation_start_index],
                    validation_end_date=dates[evaluation.test_start_index - 1],
                    test_start_date=dates[evaluation.test_start_index],
                    test_end_date=dates[-1],
                    methods=methods,
                )
            )

    def grouped_comparisons(
        key_fn,
        name_fn,
    ) -> list[ForecastGroupComparison]:
        grouped: dict[tuple[str, str], list[ForecastSeriesResult]] = defaultdict(list)
        for item in series_results:
            group_id, unit = key_fn(item)
            grouped[(group_id, unit)].append(item)

        comparisons = []
        for (group_id, unit), members in sorted(grouped.items()):
            evaluated = [item for item in members if item.data_status == "evaluated"]
            method_results = []
            for method in ForecastMethod:
                entries = [
                    result
                    for series in evaluated
                    for result in series.methods
                    if result.forecast_method == method.value
                ]
                if entries:
                    defined_wape = [
                        entry.metrics.wape
                        for entry in entries
                        if entry.metrics.wape is not None
                    ]
                    metric = EvaluationMetric(
                        mae=_round(sum(entry.metrics.mae for entry in entries) / len(entries)),
                        rmse=_round(sum(entry.metrics.rmse for entry in entries) / len(entries)),
                        wape=(
                            _round(sum(defined_wape) / len(defined_wape))
                            if defined_wape
                            else None
                        ),
                        wape_defined=bool(defined_wape),
                    )
                    observations = sum(entry.test_observations for entry in entries)
                else:
                    metric = EvaluationMetric(
                        mae=0,
                        rmse=0,
                        wape=None,
                        wape_defined=False,
                    )
                    observations = 0
                method_results.append(
                    _metric_result(
                        method.value,
                        metric,
                        len(entries),
                        observations,
                    )
                )
            best_method = (
                min(
                    (item for item in method_results if item.evaluated_series_count),
                    key=lambda item: item.metrics.mae,
                ).forecast_method
                if evaluated
                else None
            )
            comparisons.append(
                ForecastGroupComparison(
                    group_id=group_id,
                    group_name=name_fn(members[0]),
                    quantity_unit=unit,
                    evaluated_series_count=len(evaluated),
                    insufficient_data_series_count=len(members) - len(evaluated),
                    methods=method_results,
                    best_by_test_mae=best_method,
                )
            )
        return comparisons

    facility_names = {item.id: item.name for item in facilities}
    medicine_names = {item.id: item.name for item in medicines}
    by_unit = grouped_comparisons(
        lambda item: (item.quantity_unit, item.quantity_unit),
        lambda item: item.quantity_unit,
    )
    by_medicine = grouped_comparisons(
        lambda item: (item.medicine_id, item.quantity_unit),
        lambda item: medicine_names[item.medicine_id],
    )
    by_facility = grouped_comparisons(
        lambda item: (item.facility_id, item.quantity_unit),
        lambda item: facility_names[item.facility_id],
    )
    evaluated_count = sum(item.data_status == "evaluated" for item in series_results)
    rolling_unit_comparisons = []
    for quantity_unit, series_count in sorted(rolling_series_count_by_unit.items()):
        evaluations = rolling_series_by_unit[quantity_unit]
        method_results = []
        for method in ForecastMethod:
            method_evaluations = [
                next(item for item in evaluation.methods if item.method == method)
                for evaluation in evaluations
            ]
            if method_evaluations:
                wape_values = [
                    item.metrics.wape
                    for item in method_evaluations
                    if item.metrics.wape is not None
                ]
                aggregate_metric = EvaluationMetric(
                    mae=_round(
                        sum(item.metrics.mae for item in method_evaluations)
                        / len(method_evaluations)
                    ),
                    rmse=_round(
                        sum(item.metrics.rmse for item in method_evaluations)
                        / len(method_evaluations)
                    ),
                    wape=(
                        _round(sum(wape_values) / len(wape_values))
                        if wape_values
                        else None
                    ),
                    wape_defined=bool(wape_values),
                )
                mae_difference = _round(
                    sum(
                        item.mae_difference_vs_sma7
                        for item in method_evaluations
                    )
                    / len(method_evaluations)
                )
                rmse_difference = _round(
                    sum(
                        item.rmse_difference_vs_sma7
                        for item in method_evaluations
                    )
                    / len(method_evaluations)
                )
            else:
                aggregate_metric = None
                mae_difference = None
                rmse_difference = None
            method_results.append(
                RollingOriginMethodResult(
                    forecast_method=method.value,
                    metrics=aggregate_metric,
                    mae_difference_vs_sma7=mae_difference,
                    rmse_difference_vs_sma7=rmse_difference,
                    evaluated_series_count=len(method_evaluations),
                    test_observations=sum(
                        evaluation.test_observations for evaluation in evaluations
                    ),
                )
            )
        rolling_unit_comparisons.append(
            RollingOriginUnitComparison(
                quantity_unit=quantity_unit,
                evaluated_series_count=len(evaluations),
                insufficient_data_series_count=series_count - len(evaluations),
                origins_per_series=(
                    min(item.origin_count for item in evaluations)
                    if evaluations
                    else 0
                ),
                methods=method_results,
            )
        )
    rolling_evaluated_count = sum(
        len(items) for items in rolling_series_by_unit.values()
    )
    rolling_benchmark = RollingOriginBenchmark(
        history_start_date=metadata.period_start,
        history_end_date=metadata.as_of_date,
        history_observations=metadata.historical_days,
        horizon_days=DEFAULT_ROLLING_ORIGIN_HORIZON,
        step_days=DEFAULT_ROLLING_ORIGIN_STEP,
        minimum_training_observations=MINIMUM_HISTORY,
        minimum_origins_per_series=MINIMUM_ROLLING_ORIGINS,
        evaluated_series_count=rolling_evaluated_count,
        insufficient_data_series_count=(
            sum(rolling_series_count_by_unit.values()) - rolling_evaluated_count
        ),
        insufficient_data_reasons=dict(sorted(rolling_reason_counts.items())),
        aggregation_method=(
            "Macro-average per-series MAE/RMSE within each quantity unit; "
            "each series pools distinct test observations across rolling origins. "
            "Different quantity units are not pooled."
        ),
        by_quantity_unit=rolling_unit_comparisons,
    )
    return ForecastingBenchmark(
        evaluated_series_count=evaluated_count,
        insufficient_data_series_count=len(series_results) - evaluated_count,
        insufficient_data_reasons=dict(sorted(reason_counts.items())),
        evaluation_horizon_days=DEFAULT_EVALUATION_HORIZON,
        validation_horizon_days=DEFAULT_EVALUATION_HORIZON,
        minimum_training_observations=MINIMUM_HISTORY,
        moving_average_window_days=DEFAULT_MOVING_WINDOW,
        by_quantity_unit=by_unit,
        by_medicine=by_medicine,
        by_facility_and_unit=by_facility,
        series=series_results,
        rolling_origin=rolling_benchmark,
    )


def _optimization_benchmark(
    session: Session,
    dataset_id: str,
) -> tuple[OptimizationBenchmark, dict[str, list[AblationMedicineMetric]]]:
    started = time.perf_counter()
    response = get_transfer_optimization(session, dataset_id)
    runtime_ms = (time.perf_counter() - started) * 1000
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    medicines = {
        item.id: item
        for item in session.scalars(
            select(Medicine).where(Medicine.dataset_id == dataset_id)
        ).all()
    }
    batches = {
        item.id: item
        for item in session.scalars(
            select(InventoryBatch).where(InventoryBatch.dataset_id == dataset_id)
        ).all()
    }
    strategies = {item.strategy: item for item in response.baseline_comparison}
    strategy_metrics = [
        OptimizationStrategyMetrics(
            strategy=strategy,
            solver_status=(
                response.solver_status if strategy == "global_milp" else "not_applicable"
            ),
            network_service_level=strategies[strategy].network_service_level,
            transportation_cost=strategies[strategy].transportation_cost,
            facilities_protected=(
                strategies[strategy].facilities_protected_from_projected_stockouts
            ),
            explanation=strategies[strategy].explanation,
        )
        for strategy in _STRATEGIES
        if strategy in strategies
    ]

    per_medicine: list[MedicineStrategyMetrics] = []
    ablation_metrics: dict[str, list[AblationMedicineMetric]] = {
        strategy: [] for strategy in _STRATEGIES
    }
    for medicine_id, medicine in sorted(medicines.items()):
        unmet = {
            strategy: strategies[strategy].projected_unmet_demand_by_medicine.get(
                medicine_id, 0.0
            )
            for strategy in _STRATEGIES
            if strategy in strategies
        }
        quantities = {
            strategy: strategies[strategy].quantity_transferred_by_medicine.get(
                medicine_id, 0
            )
            for strategy in _STRATEGIES
            if strategy in strategies
        }
        expiry_rescue = {strategy: 0 for strategy in _STRATEGIES if strategy in strategies}
        costs = {strategy: 0.0 for strategy in _STRATEGIES if strategy in strategies}
        for strategy in _STRATEGIES:
            result = strategies.get(strategy)
            if result is None:
                continue
            for transfer in result.selected_transfers:
                if transfer.medicine_id != medicine_id:
                    continue
                costs[strategy] += transfer.transportation_cost
                batch = batches.get(transfer.source_batch_id)
                if (
                    batch is not None
                    and metadata.as_of_date <= batch.expires_on
                    <= metadata.as_of_date + timedelta(days=30)
                ):
                    expiry_rescue[strategy] += transfer.allocated_quantity
        greedy_unmet = unmet.get("greedy", 0.0)
        improvement = {
            strategy: (
                _round((greedy_unmet - value) / greedy_unmet * 100)
                if greedy_unmet > 1e-9
                else None
            )
            for strategy, value in unmet.items()
        }
        per_medicine.append(
            MedicineStrategyMetrics(
                medicine_id=medicine_id,
                medicine_name=medicine.name,
                quantity_unit=medicine.quantity_unit,
                unmet_demand_by_strategy=unmet,
                quantity_transferred_by_strategy=quantities,
                expiry_rescue_quantity_by_strategy=expiry_rescue,
                unmet_demand_improvement_vs_greedy_percent=improvement,
            )
        )
        for strategy in _STRATEGIES:
            if strategy not in strategies:
                continue
            ablation_metrics[strategy].append(
                AblationMedicineMetric(
                    medicine_id=medicine_id,
                    medicine_name=medicine.name,
                    quantity_unit=medicine.quantity_unit,
                    unmet_demand=unmet[strategy],
                    transportation_cost=_round(costs[strategy]),
                    expiry_rescue_quantity=expiry_rescue[strategy],
                )
            )

    return (
        OptimizationBenchmark(
            solver_status=response.solver_status,
            solver_message=response.solver_message,
            runtime_ms=_round(runtime_ms),
            same_initial_snapshot=True,
            strategies=strategy_metrics,
            by_medicine=per_medicine,
            expiry_wastage_assessment=(
                "Not measured. Expiry-rescue quantity is an optimizer proxy for "
                "near-expiry stock selected for redistribution; it is not estimated "
                "wastage avoided."
            ),
            assumptions=response.assumptions,
            limitations=response.limitations
            + [
                "Transferred quantity is reported by medicine and unit; unlike units are not pooled.",
                "Runtime is a single wall-clock measurement of the optimizer service call and is environment-dependent.",
                "Expiry-risk rescue is not an estimate of actual wastage reduction.",
            ],
        ),
        ablation_metrics,
    )


def _ablation_study(
    solver_status: str,
    measured_by_strategy: dict[str, list[AblationMedicineMetric]],
) -> AblationStudy:
    experiments = [
        AblationExperiment(
            experiment_id="full_constraint_aware_optimizer",
            label="Full constraint-aware optimizer",
            status="measured",
            is_counterfactual=False,
            constraints_enabled=list(_ABLATION_CONSTRAINTS),
            constraints_disabled=[],
            solver_status=solver_status,
            by_medicine=measured_by_strategy.get("global_milp", []),
            explanation=(
                "Observed production optimizer result. No production constraints were changed."
            ),
        )
    ]
    for experiment_id, label, constraint in (
        (
            "without_expiry_eligibility",
            "Without expiry eligibility",
            "batch validity through estimated arrival",
        ),
        (
            "without_transport_capacity",
            "Without transport capacity",
            "route-medicine transport capacity",
        ),
        (
            "without_donor_safety_stock",
            "Without donor safety stock",
            "donor safety-stock surplus",
        ),
    ):
        experiments.append(
            AblationExperiment(
                experiment_id=experiment_id,
                label=label,
                status="unsupported",
                is_counterfactual=True,
                constraints_enabled=[
                    item for item in _ABLATION_CONSTRAINTS if item != constraint
                ],
                constraints_disabled=[constraint],
                solver_status=None,
                by_medicine=[],
                explanation=(
                    "Not run: the production optimizer has no isolated, configurable "
                    "constraint switch. Candidate eligibility and variable bounds encode "
                    "these rules before the solver, so removing one correctly requires a "
                    "separate experimental formulation and validation."
                ),
            )
        )
    return AblationStudy(
        experiments=experiments,
        limitations=[
            "No relaxed-constraint result is generated because the existing optimizer does not expose a safe experimental mode.",
            "The production optimizer and its constraints remain unchanged.",
            "The measured full-optimizer row is the existing production result, not an ablation.",
        ],
    )


def _scenario_configurations(
    session: Session,
    dataset_id: str,
    metadata: DatasetMetadata,
) -> tuple[dict[str, CrisisLabRunRequest | None], dict[str, str]]:
    medicines = session.scalars(
        select(Medicine)
        .where(Medicine.dataset_id == dataset_id)
        .order_by(Medicine.id)
    ).all()
    facilities = session.scalars(
        select(Facility)
        .where(Facility.dataset_id == dataset_id, Facility.is_active.is_(True))
        .order_by(Facility.id)
    ).all()
    routes = session.scalars(
        select(TransportRoute)
        .where(TransportRoute.dataset_id == dataset_id)
        .order_by(TransportRoute.id)
    ).all()
    batches = session.scalars(
        select(InventoryBatch)
        .where(InventoryBatch.dataset_id == dataset_id)
        .order_by(InventoryBatch.id)
    ).all()
    open_order = session.scalars(
        select(PurchaseOrder)
        .where(
            PurchaseOrder.dataset_id == dataset_id,
            PurchaseOrder.status == "open",
            PurchaseOrder.expected_on >= metadata.as_of_date,
        )
        .order_by(PurchaseOrder.id)
    ).first()

    demand = (
        DemandSurge(medicine_id=medicines[0].id, percentage=25)
        if medicines
        else None
    )
    delay = (
        SupplierDelay(purchase_order_id=open_order.id, delay_days=7)
        if open_order is not None
        else None
    )
    route = next((item for item in routes if item.is_available), None)
    route_outage = RouteOutage(route_id=route.id) if route is not None else None
    facility_outage = (
        FacilityOutage(facility_id=facilities[0].id) if facilities else None
    )
    batch = next(
        (
            item
            for item in batches
            if item.expires_on >= metadata.as_of_date
            and item.quantity_on_hand > item.quantity_reserved
        ),
        None,
    )
    batch_expiry = BatchExpiry(batch_id=batch.id) if batch is not None else None

    requests: dict[str, CrisisLabRunRequest | None] = {
        "demand_surge": (
            CrisisLabRunRequest(dataset_id=dataset_id, demand_surges=[demand])
            if demand
            else None
        ),
        "supplier_delay": (
            CrisisLabRunRequest(dataset_id=dataset_id, supplier_delays=[delay])
            if delay
            else None
        ),
        "route_outage": (
            CrisisLabRunRequest(dataset_id=dataset_id, route_outages=[route_outage])
            if route_outage
            else None
        ),
        "facility_outage": (
            CrisisLabRunRequest(dataset_id=dataset_id, facility_outages=[facility_outage])
            if facility_outage
            else None
        ),
        "batch_expiry": (
            CrisisLabRunRequest(dataset_id=dataset_id, batch_expiries=[batch_expiry])
            if batch_expiry
            else None
        ),
    }
    combined = CrisisLabRunRequest(
        dataset_id=dataset_id,
        demand_surges=[demand] if demand else [],
        supplier_delays=[delay] if delay else [],
        route_outages=[route_outage] if route_outage else [],
        facility_outages=[facility_outage] if facility_outage else [],
        batch_expiries=[batch_expiry] if batch_expiry else [],
    )
    requests["combined_disruptions"] = (
        combined
        if any(
            (
                combined.demand_surges,
                combined.supplier_delays,
                combined.route_outages,
                combined.facility_outages,
                combined.batch_expiries,
            )
        )
        else None
    )
    skipped = {
        "demand_surge": "No medicine is available for a demand-surge scenario.",
        "supplier_delay": "No non-overdue open purchase order exists for a supplier-delay scenario.",
        "route_outage": "No route is available for a route-outage scenario.",
        "facility_outage": "No active facility is available for a facility-outage scenario.",
        "batch_expiry": "No inventory batch exists for a batch-expiry scenario.",
        "combined_disruptions": "No supported disruption input is available for a combined scenario.",
    }
    return requests, skipped


def _crisis_benchmark(
    session: Session,
    dataset_id: str,
    metadata: DatasetMetadata,
) -> tuple[CrisisBenchmark, dict[str, CrisisLabRunRequest | None]]:
    configurations, skipped_reasons = _scenario_configurations(
        session, dataset_id, metadata
    )
    medicines = {
        item.id: item
        for item in session.scalars(
            select(Medicine).where(Medicine.dataset_id == dataset_id)
        ).all()
    }
    results: list[CrisisScenarioBenchmark] = []
    for scenario_id, request in configurations.items():
        label = scenario_id.replace("_", " ").title()
        if request is None:
            results.append(
                CrisisScenarioBenchmark(
                    scenario_id=scenario_id,
                    label=label,
                    status="skipped",
                    configuration=CrisisLabRunRequest(dataset_id=dataset_id),
                    strategies=[],
                    solver_status=None,
                    error=skipped_reasons[scenario_id],
                    limitations=[],
                )
            )
            continue
        try:
            response = run_crisis_lab(session, dataset_id, request)
        except (LookupError, ValueError, RuntimeError, SQLAlchemyError) as error:
            if isinstance(error, SQLAlchemyError):
                session.rollback()
            results.append(
                CrisisScenarioBenchmark(
                    scenario_id=scenario_id,
                    label=label,
                    status="failed",
                    configuration=request,
                    strategies=[],
                    solver_status=None,
                    error=f"{type(error).__name__}: {error}",
                    limitations=[],
                )
            )
            continue

        normalized_strategies = []
        for strategy in response.strategy_results:
            transferred: dict[str, int] = defaultdict(int)
            units: dict[str, str] = {}
            for transfer in strategy.selected_transfer_details:
                transferred[transfer.medicine_id] += transfer.allocated_quantity
                units[transfer.medicine_id] = transfer.quantity_unit
            normalized_strategies.append(
                CrisisStrategyMetrics(
                    strategy=strategy.strategy,
                    solver_status=strategy.solver_status,
                    network_service_level=strategy.network_service_level,
                    transportation_cost=strategy.transportation_cost,
                    facilities_protected=(
                        strategy.facilities_protected_from_projected_stockouts
                    ),
                    unmet_demand_by_medicine=(
                        strategy.projected_unmet_demand_by_medicine
                    ),
                    quantity_transferred_by_medicine=dict(sorted(transferred.items())),
                    quantity_units_by_medicine=units,
                    explanation=strategy.explanation,
                )
            )
        results.append(
            CrisisScenarioBenchmark(
                scenario_id=scenario_id,
                label=label,
                status="completed",
                configuration=request,
                crisis_lab_run_id=response.run_id,
                baseline_service_level=response.baseline_situation.network_service_level,
                disrupted_service_level=response.disrupted_situation.network_service_level,
                strategies=normalized_strategies,
                solver_status=response.solver_status,
                limitations=response.assumptions + response.limitations,
            )
        )
    return (
        CrisisBenchmark(
            scenarios=results,
            limitations=[
                "Scenario entities are selected deterministically by stable ID from the dataset; the exact request is stored with each scenario.",
                "All strategies within each CrisisLab run use the same disrupted in-memory snapshot.",
                "Recovery benefit is reported only through CrisisLab's supported service-level and unmet-demand comparisons.",
                "The simulator is a single-period estimate; it does not model a time-stepped recovery trajectory.",
            ],
        ),
        configurations,
    )


def _summary(response: EvaluationRunResponse) -> EvaluationRunSummary:
    return EvaluationRunSummary(
        run_id=response.run_id,
        dataset_id=response.dataset_id,
        dataset_seed=response.dataset_seed,
        generator_version=response.generator_version,
        as_of_date=response.as_of_date,
        source_snapshot_hash=response.source_snapshot_hash,
        executed_at=response.executed_at,
        is_synthetic=response.is_synthetic,
        forecasting_evaluated_series=response.forecasting.evaluated_series_count,
        forecasting_insufficient_series=response.forecasting.insufficient_data_series_count,
        optimizer_solver_status=response.optimization.solver_status,
        crisis_scenario_count=sum(
            scenario.status == "completed" for scenario in response.crisis.scenarios
        ),
    )


def run_evaluation_suite(
    session: Session,
    dataset_id: str,
) -> EvaluationRunResponse:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    if not metadata.is_synthetic:
        raise ValueError("The Evaluation Lab accepts synthetic datasets only.")
    source_hash = compute_optimizer_source_hash(session, dataset_id)
    if source_hash is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")

    forecasting = _forecasting_benchmark(session, dataset_id, metadata)
    optimization, measured_ablation = _optimization_benchmark(session, dataset_id)
    ablation = _ablation_study(optimization.solver_status, measured_ablation)
    crisis, scenario_configs = _crisis_benchmark(session, dataset_id, metadata)
    confirmed_source_hash = compute_optimizer_source_hash(session, dataset_id)
    if confirmed_source_hash != source_hash:
        session.rollback()
        raise EvaluationConflict(
            "The source dataset changed during evaluation; no evaluation record was saved."
        )

    executed_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    configuration = EvaluationConfiguration(
        algorithm_identifier=_ALGORITHM_IDENTIFIER,
        forecasting_methods=[method.value for method in ForecastMethod],
        forecasting_evaluation_horizon_days=DEFAULT_EVALUATION_HORIZON,
        forecasting_validation_horizon_days=DEFAULT_EVALUATION_HORIZON,
        forecasting_minimum_training_observations=MINIMUM_HISTORY,
        forecasting_moving_average_window_days=DEFAULT_MOVING_WINDOW,
        forecasting_rolling_origin_horizon_days=DEFAULT_ROLLING_ORIGIN_HORIZON,
        forecasting_rolling_origin_step_days=DEFAULT_ROLLING_ORIGIN_STEP,
        forecasting_rolling_origin_minimum_origins=MINIMUM_ROLLING_ORIGINS,
        redistribution_strategies=list(_STRATEGIES),
        crisis_scenarios=scenario_configs,
        ablation_mode="unsupported_without_isolated_optimizer_experiment_mode",
        deterministic_inputs=True,
    )
    response = EvaluationRunResponse(
        run_id=str(uuid4()),
        dataset_id=dataset_id,
        dataset_seed=metadata.random_seed,
        generator_version=metadata.generator_version,
        as_of_date=metadata.as_of_date,
        source_snapshot_hash=source_hash,
        executed_at=executed_at,
        is_synthetic=metadata.is_synthetic,
        forecasting_evaluated_series=forecasting.evaluated_series_count,
        forecasting_insufficient_series=forecasting.insufficient_data_series_count,
        optimizer_solver_status=optimization.solver_status,
        crisis_scenario_count=sum(
            scenario.status == "completed" for scenario in crisis.scenarios
        ),
        configuration=configuration,
        forecasting=forecasting,
        optimization=optimization,
        ablation=ablation,
        crisis=crisis,
    )
    session.add(
        EvaluationRun(
            id=response.run_id,
            dataset_id=dataset_id,
            dataset_seed=metadata.random_seed,
            generator_version=metadata.generator_version,
            as_of_date=metadata.as_of_date,
            source_snapshot_hash=source_hash,
            configuration_json=configuration.model_dump_json(),
            result_json=response.model_dump_json(),
            executed_at=executed_at,
        )
    )
    try:
        session.commit()
    except Exception:
        session.rollback()
        raise
    return response


def list_evaluation_runs(
    session: Session,
    dataset_id: str,
    limit: int = 50,
) -> EvaluationRunListResponse:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    records = session.scalars(
        select(EvaluationRun)
        .where(EvaluationRun.dataset_id == dataset_id)
        .order_by(EvaluationRun.executed_at.desc(), EvaluationRun.id)
        .limit(limit)
    ).all()
    summaries = [
        _summary(EvaluationRunResponse.model_validate_json(item.result_json))
        for item in records
    ]
    return EvaluationRunListResponse(
        dataset_id=dataset_id,
        is_synthetic=metadata.is_synthetic,
        runs=summaries,
    )


def get_evaluation_run(
    session: Session,
    run_id: str,
) -> EvaluationRunResponse:
    record = session.get(EvaluationRun, run_id)
    if record is None:
        raise LookupError(f"Unknown evaluation run ID: {run_id}")
    return EvaluationRunResponse.model_validate_json(record.result_json)


def get_forecasting_comparison(
    session: Session,
    run_id: str,
) -> ForecastingComparisonResponse:
    response = get_evaluation_run(session, run_id)
    return ForecastingComparisonResponse(
        run_id=run_id,
        dataset_id=response.dataset_id,
        forecasting=response.forecasting,
    )


def get_optimization_comparison(
    session: Session,
    run_id: str,
) -> OptimizationComparisonResponse:
    response = get_evaluation_run(session, run_id)
    return OptimizationComparisonResponse(
        run_id=run_id,
        dataset_id=response.dataset_id,
        optimization=response.optimization,
    )


def get_ablation_results(
    session: Session,
    run_id: str,
) -> AblationResultsResponse:
    response = get_evaluation_run(session, run_id)
    return AblationResultsResponse(
        run_id=run_id,
        dataset_id=response.dataset_id,
        ablation=response.ablation,
    )


def get_crisis_benchmark(
    session: Session,
    run_id: str,
) -> CrisisBenchmarkResponse:
    response = get_evaluation_run(session, run_id)
    return CrisisBenchmarkResponse(
        run_id=run_id,
        dataset_id=response.dataset_id,
        crisis=response.crisis,
    )

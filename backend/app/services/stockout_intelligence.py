from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
import math
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import DEFAULT_RISK_THRESHOLDS, RiskThresholdConfig
from app.models import (
    DailyConsumption,
    DatasetMetadata,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
)
from app.schemas.forecasting import (
    DataSufficiency,
    DailyForecastPoint,
    EvaluationResponse,
    ForecastCollectionResponse,
    ForecastRecord,
    MetricsResponse,
    MethodEvaluationResponse,
    RiskFactorsResponse,
    RiskLevel,
    StockoutRiskCollectionResponse,
    StockoutRiskDetailResponse,
    StockoutRiskRecord,
)
from app.services.forecasting import (
    MINIMUM_HISTORY,
    DEFAULT_MOVING_WINDOW,
    ForecastEvaluation,
    ForecastMethod,
    ForecastMetrics,
    evaluate_forecast_methods,
    forecast_with_method,
)
from app.services.point_in_time import (
    PointInTimeBatch,
    PointInTimeOrder,
    PointInTimeSnapshot,
    build_point_in_time_snapshot,
)

FORECAST_LIMITATIONS = [
    "Forecasts use synthetic, requested-demand history and are not clinically or operationally validated.",
    "Only 90 days of history are available; seasonal patterns and rare disruptions are not modeled.",
    "Purchase orders are reported separately; forecast demand itself does not include replenishment.",
]
STOCKOUT_LIMITATIONS = [
    "Expired and reserved inventory is excluded; the schema has no separate unavailable-stock state.",
    "Current risk excludes open inbound; projected risk includes only open orders expected on or after the as-of date.",
    "Overdue open orders are reported separately and are not assumed to arrive immediately.",
    "Beyond the 14-day forecast, the stockout-date estimate continues at the mean forecast demand.",
    "Risk thresholds are demonstration heuristics, not clinically validated thresholds.",
]
FORECAST_HORIZONS = (7, 14)
_EPSILON = 1e-9


@dataclass(frozen=True)
class _History:
    dates: tuple[date, ...]
    requested: tuple[int, ...]


@dataclass(frozen=True)
class _Inventory:
    usable: int
    unexpired_on_hand: int
    reserved_excluded: int
    expired_excluded: int


def _metrics_response(metrics: ForecastMetrics | None) -> MetricsResponse | None:
    if metrics is None:
        return None
    return MetricsResponse(
        mae=metrics.mae,
        rmse=metrics.rmse,
        wape=metrics.wape,
        wape_defined=metrics.wape_defined,
    )


def _evaluation_response(
    evaluation: ForecastEvaluation | None, history_dates: Sequence[date]
) -> EvaluationResponse | None:
    if evaluation is None:
        return None
    return EvaluationResponse(
        methods=[
            MethodEvaluationResponse(
                forecast_method=result.method.value,
                metrics=MetricsResponse(
                    mae=result.metrics.mae,
                    rmse=result.metrics.rmse,
                    wape=result.metrics.wape,
                    wape_defined=result.metrics.wape_defined,
                ),
            )
            for result in evaluation.methods
        ],
        selection_validation_methods=[
            MethodEvaluationResponse(
                forecast_method=result.method.value,
                metrics=MetricsResponse(
                    mae=result.metrics.mae,
                    rmse=result.metrics.rmse,
                    wape=result.metrics.wape,
                    wape_defined=result.metrics.wape_defined,
                ),
            )
            for result in evaluation.validation_methods
        ],
        train_observations=evaluation.train_observations,
        test_observations=evaluation.test_observations,
        validation_train_observations=evaluation.validation_train_observations,
        validation_observations=evaluation.validation_observations,
        train_end_date=history_dates[evaluation.train_end_index],
        test_start_date=history_dates[evaluation.test_start_index],
        test_end_date=history_dates[-1],
        validation_train_end_date=history_dates[evaluation.validation_train_end_index],
        validation_start_date=history_dates[evaluation.validation_start_index],
        validation_end_date=history_dates[evaluation.test_start_index - 1],
    )


def _build_forecast(
    facility: Facility,
    medicine: Medicine,
    history: _History,
    as_of_date: date,
    horizon: int,
) -> ForecastRecord:
    values = history.requested
    history_count = len(values)
    historical_average = sum(values) / history_count if history_count else 0.0
    if history_count < MINIMUM_HISTORY:
        return ForecastRecord(
            facility_id=facility.id,
            facility_name=facility.name,
            medicine_id=medicine.id,
            medicine_name=medicine.name,
            quantity_unit=medicine.quantity_unit,
            forecast_method=None,
            forecast_generation_date=as_of_date,
            forecast_horizon_days=0,
            predicted_daily_demand=[],
            predicted_demand_next_7_days=None,
            predicted_demand_next_14_days=None,
            historical_average_daily_demand=historical_average,
            evaluation_metrics=None,
            method_comparison=[],
            evaluation=None,
            data_sufficiency_status=DataSufficiency.INSUFFICIENT,
            historical_observations=history_count,
            limitations=[
                f"At least {MINIMUM_HISTORY} daily observations are required; "
                f"only {history_count} are available."
            ],
        )

    evaluation = evaluate_forecast_methods(values)
    selected_method = (
        evaluation.selected_method if evaluation is not None else ForecastMethod.MOVING_AVERAGE
    )
    predictions_14 = forecast_with_method(
        values, 14, selected_method, DEFAULT_MOVING_WINDOW
    )
    points = [
        DailyForecastPoint(
            forecast_date=as_of_date + timedelta(days=lead_day),
            predicted_demand=round(predictions_14[lead_day - 1], 4),
        )
        for lead_day in range(1, horizon + 1)
    ]
    return ForecastRecord(
        facility_id=facility.id,
        facility_name=facility.name,
        medicine_id=medicine.id,
        medicine_name=medicine.name,
        quantity_unit=medicine.quantity_unit,
        forecast_method=selected_method.value,
        forecast_generation_date=as_of_date,
        forecast_horizon_days=horizon,
        predicted_daily_demand=points,
        predicted_demand_next_7_days=round(sum(predictions_14[:7]), 4),
        predicted_demand_next_14_days=round(sum(predictions_14), 4),
        historical_average_daily_demand=round(historical_average, 4),
        evaluation_metrics=(
            _metrics_response(next(
                result.metrics
                for result in evaluation.methods
                if result.method == selected_method
            ))
            if evaluation is not None
            else None
        ),
        method_comparison=(
            [
                MethodEvaluationResponse(
                    forecast_method=result.method.value,
                    metrics=MetricsResponse(
                        mae=result.metrics.mae,
                        rmse=result.metrics.rmse,
                        wape=result.metrics.wape,
                        wape_defined=result.metrics.wape_defined,
                    ),
                )
                for result in evaluation.methods
            ]
            if evaluation is not None
            else []
        ),
        evaluation=_evaluation_response(evaluation, history.dates),
        data_sufficiency_status=DataSufficiency.SUFFICIENT,
        historical_observations=history_count,
        limitations=(
            list(FORECAST_LIMITATIONS)
            if history_count == 90
            else [
                FORECAST_LIMITATIONS[0],
                f"Only {history_count} daily observations are available; "
                "seasonal patterns and rare disruptions are not modeled.",
                FORECAST_LIMITATIONS[2],
            ]
        ),
    )


def _recent_trend(values: Sequence[int]) -> tuple[str, float | None]:
    if len(values) < 14:
        return "insufficient_history", None
    previous = sum(values[-14:-7]) / 7
    recent = sum(values[-7:]) / 7
    if previous <= _EPSILON:
        if recent <= _EPSILON:
            return "stable", 0.0
        return "increasing", None
    change_percent = (recent - previous) / previous * 100
    if change_percent > 10:
        direction = "increasing"
    elif change_percent < -10:
        direction = "decreasing"
    else:
        direction = "stable"
    return direction, round(change_percent, 2)


def _get_inventory(
    batches: Sequence[InventoryBatch | PointInTimeBatch],
    medicine_id: str,
    as_of_date: date,
) -> _Inventory:
    eligible = [
        batch
        for batch in batches
        if batch.medicine_id == medicine_id and batch.expires_on >= as_of_date
    ]
    expired = [
        batch
        for batch in batches
        if batch.medicine_id == medicine_id and batch.expires_on < as_of_date
    ]
    eligible_on_hand = sum(batch.quantity_on_hand for batch in eligible)
    reserved = sum(batch.quantity_reserved for batch in eligible)
    return _Inventory(
        usable=max(0, eligible_on_hand - reserved),
        unexpired_on_hand=eligible_on_hand,
        reserved_excluded=reserved,
        expired_excluded=sum(batch.quantity_on_hand for batch in expired),
    )


def _classify_risk(
    usable: int,
    days_of_stock: float | None,
    sufficient: bool,
    thresholds: RiskThresholdConfig = DEFAULT_RISK_THRESHOLDS,
) -> RiskLevel:
    if usable <= 0:
        return RiskLevel.CRITICAL
    if not sufficient:
        return RiskLevel.INSUFFICIENT_DATA
    if days_of_stock is None:
        return RiskLevel.LOW
    if days_of_stock <= thresholds.critical_max_days:
        return RiskLevel.CRITICAL
    if days_of_stock <= thresholds.high_max_days:
        return RiskLevel.HIGH
    if days_of_stock <= thresholds.medium_max_days:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def _stockout_projection(
    usable: int,
    daily_predictions: Sequence[float],
    as_of_date: date,
    average_daily_demand: float,
) -> tuple[date | None, float]:
    if usable <= 0:
        return as_of_date, sum(daily_predictions)

    remaining = float(usable)
    unmet = 0.0
    stockout_date = None
    for offset, demand in enumerate(daily_predictions, start=1):
        current_date = as_of_date + timedelta(days=offset)
        fulfilled = min(remaining, demand)
        unmet += demand - fulfilled
        remaining -= fulfilled
        if stockout_date is None and demand - fulfilled > _EPSILON:
            stockout_date = current_date

    if stockout_date is None and remaining <= _EPSILON and average_daily_demand > _EPSILON:
        stockout_date = as_of_date + timedelta(days=len(daily_predictions) + 1)
    elif stockout_date is None and remaining > _EPSILON and average_daily_demand > _EPSILON:
        days_until_unmet = math.floor(remaining / average_daily_demand) + 1
        stockout_date = as_of_date + timedelta(
            days=len(daily_predictions) + days_until_unmet
        )
    return stockout_date, round(unmet, 4)


def _make_risk_record(
    forecast: ForecastRecord,
    history: _History,
    inventory: _Inventory,
    orders: Sequence[PurchaseOrder | PointInTimeOrder],
    batches: Sequence[InventoryBatch | PointInTimeBatch],
    as_of_date: date,
    thresholds: RiskThresholdConfig,
) -> StockoutRiskRecord:
    sufficient = forecast.data_sufficiency_status == DataSufficiency.SUFFICIENT
    predictions = [point.predicted_demand for point in forecast.predicted_daily_demand]
    next_7 = forecast.predicted_demand_next_7_days
    next_14 = forecast.predicted_demand_next_14_days
    if not sufficient:
        predictions = []
        average_daily_demand = 0.0
        days_of_stock = None
        stockout_date = as_of_date if inventory.usable <= 0 else None
        unmet_demand = None
    else:
        average_daily_demand = (
            sum(predictions) / len(predictions) if predictions else 0.0
        )
        days_of_stock = (
            inventory.usable / average_daily_demand
            if average_daily_demand > _EPSILON
            else None
        )
        stockout_date, unmet_demand = _stockout_projection(
            inventory.usable,
            predictions,
            as_of_date,
            average_daily_demand,
        )
    recent_rows = history.requested[-14:]
    recent_average = sum(recent_rows) / len(recent_rows) if recent_rows else 0.0
    safeguard_applied = (
        sufficient
        and average_daily_demand <= _EPSILON
        and recent_average > _EPSILON
    )
    if safeguard_applied:
        protected_predictions = [recent_average] * len(predictions)
        protected_average = recent_average
        protected_7 = round(recent_average * 7, 4)
        protected_14 = round(recent_average * 14, 4)
    else:
        protected_predictions = predictions
        protected_average = average_daily_demand
        protected_7 = next_7
        protected_14 = next_14

    received_by_order: dict[str, int] = defaultdict(int)
    for batch in batches:
        if batch.purchase_order_id is not None:
            received_by_order[batch.purchase_order_id] += batch.quantity_received
    confirmed_orders: list[tuple[PurchaseOrder, int]] = []
    overdue_quantity = 0
    for order in orders:
        outstanding = max(
            0, order.quantity_ordered - received_by_order[order.id]
        )
        if order.status != "open" or outstanding <= 0:
            continue
        if order.expected_on < as_of_date:
            overdue_quantity += outstanding
        else:
            confirmed_orders.append((order, outstanding))

    confirmed_inbound_7 = sum(
        outstanding
        for order, outstanding in confirmed_orders
        if order.expected_on <= as_of_date + timedelta(days=7)
    )
    confirmed_inbound_14 = sum(
        outstanding
        for order, outstanding in confirmed_orders
        if order.expected_on <= as_of_date + timedelta(days=14)
    )
    confirmed_total = sum(outstanding for _, outstanding in confirmed_orders)

    inbound_by_day: dict[int, int] = defaultdict(int)
    for order, outstanding in confirmed_orders:
        lead = (order.expected_on - as_of_date).days
        if 0 <= lead <= 14:
            inbound_by_day[lead] += outstanding
    projected_predictions = protected_predictions[:14]
    projected_remaining = float(inventory.usable)
    projected_unmet = 0.0
    projected_stockout_date = None
    for offset in range(1, 15):
        projected_remaining += inbound_by_day[offset]
        demand = projected_predictions[offset - 1] if offset <= len(projected_predictions) else protected_average
        fulfilled = min(projected_remaining, demand)
        projected_unmet += max(0.0, demand - fulfilled)
        projected_remaining -= fulfilled
        if projected_stockout_date is None and demand - fulfilled > _EPSILON:
            projected_stockout_date = as_of_date + timedelta(days=offset)
    if projected_stockout_date is None and projected_remaining <= _EPSILON and protected_average > _EPSILON:
        projected_stockout_date = as_of_date + timedelta(days=15)
    elif projected_stockout_date is None and projected_remaining > _EPSILON and protected_average > _EPSILON:
        projected_stockout_date = as_of_date + timedelta(
            days=14 + max(1, math.floor(projected_remaining / protected_average) + 1)
        )
    if projected_stockout_date is not None:
        projected_days = float((projected_stockout_date - as_of_date).days)
    elif protected_average > _EPSILON:
        projected_days = 14.0 + projected_remaining / protected_average
    else:
        projected_days = None
    projected_risk = _classify_risk(
        int(inventory.usable + confirmed_total),
        projected_days,
        sufficient,
        thresholds,
    )

    risk = _classify_risk(inventory.usable, days_of_stock, sufficient, thresholds)
    trend, trend_change = _recent_trend(history.requested)
    if risk == RiskLevel.INSUFFICIENT_DATA:
        explanation = (
            f"{forecast.facility_name} has insufficient demand history to reliably classify "
            f"stockout risk for {forecast.medicine_name}: {inventory.usable} "
            f"{forecast.quantity_unit} of usable stock and {len(history.requested)} daily "
            f"observations are available."
        )
    elif inventory.usable <= 0:
        explanation = (
            f"{forecast.facility_name} is at critical risk of a shortage of "
            f"{forecast.medicine_name} because usable inventory is zero "
            f"{forecast.quantity_unit}. The estimated immediate stockout date is "
            f"{as_of_date.isoformat()}."
        )
    elif days_of_stock is None:
        explanation = (
            f"{forecast.facility_name} is at low modeled stockout risk for "
            f"{forecast.medicine_name}: usable inventory is {inventory.usable} "
            f"{forecast.quantity_unit} and predicted demand is zero over the forecast horizon."
        )
    else:
        days_away = max(0, (stockout_date - as_of_date).days) if stockout_date else None
        when = (
            f"approximately {days_away} days away ({stockout_date.isoformat()})"
            if stockout_date is not None
            else "not reached in the projection"
        )
        explanation = (
            f"{forecast.facility_name} is at {risk.value} risk of a shortage of "
            f"{forecast.medicine_name} because usable inventory is {inventory.usable} "
            f"{forecast.quantity_unit} and predicted average daily demand is "
            f"{average_daily_demand:.2f} {forecast.quantity_unit}/day. Estimated stockout "
            f"is {when}."
        )

    limitations = list(forecast.limitations)
    if sufficient:
        limitations.extend(STOCKOUT_LIMITATIONS)
    return StockoutRiskRecord(
        facility_id=forecast.facility_id,
        facility_name=forecast.facility_name,
        medicine_id=forecast.medicine_id,
        medicine_name=forecast.medicine_name,
        quantity_unit=forecast.quantity_unit,
        forecast_method=forecast.forecast_method,
        risk_level=risk,
        data_sufficiency_status=forecast.data_sufficiency_status,
        usable_stock=inventory.usable,
        average_predicted_daily_demand=round(average_daily_demand, 4),
        estimated_days_of_stock=round(days_of_stock, 4) if days_of_stock is not None else None,
        estimated_stockout_date=stockout_date,
        predicted_demand_next_7_days=next_7,
        predicted_demand_next_14_days=next_14,
        expected_unmet_demand_over_forecast_horizon=unmet_demand,
        projected_risk_level_after_confirmed_inbound=projected_risk,
        projected_stockout_date_after_confirmed_inbound=projected_stockout_date,
        projected_unmet_demand_after_confirmed_inbound=round(projected_unmet, 4),
        confirmed_inbound_quantity=confirmed_total,
        incoming_quantity_within_7_days=confirmed_inbound_7,
        incoming_quantity_within_14_days=confirmed_inbound_14,
        overdue_open_order_quantity=overdue_quantity,
        recent_demand_safeguard_applied=safeguard_applied,
        forecast_horizon_days=forecast.forecast_horizon_days,
        risk_explanation=explanation,
        contributing_factors=RiskFactorsResponse(
            usable_inventory=inventory.usable,
            unexpired_on_hand_inventory=inventory.unexpired_on_hand,
            reserved_inventory_excluded=inventory.reserved_excluded,
            expired_inventory_excluded=inventory.expired_excluded,
            recent_consumption_trend=trend,
            recent_consumption_trend_change_percent=trend_change,
            average_predicted_daily_demand=round(average_daily_demand, 4),
            predicted_demand_next_7_days=next_7,
            predicted_demand_next_14_days=next_14,
            recent_demand_safeguard_applied=safeguard_applied,
            historical_observations=len(history.requested),
        ),
        evaluation_metrics=forecast.evaluation_metrics,
        limitations=limitations,
    )


def _validate_filters(
    session: Session,
    dataset_id: str,
    facility_id: str | None,
    medicine_id: str | None,
) -> None:
    if facility_id is not None:
        facility = session.get(Facility, facility_id)
        if facility is None or facility.dataset_id != dataset_id:
            raise LookupError(f"Unknown facility ID: {facility_id}")
    if medicine_id is not None:
        medicine = session.get(Medicine, medicine_id)
        if medicine is None or medicine.dataset_id != dataset_id:
            raise LookupError(f"Unknown medicine ID: {medicine_id}")


def _load_analytics(
    session: Session,
    dataset_id: str,
    facility_id: str | None,
    medicine_id: str | None,
    horizon: int,
    thresholds: RiskThresholdConfig,
    as_of_date: date | None = None,
    point_in_time_snapshot: PointInTimeSnapshot | None = None,
) -> tuple[DatasetMetadata, list[ForecastRecord], list[StockoutRiskRecord]]:
    if point_in_time_snapshot is not None:
        if (
            as_of_date is None
            or point_in_time_snapshot.dataset_id != dataset_id
            or point_in_time_snapshot.cutoff_date != as_of_date
        ):
            raise ValueError(
                "A point-in-time snapshot must match the requested dataset and cutoff"
            )
        snapshot = point_in_time_snapshot
    elif as_of_date is not None:
        snapshot = build_point_in_time_snapshot(session, dataset_id, as_of_date)
    else:
        snapshot = None

    metadata = snapshot.metadata if snapshot is not None else session.get(
        DatasetMetadata, dataset_id
    )
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    if snapshot is None:
        _validate_filters(session, dataset_id, facility_id, medicine_id)
    else:
        facility_ids = {item.id for item in snapshot.facilities}
        medicine_ids = {item.id for item in snapshot.medicines}
        if facility_id is not None and facility_id not in facility_ids:
            raise LookupError(f"Unknown facility ID: {facility_id}")
        if medicine_id is not None and medicine_id not in medicine_ids:
            raise LookupError(f"Unknown medicine ID: {medicine_id}")

    if snapshot is not None:
        facilities = [
            item
            for item in snapshot.facilities
            if facility_id is None or item.id == facility_id
        ]
        medicines = [
            item
            for item in snapshot.medicines
            if medicine_id is None or item.id == medicine_id
        ]
    else:
        facilities_query = select(Facility).where(Facility.dataset_id == dataset_id)
        medicines_query = select(Medicine).where(Medicine.dataset_id == dataset_id)
        if facility_id is not None:
            facilities_query = facilities_query.where(Facility.id == facility_id)
        if medicine_id is not None:
            medicines_query = medicines_query.where(Medicine.id == medicine_id)
        facilities = session.scalars(facilities_query.order_by(Facility.id)).all()
        medicines = session.scalars(medicines_query.order_by(Medicine.id)).all()
    facility_ids = [facility.id for facility in facilities]
    medicine_ids = [medicine.id for medicine in medicines]
    if snapshot is not None:
        consumption_rows = (
            row
            for row in snapshot.demand_rows
            if row.facility_id in facility_ids and row.medicine_id in medicine_ids
        )
    else:
        consumption_rows = session.scalars(
            select(DailyConsumption)
            .where(
                DailyConsumption.dataset_id == dataset_id,
                DailyConsumption.facility_id.in_(facility_ids),
                DailyConsumption.medicine_id.in_(medicine_ids),
            )
            .order_by(
                DailyConsumption.facility_id,
                DailyConsumption.medicine_id,
                DailyConsumption.consumption_date,
            )
        ).all()
    histories: dict[tuple[str, str], list[DailyConsumption]] = defaultdict(list)
    for row in consumption_rows:
        histories[(row.facility_id, row.medicine_id)].append(row)

    if snapshot is not None:
        batches = [
            batch
            for batch in snapshot.batches
            if batch.facility_id in facility_ids and batch.medicine_id in medicine_ids
        ]
    else:
        batch_query = select(InventoryBatch).where(
            InventoryBatch.dataset_id == dataset_id,
            InventoryBatch.facility_id.in_(facility_ids),
            InventoryBatch.medicine_id.in_(medicine_ids),
        )
        batches = session.scalars(batch_query).all()
    batches_by_pair: dict[
        tuple[str, str], list[InventoryBatch | PointInTimeBatch]
    ] = defaultdict(list)
    for batch in batches:
        batches_by_pair[(batch.facility_id, batch.medicine_id)].append(batch)
    if snapshot is not None:
        orders = [
            order
            for order in snapshot.orders
            if order.facility_id in facility_ids and order.medicine_id in medicine_ids
        ]
    else:
        orders = session.scalars(
            select(PurchaseOrder).where(
                PurchaseOrder.dataset_id == dataset_id,
                PurchaseOrder.facility_id.in_(facility_ids),
                PurchaseOrder.medicine_id.in_(medicine_ids),
            )
        ).all()
    orders_by_pair: dict[
        tuple[str, str], list[PurchaseOrder | PointInTimeOrder]
    ] = defaultdict(list)
    for order in orders:
        orders_by_pair[(order.facility_id, order.medicine_id)].append(order)

    effective_as_of_date = as_of_date or metadata.as_of_date
    forecast_records = []
    risk_records = []
    for facility in facilities:
        for medicine in medicines:
            rows = histories[(facility.id, medicine.id)]
            history = _History(
                dates=tuple(row.consumption_date for row in rows),
                requested=tuple(row.quantity_requested for row in rows),
            )
            forecast = _build_forecast(
                facility, medicine, history, effective_as_of_date, horizon
            )
            inventory = _get_inventory(
                batches_by_pair[(facility.id, medicine.id)],
                medicine.id,
                effective_as_of_date,
            )
            forecast_records.append(forecast)
            risk_records.append(
                _make_risk_record(
                    forecast,
                    history,
                    inventory,
                    orders_by_pair[(facility.id, medicine.id)],
                    batches_by_pair[(facility.id, medicine.id)],
                    effective_as_of_date,
                    thresholds,
                )
            )
    return metadata, forecast_records, risk_records


def get_forecasts(
    session: Session,
    dataset_id: str,
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    risk_level: RiskLevel | None = None,
    horizon: int = 14,
    thresholds: RiskThresholdConfig = DEFAULT_RISK_THRESHOLDS,
    as_of_date: date | None = None,
    point_in_time_snapshot: PointInTimeSnapshot | None = None,
) -> ForecastCollectionResponse:
    if horizon not in FORECAST_HORIZONS:
        raise ValueError("horizon must be either 7 or 14")
    metadata, forecasts, risks = _load_analytics(
        session,
        dataset_id,
        facility_id,
        medicine_id,
        14,
        thresholds,
        as_of_date,
        point_in_time_snapshot,
    )
    if risk_level is not None:
        allowed = {
            (risk.facility_id, risk.medicine_id)
            for risk in risks
            if risk.risk_level == risk_level
        }
        forecasts = [
            forecast
            for forecast in forecasts
            if (forecast.facility_id, forecast.medicine_id) in allowed
        ]
    if horizon == 7:
        forecasts = [
            forecast.model_copy(
                update={
                    "forecast_horizon_days": 7,
                    "predicted_daily_demand": forecast.predicted_daily_demand[:7],
                }
            )
            for forecast in forecasts
        ]
    return ForecastCollectionResponse(
        dataset_id=metadata.dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=as_of_date or metadata.as_of_date,
        horizon_days=horizon,
        forecasts=forecasts,
    )


def get_stockout_risks(
    session: Session,
    dataset_id: str,
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    risk_level: RiskLevel | None = None,
    thresholds: RiskThresholdConfig = DEFAULT_RISK_THRESHOLDS,
    as_of_date: date | None = None,
    point_in_time_snapshot: PointInTimeSnapshot | None = None,
) -> StockoutRiskCollectionResponse:
    metadata, _, risks = _load_analytics(
        session,
        dataset_id,
        facility_id,
        medicine_id,
        14,
        thresholds,
        as_of_date,
        point_in_time_snapshot,
    )
    if risk_level is not None:
        risks = [risk for risk in risks if risk.risk_level == risk_level]
    return StockoutRiskCollectionResponse(
        dataset_id=metadata.dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=as_of_date or metadata.as_of_date,
        risks=risks,
    )


def get_stockout_risk(
    session: Session,
    dataset_id: str,
    facility_id: str,
    medicine_id: str,
    thresholds: RiskThresholdConfig = DEFAULT_RISK_THRESHOLDS,
    *,
    as_of_date: date | None = None,
    point_in_time_snapshot: PointInTimeSnapshot | None = None,
) -> StockoutRiskDetailResponse:
    metadata, _, risks = _load_analytics(
        session,
        dataset_id,
        facility_id,
        medicine_id,
        14,
        thresholds,
        as_of_date,
        point_in_time_snapshot,
    )
    if not risks:
        raise LookupError(
            f"No stockout risk record for facility {facility_id} and medicine {medicine_id}"
        )
    return StockoutRiskDetailResponse(
        **risks[0].model_dump(),
        dataset_id=metadata.dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=as_of_date or metadata.as_of_date,
    )

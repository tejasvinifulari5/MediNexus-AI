from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Sequence


MINIMUM_HISTORY = 28
DEFAULT_MOVING_WINDOW = 7
DEFAULT_EVALUATION_HORIZON = 14
DEFAULT_ROLLING_ORIGIN_HORIZON = DEFAULT_EVALUATION_HORIZON
DEFAULT_ROLLING_ORIGIN_STEP = DEFAULT_ROLLING_ORIGIN_HORIZON
MINIMUM_ROLLING_ORIGINS = 2
TREND_CAP_PER_SEVEN_DAYS = 0.25
_EPSILON = 1e-9


class ForecastMethod(str, Enum):
    NAIVE = "naive"
    MOVING_AVERAGE = "moving_average"
    TREND_ADJUSTED_MOVING_AVERAGE = "trend_adjusted_moving_average"


@dataclass(frozen=True)
class ForecastMetrics:
    mae: float
    rmse: float
    wape: float | None
    wape_defined: bool


@dataclass(frozen=True)
class MethodEvaluation:
    method: ForecastMethod
    metrics: ForecastMetrics


@dataclass(frozen=True)
class ForecastEvaluation:
    methods: tuple[MethodEvaluation, ...]
    selected_method: ForecastMethod
    train_observations: int
    test_observations: int
    train_end_index: int
    test_start_index: int
    validation_methods: tuple[MethodEvaluation, ...]
    validation_train_observations: int
    validation_observations: int
    validation_train_end_index: int
    validation_start_index: int


@dataclass(frozen=True)
class RollingOriginMethodEvaluation:
    method: ForecastMethod
    metrics: ForecastMetrics
    mae_difference_vs_sma7: float
    rmse_difference_vs_sma7: float


@dataclass(frozen=True)
class RollingOriginEvaluation:
    methods: tuple[RollingOriginMethodEvaluation, ...]
    origin_count: int
    test_observations: int
    first_test_start_index: int
    last_test_end_index: int


def _validate_series(values: Sequence[float]) -> list[float]:
    result = [float(value) for value in values]
    if any(not math.isfinite(value) or value < 0 for value in result):
        raise ValueError("Demand observations must be finite and nonnegative")
    return result


def naive_forecast(history: Sequence[float], horizon: int) -> list[float]:
    values = _validate_series(history)
    if not values:
        raise ValueError("At least one observation is required")
    if horizon < 1:
        raise ValueError("horizon must be positive")
    return [values[-1]] * horizon


def moving_average_forecast(
    history: Sequence[float], horizon: int, window: int = DEFAULT_MOVING_WINDOW
) -> list[float]:
    values = _validate_series(history)
    if not values:
        raise ValueError("At least one observation is required")
    if horizon < 1:
        raise ValueError("horizon must be positive")
    if window < 1:
        raise ValueError("window must be positive")
    recent = values[-window:]
    average = sum(recent) / len(recent)
    return [average] * horizon


def _linear_slope(values: Sequence[float]) -> float:
    count = len(values)
    if count < 2:
        return 0.0
    x_mean = (count - 1) / 2
    y_mean = sum(values) / count
    numerator = sum((index - x_mean) * (value - y_mean) for index, value in enumerate(values))
    denominator = sum((index - x_mean) ** 2 for index in range(count))
    return numerator / denominator if denominator else 0.0


def trend_adjusted_moving_average_forecast(
    history: Sequence[float],
    horizon: int,
    window: int = DEFAULT_MOVING_WINDOW,
    trend_cap_per_seven_days: float = TREND_CAP_PER_SEVEN_DAYS,
) -> list[float]:
    values = _validate_series(history)
    if not values:
        raise ValueError("At least one observation is required")
    if horizon < 1:
        raise ValueError("horizon must be positive")
    if window < 2:
        raise ValueError("window must be at least 2 for a trend estimate")
    if not math.isfinite(trend_cap_per_seven_days) or trend_cap_per_seven_days < 0:
        raise ValueError("trend cap must be finite and nonnegative")

    recent = values[-window:]
    average = sum(recent) / len(recent)
    slope = _linear_slope(recent)
    maximum_daily_change = average * trend_cap_per_seven_days / 7
    bounded_slope = min(max(slope, -maximum_daily_change), maximum_daily_change)
    return [
        max(0.0, average + bounded_slope * lead_day)
        for lead_day in range(1, horizon + 1)
    ]


def forecast_with_method(
    history: Sequence[float],
    horizon: int,
    method: ForecastMethod,
    window: int = DEFAULT_MOVING_WINDOW,
) -> list[float]:
    if method == ForecastMethod.NAIVE:
        return naive_forecast(history, horizon)
    if method == ForecastMethod.MOVING_AVERAGE:
        return moving_average_forecast(history, horizon, window)
    if method == ForecastMethod.TREND_ADJUSTED_MOVING_AVERAGE:
        return trend_adjusted_moving_average_forecast(history, horizon, window)
    raise ValueError(f"Unsupported forecast method: {method}")


def calculate_metrics(actual: Sequence[float], predicted: Sequence[float]) -> ForecastMetrics:
    actual_values = _validate_series(actual)
    predicted_values = [float(value) for value in predicted]
    if len(actual_values) != len(predicted_values) or not actual_values:
        raise ValueError("Actual and predicted values must have the same nonzero length")
    if any(not math.isfinite(value) for value in predicted_values):
        raise ValueError("Predictions must be finite")

    errors = [prediction - observation for observation, prediction in zip(actual_values, predicted_values)]
    mae = sum(abs(error) for error in errors) / len(errors)
    rmse = math.sqrt(sum(error * error for error in errors) / len(errors))
    denominator = sum(actual_values)
    wape_defined = denominator > _EPSILON
    wape = sum(abs(error) for error in errors) / denominator if wape_defined else None
    return ForecastMetrics(mae=mae, rmse=rmse, wape=wape, wape_defined=wape_defined)


def evaluate_forecast_methods(
    history: Sequence[float],
    *,
    horizon: int = DEFAULT_EVALUATION_HORIZON,
    window: int = DEFAULT_MOVING_WINDOW,
    minimum_training_observations: int = MINIMUM_HISTORY,
) -> ForecastEvaluation | None:
    """Evaluate one fixed-origin tail holdout without using its actual values for fitting."""
    values = _validate_series(history)
    if horizon < 1 or minimum_training_observations < 1:
        raise ValueError("horizon and minimum_training_observations must be positive")
    if len(values) < minimum_training_observations + 2 * horizon:
        return None

    test_start_index = len(values) - horizon
    validation_start_index = test_start_index - horizon
    validation_training = values[:validation_start_index]
    validation_actual = values[validation_start_index:test_start_index]
    test_training = values[:test_start_index]
    test_actual = values[test_start_index:]
    if len(validation_training) < minimum_training_observations:
        return None

    validation_evaluations = tuple(
        MethodEvaluation(
            method=method,
            metrics=calculate_metrics(
                validation_actual,
                forecast_with_method(
                    validation_training, horizon, method, window
                ),
            ),
        )
        for method in ForecastMethod
    )
    selected = min(
        validation_evaluations, key=lambda result: result.metrics.mae
    ).method
    test_evaluations = tuple(
        MethodEvaluation(
            method=method,
            metrics=calculate_metrics(
                test_actual,
                forecast_with_method(test_training, horizon, method, window),
            ),
        )
        for method in ForecastMethod
    )
    return ForecastEvaluation(
        methods=test_evaluations,
        selected_method=selected,
        train_observations=len(test_training),
        test_observations=len(test_actual),
        train_end_index=test_start_index - 1,
        test_start_index=test_start_index,
        validation_methods=validation_evaluations,
        validation_train_observations=len(validation_training),
        validation_observations=len(validation_actual),
        validation_train_end_index=validation_start_index - 1,
        validation_start_index=validation_start_index,
    )


def evaluate_forecast_methods_rolling_origin(
    history: Sequence[float],
    *,
    horizon: int = DEFAULT_EVALUATION_HORIZON,
    step: int = DEFAULT_EVALUATION_HORIZON,
    minimum_training_observations: int = MINIMUM_HISTORY,
    minimum_origins: int = 2,
    window: int = DEFAULT_MOVING_WINDOW,
) -> RollingOriginEvaluation | None:
    """Compare methods on expanding-origin future test windows."""
    values = _validate_series(history)
    if (
        horizon < 1
        or step < 1
        or minimum_training_observations < 1
        or minimum_origins < 1
    ):
        raise ValueError(
            "horizon, step, minimum_training_observations and minimum_origins "
            "must be positive"
        )

    origins = list(
        range(
            minimum_training_observations,
            len(values) - horizon + 1,
            step,
        )
    )
    if len(origins) < minimum_origins:
        return None

    actual_by_method: dict[ForecastMethod, list[float]] = {
        method: [] for method in ForecastMethod
    }
    predicted_by_method: dict[ForecastMethod, list[float]] = {
        method: [] for method in ForecastMethod
    }
    for origin in origins:
        actual = values[origin:origin + horizon]
        for method in ForecastMethod:
            predicted_by_method[method].extend(
                forecast_with_method(values[:origin], horizon, method, window)
            )
            actual_by_method[method].extend(actual)

    metrics_by_method = {
        method: calculate_metrics(
            actual_by_method[method], predicted_by_method[method]
        )
        for method in ForecastMethod
    }
    sma7_metrics = metrics_by_method[ForecastMethod.MOVING_AVERAGE]
    methods = tuple(
        RollingOriginMethodEvaluation(
            method=method,
            metrics=metrics_by_method[method],
            mae_difference_vs_sma7=(
                metrics_by_method[method].mae - sma7_metrics.mae
            ),
            rmse_difference_vs_sma7=(
                metrics_by_method[method].rmse - sma7_metrics.rmse
            ),
        )
        for method in ForecastMethod
    )
    return RollingOriginEvaluation(
        methods=methods,
        origin_count=len(origins),
        test_observations=len(origins) * horizon,
        first_test_start_index=origins[0],
        last_test_end_index=origins[-1] + horizon,
    )

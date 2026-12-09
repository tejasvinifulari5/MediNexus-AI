from datetime import date, timedelta
import math

import pytest

from app.schemas.forecasting import RiskLevel
from app.config import RiskThresholdConfig
from app.services.forecasting import (
    ForecastMethod,
    calculate_metrics,
    evaluate_forecast_methods,
    evaluate_forecast_methods_rolling_origin,
    moving_average_forecast,
    naive_forecast,
    trend_adjusted_moving_average_forecast,
)
from app.services.stockout_intelligence import (
    _classify_risk,
    _stockout_projection,
)


def test_naive_forecast_repeats_most_recent_observation():
    assert naive_forecast([2, 4, 3], 3) == [3.0, 3.0, 3.0]


def test_moving_average_uses_only_recent_window():
    assert moving_average_forecast([100, 1, 2, 3], 2, window=3) == [2.0, 2.0]


def test_trend_adjusted_moving_average_limits_extreme_slope():
    predictions = trend_adjusted_moving_average_forecast(
        [0, 0, 0, 0, 0, 0, 100], 14, window=7
    )
    average = 100 / 7
    assert predictions[0] == pytest.approx(average + average * 0.25 / 7)
    assert predictions[-1] == pytest.approx(average * 1.5)
    assert predictions[-1] <= average * 1.5


def test_zero_demand_methods_return_zero_and_wape_is_explicitly_undefined():
    assert naive_forecast([0, 0], 7) == [0.0] * 7
    assert moving_average_forecast([0] * 7, 7) == [0.0] * 7
    assert trend_adjusted_moving_average_forecast([0] * 7, 7) == [0.0] * 7
    metrics = calculate_metrics([0, 0], [1, 0])
    assert metrics.mae == pytest.approx(0.5)
    assert metrics.rmse == pytest.approx(math.sqrt(0.5))
    assert metrics.wape is None
    assert metrics.wape_defined is False


def test_insufficient_history_has_no_evaluation():
    assert evaluate_forecast_methods([1] * 27) is None
    assert evaluate_forecast_methods([1] * 34) is None


def test_evaluation_uses_a_chronological_tail_holdout(monkeypatch):
    import app.services.forecasting as forecasting

    calls = []
    original = forecasting.forecast_with_method

    def recording_forecast(training, horizon, method, window):
        calls.append((list(training), horizon, method))
        return original(training, horizon, method, window)

    monkeypatch.setattr(forecasting, "forecast_with_method", recording_forecast)
    observations = list(range(1, 71))
    evaluation = evaluate_forecast_methods(observations)

    assert evaluation is not None
    assert evaluation.validation_train_observations == 42
    assert evaluation.validation_observations == 14
    assert evaluation.train_observations == 56
    assert evaluation.test_observations == 14
    assert evaluation.train_end_index == 55
    assert evaluation.test_start_index == 56
    assert calls[0][0] == observations[:42]
    assert calls[1][0] == observations[:42]
    assert calls[2][0] == observations[:42]
    assert calls[3][0] == observations[:56]
    assert calls[4][0] == observations[:56]
    assert calls[5][0] == observations[:56]
    assert all(horizon == 14 for _, horizon, _ in calls)
    assert max(calls[0][0]) == 42
    assert min(observations[evaluation.test_start_index:]) == 57


def test_mae_rmse_and_wape_match_hand_calculated_values():
    metrics = calculate_metrics([1, 2], [2, 0])
    assert metrics.mae == pytest.approx(1.5)
    assert metrics.rmse == pytest.approx(math.sqrt(2.5))
    assert metrics.wape == pytest.approx(1.0)
    assert metrics.wape_defined is True


def test_rolling_origin_aggregates_chronological_test_windows_and_sma7_baseline(
    monkeypatch,
):
    import app.services.forecasting as forecasting

    observations = [float(value) for value in range(1, 57)]
    calls = []
    original = forecasting.forecast_with_method

    def recording_forecast(training, horizon, method, window):
        calls.append((list(training), horizon, method))
        return original(training, horizon, method, window)

    monkeypatch.setattr(forecasting, "forecast_with_method", recording_forecast)
    evaluation = evaluate_forecast_methods_rolling_origin(observations)

    assert evaluation is not None
    assert evaluation.origin_count == 2
    assert evaluation.test_observations == 28
    assert evaluation.first_test_start_index == 28
    assert evaluation.last_test_end_index == 56
    assert [len(training) for training, _, _ in calls] == [28] * 3 + [42] * 3
    assert all(
        training == observations[:len(training)]
        and horizon == 14
        for training, horizon, _ in calls
    )
    sma7 = next(
        item
        for item in evaluation.methods
        if item.method == ForecastMethod.MOVING_AVERAGE
    )
    assert sma7.mae_difference_vs_sma7 == 0
    assert sma7.rmse_difference_vs_sma7 == 0
    assert sma7.metrics.mae == pytest.approx(10.5)
    assert sma7.metrics.rmse == pytest.approx(math.sqrt(126.5))
    naive = next(
        item for item in evaluation.methods if item.method == ForecastMethod.NAIVE
    )
    assert naive.mae_difference_vs_sma7 == pytest.approx(-3.0)


@pytest.mark.parametrize("history_length", [27, 55])
def test_rolling_origin_reports_insufficient_history_without_metrics(history_length):
    assert evaluate_forecast_methods_rolling_origin(
        [1.0] * history_length
    ) is None


def test_rolling_origin_rejects_invalid_window_parameters():
    with pytest.raises(ValueError, match="must be positive"):
        evaluate_forecast_methods_rolling_origin([1.0] * 56, step=0)


@pytest.mark.parametrize(
    ("usable", "days", "expected"),
    [
        (0, None, RiskLevel.CRITICAL),
        (10, 2, RiskLevel.CRITICAL),
        (10, 3, RiskLevel.HIGH),
        (10, 5, RiskLevel.HIGH),
        (10, 6, RiskLevel.MEDIUM),
        (10, 10, RiskLevel.MEDIUM),
        (10, 10.01, RiskLevel.LOW),
        (10, None, RiskLevel.LOW),
    ],
)
def test_risk_category_thresholds(usable, days, expected):
    assert _classify_risk(usable, days, sufficient=True) == expected


def test_insufficient_history_is_an_explicit_risk_state():
    assert _classify_risk(10, None, sufficient=False) == RiskLevel.INSUFFICIENT_DATA
    assert _classify_risk(0, None, sufficient=False) == RiskLevel.CRITICAL


def test_risk_thresholds_can_be_configured():
    thresholds = RiskThresholdConfig(
        critical_max_days=1,
        high_max_days=3,
        medium_max_days=8,
    )
    assert _classify_risk(10, 1.5, sufficient=True, thresholds=thresholds) == RiskLevel.HIGH
    assert _classify_risk(10, 7, sufficient=True, thresholds=thresholds) == RiskLevel.MEDIUM


def test_stockout_projection_simulates_daily_depletion_and_unmet_demand():
    stockout_date, unmet = _stockout_projection(
        usable=5,
        daily_predictions=[2, 2, 2, 1],
        as_of_date=date(2026, 12, 1),
        average_daily_demand=2,
    )
    assert stockout_date == date(2026, 12, 4)
    assert unmet == pytest.approx(2)


def test_stockout_date_after_forecast_horizon_uses_daily_mean_tail():
    as_of = date(2026, 12, 1)
    stockout_date, unmet = _stockout_projection(
        usable=32,
        daily_predictions=[2] * 14,
        as_of_date=as_of,
        average_daily_demand=2,
    )
    assert stockout_date == as_of + timedelta(days=17)
    assert unmet == 0


def test_zero_demand_does_not_create_projected_stockout():
    stockout_date, unmet = _stockout_projection(
        usable=10,
        daily_predictions=[0] * 14,
        as_of_date=date(2026, 12, 1),
        average_daily_demand=0,
    )
    assert stockout_date is None
    assert unmet == 0


def test_evaluation_compares_every_candidate_method_to_naive():
    evaluation = evaluate_forecast_methods([4.0] * 56)
    assert evaluation is not None
    assert [item.method for item in evaluation.methods] == list(ForecastMethod)
    naive, moving, trend = (item.metrics for item in evaluation.methods)
    assert moving.mae == naive.mae == trend.mae == 0
    assert evaluation.selected_method == ForecastMethod.NAIVE

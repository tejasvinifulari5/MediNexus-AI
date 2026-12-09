from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from app.config import GeneratorConfig
from app.main import create_app
from app.models import (
    CrisisLabRun,
    DatasetMetadata,
    EvaluationRun,
    InventoryBatch,
    InventoryMovement,
    PurchaseOrder,
)
from app.services.evaluation import _forecasting_benchmark, run_evaluation_suite
from app.services.synthetic_data_generator import generate_dataset


_OPERATOR_TOKEN = "o" * 48
_SUPERVISOR_TOKEN = "s" * 48


@pytest.fixture(autouse=True)
def configured_local_operator_tokens(monkeypatch):
    monkeypatch.setenv("MEDINEXUS_OPERATOR_01_TOKEN", _OPERATOR_TOKEN)
    monkeypatch.setenv("MEDINEXUS_SUPERVISOR_01_TOKEN", _SUPERVISOR_TOKEN)


def _report(engine, historical_days: int = 90):
    return generate_dataset(
        engine,
        GeneratorConfig(
            seed=42,
            facility_count=3,
            medicine_count=3,
            supplier_count=2,
            historical_days=historical_days,
        ),
    )


def _rows(session: Session, model, dataset_id: str):
    return [
        tuple(getattr(row, column.key) for column in model.__table__.columns)
        for row in session.scalars(
            select(model)
            .where(model.dataset_id == dataset_id)
            .order_by(*model.__table__.primary_key.columns)
        )
    ]


def test_evaluation_is_repeatable_persisted_and_does_not_mutate_operational_rows(engine):
    report = _report(engine)
    with Session(engine) as session:
        before = {
            model.__tablename__: _rows(session, model, report.dataset_id)
            for model in (InventoryBatch, PurchaseOrder, InventoryMovement)
        }
        first = run_evaluation_suite(session, report.dataset_id)
        second = run_evaluation_suite(session, report.dataset_id)
        after = {
            model.__tablename__: _rows(session, model, report.dataset_id)
            for model in (InventoryBatch, PurchaseOrder, InventoryMovement)
        }
        run_count = session.scalar(
            select(func.count()).select_from(EvaluationRun).where(
                EvaluationRun.dataset_id == report.dataset_id
            )
        )

    assert before == after
    assert first.dataset_id == second.dataset_id == report.dataset_id
    assert first.dataset_seed == second.dataset_seed == 42
    assert first.generator_version == second.generator_version
    assert first.source_snapshot_hash == second.source_snapshot_hash
    assert first.forecasting == second.forecasting
    assert first.optimization.strategies == second.optimization.strategies
    assert first.crisis == second.crisis
    assert first.run_id != second.run_id
    assert run_count == 2
    assert first.is_synthetic is True
    assert first.forecasting.evaluated_series_count == 9
    assert first.forecasting.insufficient_data_series_count == 0
    assert first.configuration.deterministic_inputs is True
    assert len(first.crisis.scenarios) == 6
    assert session is not None


def test_forecast_holdout_windows_and_unit_groups_are_kept_separate(engine):
    report = _report(engine)
    with Session(engine) as session:
        result = run_evaluation_suite(session, report.dataset_id)

    assert result.forecasting.evaluated_series_count == 9
    assert {
        row.quantity_unit for row in result.forecasting.by_quantity_unit
    } == {"tablets", "capsules", "mL"}
    for series in result.forecasting.series:
        assert series.data_status == "evaluated"
        assert series.train_observations == 76
        assert series.validation_train_observations == 62
        assert series.validation_observations == 14
        assert series.test_observations == 14
        assert series.validation_end_date < series.test_start_date
        assert len(series.methods) == 3
        assert len({method.test_observations for method in series.methods}) == 1
    for unit_group in result.forecasting.by_quantity_unit:
        assert all(
            method.evaluated_series_count == unit_group.evaluated_series_count
            for method in unit_group.methods
        )


def test_rolling_origin_benchmark_uses_complete_synthetic_history(engine):
    report = _report(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        result = _forecasting_benchmark(session, report.dataset_id, metadata)

    rolling = result.rolling_origin
    assert rolling is not None
    assert rolling.history_observations == 90
    assert rolling.history_start_date == metadata.period_start
    assert rolling.history_end_date == metadata.as_of_date
    assert rolling.horizon_days == rolling.step_days == 14
    assert rolling.evaluated_series_count == 9
    assert rolling.insufficient_data_series_count == 0
    assert {group.origins_per_series for group in rolling.by_quantity_unit} == {4}
    for group in rolling.by_quantity_unit:
        assert group.evaluated_series_count == 3
        assert group.insufficient_data_series_count == 0
        assert all(method.test_observations == 168 for method in group.methods)
        sma7 = next(
            method
            for method in group.methods
            if method.forecast_method == "moving_average"
        )
        assert sma7.mae_difference_vs_sma7 == 0
        assert sma7.rmse_difference_vs_sma7 == 0


def test_short_history_is_reported_as_insufficient_not_scored(engine):
    report = _report(engine, historical_days=55)
    with Session(engine) as session:
        result = run_evaluation_suite(session, report.dataset_id)

    assert result.forecasting.evaluated_series_count == 0
    assert result.forecasting.insufficient_data_series_count == 9
    assert (
        result.forecasting.insufficient_data_reasons[
            "insufficient_chronological_history"
        ]
        == 9
    )
    assert all(not item.methods for item in result.forecasting.series)
    assert all(
        group.best_by_test_mae is None
        for group in result.forecasting.by_quantity_unit
    )
    rolling = result.forecasting.rolling_origin
    assert rolling is not None
    assert rolling.evaluated_series_count == 0
    assert rolling.insufficient_data_series_count == 9
    assert rolling.insufficient_data_reasons == {
        "insufficient_chronological_history": 9
    }
    assert all(
        method.metrics is None
        for group in rolling.by_quantity_unit
        for method in group.methods
    )


def test_ablation_variants_are_explicitly_unsupported_without_safe_toggles(engine):
    report = _report(engine)
    with Session(engine) as session:
        result = run_evaluation_suite(session, report.dataset_id)

    experiments = result.ablation.experiments
    assert experiments[0].status == "measured"
    assert experiments[0].constraints_disabled == []
    assert len(experiments) == 4
    for variant in experiments[1:]:
        assert variant.status == "unsupported"
        assert variant.is_counterfactual is True
        assert len(variant.constraints_disabled) == 1
        assert variant.by_medicine == []


def test_optimizer_solver_failure_is_reported_without_claiming_milp_success(
    engine,
    monkeypatch,
):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            seed=42,
            facility_count=10,
            medicine_count=11,
            supplier_count=2,
            historical_days=90,
        ),
    )
    import scipy.optimize

    def fail_solver(**_kwargs):
        raise RuntimeError("forced evaluation solver failure")

    monkeypatch.setattr(scipy.optimize, "milp", fail_solver)
    with Session(engine) as session:
        result = run_evaluation_suite(session, report.dataset_id)

    assert result.optimization.solver_status == "solver_failure"
    assert result.optimization.solver_message.endswith("RuntimeError.")
    global_result = next(
        item
        for item in result.optimization.strategies
        if item.strategy == "global_milp"
    )
    assert global_result.solver_status == "solver_failure"


def test_evaluation_api_persists_and_exposes_each_comparison(engine):
    report = _report(engine)
    client = TestClient(create_app(engine))
    created = client.post(
        "/api/v1/evaluations/runs",
        json={"dataset_id": report.dataset_id},
        headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
    )
    assert created.status_code == 200, created.text
    result = created.json()
    run_id = result["run_id"]

    listed = client.get(
        "/api/v1/evaluations/runs",
        params={"dataset_id": report.dataset_id},
        headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
    )
    detailed = client.get(
        f"/api/v1/evaluations/runs/{run_id}",
        headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
    )
    forecasts = client.get(
        f"/api/v1/evaluations/runs/{run_id}/forecasting",
        headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
    )
    optimization = client.get(
        f"/api/v1/evaluations/runs/{run_id}/optimization",
        headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
    )
    ablation = client.get(
        f"/api/v1/evaluations/runs/{run_id}/ablation",
        headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
    )
    crisis = client.get(
        f"/api/v1/evaluations/runs/{run_id}/crisis",
        headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
    )

    assert listed.status_code == 200
    assert listed.json()["runs"][0]["run_id"] == run_id
    assert detailed.status_code == 200
    assert detailed.json()["dataset_seed"] == 42
    assert forecasts.status_code == 200
    assert forecasts.json()["forecasting"]["evaluated_series_count"] == 9
    assert forecasts.json()["forecasting"]["rolling_origin"]["evaluated_series_count"] == 9
    assert forecasts.json()["forecasting"]["rolling_origin"]["by_quantity_unit"]
    assert detailed.json()["configuration"]["forecasting_rolling_origin_step_days"] == 14
    assert optimization.status_code == 200
    assert optimization.json()["optimization"]["same_initial_snapshot"] is True
    assert ablation.status_code == 200
    assert len(ablation.json()["ablation"]["experiments"]) == 4
    assert crisis.status_code == 200
    assert len(crisis.json()["crisis"]["scenarios"]) == 6
    assert client.get(
        "/api/v1/evaluations/runs/not-a-uuid",
        headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
    ).status_code == 422
    assert (
        client.get(
            "/api/v1/evaluations/runs/00000000-0000-0000-0000-000000000001",
            headers={"Authorization": f"Bearer {_OPERATOR_TOKEN}"},
        ).status_code
        == 404
    )


def test_evaluation_records_exact_crisis_scenario_configuration(engine):
    report = _report(engine)
    with Session(engine) as session:
        run = run_evaluation_suite(session, report.dataset_id)

    configured = run.configuration.crisis_scenarios
    for scenario in run.crisis.scenarios:
        assert scenario.configuration == configured[scenario.scenario_id] or (
            configured[scenario.scenario_id] is None
            and scenario.status == "skipped"
        )
    assert all(
        scenario.status in {"completed", "skipped", "failed"}
        for scenario in run.crisis.scenarios
    )
    assert all(
        not scenario.strategies
        or {strategy.strategy for strategy in scenario.strategies}
        == {"do_nothing", "greedy", "global_milp"}
        for scenario in run.crisis.scenarios
    )
    with Session(engine) as session:
        assert session.scalar(
            select(func.count()).select_from(CrisisLabRun).where(
                CrisisLabRun.dataset_id == report.dataset_id
            )
        ) > 0

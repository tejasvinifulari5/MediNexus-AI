from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import GeneratorConfig
from app.main import create_app
from app.services.synthetic_data_generator import generate_dataset
from sqlalchemy.orm import Session
from sqlalchemy import func, select
from app.models import (
    CrisisLabRun,
    DatasetMetadata,
    EvaluationRun,
    Facility,
    Medicine,
)


_OPERATOR_TOKEN = "o" * 48
_SUPERVISOR_TOKEN = "s" * 48


@pytest.fixture(autouse=True)
def configured_local_operator_tokens(monkeypatch):
    monkeypatch.setenv("MEDINEXUS_OPERATOR_01_TOKEN", _OPERATOR_TOKEN)
    monkeypatch.setenv("MEDINEXUS_SUPERVISOR_01_TOKEN", _SUPERVISOR_TOKEN)


def _auth_headers(token: str = _OPERATOR_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_forecasts_api_returns_pydantic_response_and_synthetic_provenance(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            seed=42,
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    with Session(engine) as session:
        facility = session.scalars(
            select(Facility).where(Facility.dataset_id == report.dataset_id)
        ).first()
        medicine = session.scalars(
            select(Medicine).where(Medicine.dataset_id == report.dataset_id)
        ).first()
    assert facility is not None and medicine is not None
    client = TestClient(create_app(engine))
    response = client.get(
        "/api/v1/forecasts",
        params={
            "facility_id": facility.id,
            "medicine_id": medicine.id,
            "horizon": 7,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["is_synthetic"] is True
    assert payload["dataset_id"] == report.dataset_id
    assert payload["horizon_days"] == 7
    assert len(payload["forecasts"]) == 1
    record = payload["forecasts"][0]
    assert len(record["predicted_daily_demand"]) == 7
    assert record["predicted_demand_next_14_days"] is not None
    assert record["method_comparison"]


def test_historical_api_cutoffs_reach_forecast_stockout_inventory_and_optimizer(
    engine,
):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            seed=47,
            facility_count=3,
            medicine_count=3,
            supplier_count=2,
            historical_days=90,
        ),
    )
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        facility = session.scalars(
            select(Facility).where(Facility.dataset_id == report.dataset_id)
        ).first()
        medicine = session.scalars(
            select(Medicine).where(Medicine.dataset_id == report.dataset_id)
        ).first()
        assert metadata is not None
        assert facility is not None and medicine is not None
        cutoff = metadata.period_start + timedelta(days=30)
    client = TestClient(create_app(engine))
    forecasts = client.get(
        "/api/v1/forecasts",
        params={"dataset_id": report.dataset_id, "as_of_date": cutoff.isoformat()},
    )
    risks = client.get(
        "/api/v1/stockout-risks",
        params={"dataset_id": report.dataset_id, "as_of_date": cutoff.isoformat()},
    )
    risk_detail = client.get(
        f"/api/v1/stockout-risks/{facility.id}/{medicine.id}",
        params={"dataset_id": report.dataset_id, "as_of_date": cutoff.isoformat()},
    )
    positions = client.get(
        "/api/v1/inventory-positions",
        params={"dataset_id": report.dataset_id, "as_of_date": cutoff.isoformat()},
    )
    optimization = client.post(
        "/api/v1/transfers/optimize",
        json={"dataset_id": report.dataset_id, "as_of_date": cutoff.isoformat()},
        headers=_auth_headers(),
    )

    assert forecasts.status_code == 200
    assert forecasts.json()["as_of_date"] == cutoff.isoformat()
    assert all(
        record["historical_observations"] == 31
        for record in forecasts.json()["forecasts"]
    )
    assert risks.status_code == 200
    assert risks.json()["as_of_date"] == cutoff.isoformat()
    assert risk_detail.status_code == 200
    assert risk_detail.json()["as_of_date"] == cutoff.isoformat()
    assert positions.status_code == 200
    assert positions.json()["as_of_date"] == cutoff.isoformat()
    assert optimization.status_code == 200
    assert optimization.json()["as_of_date"] == cutoff.isoformat()


def test_stockout_risks_can_be_filtered_and_detail_is_available(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    with Session(engine) as session:
        facility = session.scalars(
            select(Facility).where(Facility.dataset_id == report.dataset_id)
        ).first()
        medicine = session.scalars(
            select(Medicine).where(Medicine.dataset_id == report.dataset_id)
        ).first()
    assert facility is not None and medicine is not None
    client = TestClient(create_app(engine))
    filtered = client.get(
        "/api/v1/stockout-risks",
        params={"facility_id": facility.id, "medicine_id": medicine.id},
    )
    assert filtered.status_code == 200
    assert len(filtered.json()["risks"]) == 1
    critical = client.get(
        "/api/v1/stockout-risks",
        params={"risk_level": "critical"},
    )
    assert critical.status_code == 200
    assert all(item["risk_level"] == "critical" for item in critical.json()["risks"])
    detail = client.get(f"/api/v1/stockout-risks/{facility.id}/{medicine.id}")
    assert detail.status_code == 200
    assert detail.json()["is_synthetic"] is True


def test_api_rejects_unknown_ids_and_invalid_horizon(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    client = TestClient(create_app(engine))
    unknown_facility = client.get(
        "/api/v1/forecasts",
        params={"dataset_id": report.dataset_id, "facility_id": "missing"},
    )
    unknown_medicine = client.get(
        "/api/v1/stockout-risks",
        params={"dataset_id": report.dataset_id, "medicine_id": "missing"},
    )
    invalid_horizon = client.get(
        "/api/v1/forecasts",
        params={"dataset_id": report.dataset_id, "horizon": 8},
    )
    assert unknown_facility.status_code == 404
    assert unknown_medicine.status_code == 404
    assert invalid_horizon.status_code == 422


def test_api_rejects_unknown_risk_level_and_unknown_dataset(engine):
    client = TestClient(create_app(engine))
    unknown_dataset = client.get(
        "/api/v1/stockout-risks", params={"dataset_id": "missing"}
    )
    invalid_risk = client.get(
        "/api/v1/stockout-risks", params={"risk_level": "urgent"}
    )
    assert unknown_dataset.status_code == 404
    assert invalid_risk.status_code == 422


def test_phase3b_inventory_supply_endpoints_return_synthetic_payloads(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    client = TestClient(create_app(engine))

    inventory = client.get(
        "/api/v1/inventory-positions",
        params={"dataset_id": report.dataset_id},
    )
    expiry = client.get(
        "/api/v1/expiry-intelligence",
        params={"dataset_id": report.dataset_id},
    )
    transfers = client.get(
        "/api/v1/transfers/eligibility",
        params={"dataset_id": report.dataset_id},
    )
    procurement = client.get(
        "/api/v1/procurement/recommendations",
        params={"dataset_id": report.dataset_id},
    )

    assert inventory.status_code == 200
    assert inventory.json()["is_synthetic"] is True
    assert len(inventory.json()["positions"]) == 4
    assert expiry.status_code == 200
    assert isinstance(expiry.json()["batches"], list)
    assert transfers.status_code == 200
    assert isinstance(transfers.json()["edges"], list)
    assert procurement.status_code == 200
    assert len(procurement.json()["recommendations"]) == 2


def test_transfer_optimize_api_returns_read_only_comparison(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            seed=42,
            facility_count=3,
            medicine_count=3,
            supplier_count=2,
            historical_days=90,
        ),
    )
    client = TestClient(create_app(engine))
    response = client.post(
        "/api/v1/transfers/optimize",
        json={"dataset_id": report.dataset_id},
        headers=_auth_headers(),
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["dataset_id"] == report.dataset_id
    assert payload["is_synthetic"] is True
    assert payload["solver_status"] in {
        "optimal",
        "infeasible",
        "solver_failure",
        "solver_failed",
        "no_eligible_candidates",
    }
    assert {item["strategy"] for item in payload["baseline_comparison"]} == {
        "do_nothing",
        "greedy",
        "global_milp",
    }
    assert all(
        item["network_service_level"] >= 0
        and item["network_service_level"] <= 1
        for item in payload["baseline_comparison"]
    )


def test_transfer_optimize_api_rejects_unknown_filter(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    client = TestClient(create_app(engine))
    response = client.post(
        "/api/v1/transfers/optimize",
        json={"dataset_id": report.dataset_id, "facility_id": "missing"},
        headers=_auth_headers(),
    )
    assert response.status_code == 404


def test_crisis_lab_api_run_and_get_are_available(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            seed=42,
            facility_count=3,
            medicine_count=3,
            supplier_count=2,
            historical_days=90,
        ),
    )
    with Session(engine) as session:
        medicine = session.scalars(
            select(Medicine).where(
                Medicine.dataset_id == report.dataset_id
            )
        ).first()
    assert medicine is not None
    client = TestClient(create_app(engine))
    created = client.post(
        "/api/v1/crisis-lab/runs",
        json={
            "dataset_id": report.dataset_id,
            "demand_surges": [
                {
                    "medicine_id": medicine.id,
                    "percentage": 25,
                }
            ],
        },
        headers=_auth_headers(),
    )
    assert created.status_code == 200
    payload = created.json()
    assert payload["run_id"].startswith("crisis-")
    assert payload["dataset_id"] == report.dataset_id
    assert {item["strategy"] for item in payload["strategy_results"]} == {
        "do_nothing",
        "greedy",
        "global_milp",
    }
    repeated = client.post(
        "/api/v1/crisis-lab/runs",
        json={
            "dataset_id": report.dataset_id,
            "demand_surges": [
                {
                    "medicine_id": medicine.id,
                    "percentage": 25,
                }
            ],
        },
        headers=_auth_headers(),
    )
    assert repeated.status_code == 200
    assert repeated.json()["run_id"] == payload["run_id"]
    assert repeated.json()["strategy_results"] == payload["strategy_results"]
    fetched = client.get(
        f"/api/v1/crisis-lab/runs/{payload['run_id']}",
        headers=_auth_headers(),
    )
    assert fetched.status_code == 200
    assert fetched.json()["run_id"] == payload["run_id"]


def test_crisis_lab_api_rejects_unknown_disruption_ids(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    client = TestClient(create_app(engine))
    response = client.post(
        "/api/v1/crisis-lab/runs",
        json={
            "dataset_id": report.dataset_id,
            "facility_outages": [
                {"facility_id": "missing"}
            ],
        },
        headers=_auth_headers(),
    )
    assert response.status_code == 404


def test_analytics_rejects_non_synthetic_dataset_ids_and_hides_non_synthetic_health(
    engine,
):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    crisis_run_id = "crisis-hidden-operational-run"
    evaluation_run_id = "00000000-0000-0000-0000-000000000123"
    with Session(engine) as session:
        session.add_all(
            [
                CrisisLabRun(
                    id=crisis_run_id,
                    dataset_id=report.dataset_id,
                    request_json="{}",
                    response_json="{}",
                    created_at="2026-12-08T00:00:00+00:00",
                ),
                EvaluationRun(
                    id=evaluation_run_id,
                    dataset_id=report.dataset_id,
                    dataset_seed=42,
                    generator_version="test",
                    as_of_date=date(2026, 12, 1),
                    source_snapshot_hash="a" * 64,
                    configuration_json="{}",
                    result_json="{}",
                    executed_at="2026-12-08T00:00:00+00:00",
                ),
            ]
        )
        session.commit()
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
        connection.exec_driver_sql(
            "UPDATE dataset_metadata SET is_synthetic = 0 WHERE dataset_id = ?",
            (report.dataset_id,),
        )

    client = TestClient(create_app(engine))
    explicit = client.get(
        "/api/v1/inventory-positions",
        params={"dataset_id": report.dataset_id},
    )
    latest = client.get("/api/v1/inventory-positions")
    health = client.get("/health")
    hidden_crisis_run = client.get(
        f"/api/v1/crisis-lab/runs/{crisis_run_id}",
        headers=_auth_headers(),
    )
    hidden_evaluation_run = client.get(
        f"/api/v1/evaluations/runs/{evaluation_run_id}",
        headers=_auth_headers(),
    )

    assert explicit.status_code == 404
    assert latest.status_code == 503
    assert health.status_code == 200
    assert health.json()["dataset_provenance"] is None
    assert hidden_crisis_run.status_code == 404
    assert hidden_evaluation_run.status_code == 404


def test_simulation_and_evaluation_writes_require_operator_auth(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    client = TestClient(create_app(engine))
    requests = (
        (
            "/api/v1/crisis-lab/runs",
            {"dataset_id": report.dataset_id},
        ),
        (
            "/api/v1/evaluations/runs",
            {"dataset_id": report.dataset_id},
        ),
    )

    for path, payload in requests:
        missing = client.post(path, json=payload)
        invalid = client.post(
            path,
            json=payload,
            headers=_auth_headers("x" * 48),
        )
        assert missing.status_code == 401
        assert invalid.status_code == 401

    with Session(engine) as session:
        assert session.scalar(
            select(func.count())
            .select_from(CrisisLabRun)
            .where(CrisisLabRun.dataset_id == report.dataset_id)
        ) == 0
        assert session.scalar(
            select(func.count())
            .select_from(EvaluationRun)
            .where(EvaluationRun.dataset_id == report.dataset_id)
        ) == 0

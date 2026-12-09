from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.config import GeneratorConfig
from app.main import create_app
from app.services.synthetic_data_generator import generate_dataset


OPERATOR_TOKEN = "o" * 48
SUPERVISOR_TOKEN = "s" * 48


@pytest.fixture(autouse=True)
def configured_auth(monkeypatch):
    monkeypatch.setenv("MEDINEXUS_OPERATOR_01_TOKEN", OPERATOR_TOKEN)
    monkeypatch.setenv("MEDINEXUS_SUPERVISOR_01_TOKEN", SUPERVISOR_TOKEN)


PROTECTED_GETS = (
    "/api/v1/crisis-lab/runs/not-a-run",
    "/api/v1/evaluations/runs",
    "/api/v1/evaluations/runs/00000000-0000-0000-0000-000000000001",
    "/api/v1/evaluations/runs/00000000-0000-0000-0000-000000000001/forecasting",
    "/api/v1/evaluations/runs/00000000-0000-0000-0000-000000000001/optimization",
    "/api/v1/evaluations/runs/00000000-0000-0000-0000-000000000001/ablation",
    "/api/v1/evaluations/runs/00000000-0000-0000-0000-000000000001/crisis",
)


@pytest.mark.parametrize("path", PROTECTED_GETS)
def test_protected_get_routes_reject_missing_and_invalid_tokens(engine, path):
    client = TestClient(create_app(engine))
    missing = client.get(path)
    invalid = client.get(path, headers={"Authorization": "Bearer invalid-token"})
    assert missing.status_code == 401
    assert invalid.status_code == 401


@pytest.mark.parametrize(
    ("method", "path"),
    (
        ("post", "/api/v1/transfers/optimize"),
    ),
)
def test_transfer_optimize_rejects_missing_and_invalid_tokens(engine, method, path):
    client = TestClient(create_app(engine))
    missing = client.post(path, json={"dataset_id": "missing"})
    invalid = client.post(
        path,
        json={"dataset_id": "missing"},
        headers={"Authorization": "Bearer invalid-token"},
    )
    assert missing.status_code == 401
    assert invalid.status_code == 401


def test_auth_failure_precedes_expensive_optimizer_and_result_reads(
    engine,
    monkeypatch,
):
    optimizer_calls = {"count": 0}
    crisis_calls = {"count": 0}
    evaluation_calls = {"count": 0}

    def blocked_optimizer(*args, **kwargs):
        optimizer_calls["count"] += 1
        raise AssertionError("optimizer should not run")

    def blocked_crisis(*args, **kwargs):
        crisis_calls["count"] += 1
        raise AssertionError("crisis retrieval should not run")

    def blocked_evaluation(*args, **kwargs):
        evaluation_calls["count"] += 1
        raise AssertionError("evaluation retrieval should not run")

    monkeypatch.setattr(main_module, "get_transfer_optimization", blocked_optimizer)
    monkeypatch.setattr(main_module, "get_crisis_lab_run", blocked_crisis)
    monkeypatch.setattr(main_module, "list_evaluation_runs", blocked_evaluation)

    client = TestClient(create_app(engine))
    assert client.post(
        "/api/v1/transfers/optimize",
        json={"dataset_id": "missing"},
    ).status_code == 401
    assert client.get(
        "/api/v1/crisis-lab/runs/not-a-run"
    ).status_code == 401
    assert client.get(
        "/api/v1/evaluations/runs"
    ).status_code == 401
    assert optimizer_calls["count"] == 0
    assert crisis_calls["count"] == 0
    assert evaluation_calls["count"] == 0


def test_valid_operator_token_preserves_transfer_and_result_routes(engine):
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
    client = TestClient(create_app(engine))
    headers = {"Authorization": f"Bearer {OPERATOR_TOKEN}"}

    optimization = client.post(
        "/api/v1/transfers/optimize",
        json={"dataset_id": report.dataset_id},
        headers=headers,
    )
    assert optimization.status_code == 200

    evaluation_list = client.get(
        "/api/v1/evaluations/runs",
        params={"dataset_id": report.dataset_id},
        headers=headers,
    )
    assert evaluation_list.status_code == 200

    unknown_crisis = client.get(
        "/api/v1/crisis-lab/runs/not-a-run",
        headers=headers,
    )
    assert unknown_crisis.status_code == 404

    unknown_evaluation = client.get(
        "/api/v1/evaluations/runs/00000000-0000-0000-0000-000000000001",
        headers=headers,
    )
    assert unknown_evaluation.status_code == 404


def test_health_and_readiness_remain_public(engine):
    client = TestClient(create_app(engine))
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/readiness").status_code == 200


def test_cors_restricts_origins_from_environment(engine, monkeypatch):
    monkeypatch.setenv(
        "MEDINEXUS_CORS_ALLOWED_ORIGINS",
        "https://medinexus.example",
    )
    client = TestClient(create_app(engine))
    allowed = client.options(
        "/api/v1/forecasts",
        headers={
            "Origin": "https://medinexus.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    denied = client.options(
        "/api/v1/forecasts",
        headers={
            "Origin": "https://other.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == (
        "https://medinexus.example"
    )
    assert "access-control-allow-origin" not in denied.headers

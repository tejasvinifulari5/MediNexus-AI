from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from app.config import GeneratorConfig
from app.database import create_database_engine, create_schema
from app.main import _demo_baseline_restoration_status, create_app
from app.models import (
    CrisisLabRun,
    DatasetMetadata,
    EvaluationRun,
    InventoryBatch,
    InventoryMovement,
    PurchaseOrder,
)
from app.services.synthetic_data_generator import generate_dataset


_OPERATOR_TOKEN = "o" * 48
_SUPERVISOR_TOKEN = "s" * 48


@pytest.fixture(autouse=True)
def configured_local_operator_tokens(monkeypatch):
    monkeypatch.setenv("MEDINEXUS_OPERATOR_01_TOKEN", _OPERATOR_TOKEN)
    monkeypatch.setenv("MEDINEXUS_SUPERVISOR_01_TOKEN", _SUPERVISOR_TOKEN)


def _auth_headers(token: str = _OPERATOR_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_health_endpoint_reports_database_and_dataset_provenance(engine):
    client = TestClient(create_app(engine))

    empty = client.get("/health")
    assert empty.status_code == 200
    assert empty.json()["api"]["status"] == "healthy"
    assert empty.json()["database"]["status"] == "healthy"
    assert empty.json()["dataset"]["status"] == "unavailable"
    assert empty.json()["dataset_provenance"] is None

    report = generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=60,
        ),
    )
    populated = client.get("/health").json()
    assert populated["overall_status"] == "ready"
    assert populated["dataset"]["status"] == "healthy"
    assert populated["dataset_provenance"]["dataset_id"] == report.dataset_id
    assert populated["dataset_provenance"]["random_seed"] == 42
    assert populated["dataset_provenance"]["is_synthetic"] is True


def test_readiness_runs_non_persisting_service_probes(engine):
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
        batch_snapshot = [
            (row.id, row.quantity_on_hand, row.quantity_reserved)
            for row in session.scalars(
                select(InventoryBatch)
                .where(InventoryBatch.dataset_id == report.dataset_id)
                .order_by(InventoryBatch.id)
            )
        ]
        movement_count = session.scalar(
            select(func.count())
            .select_from(InventoryMovement)
            .where(InventoryMovement.dataset_id == report.dataset_id)
        )
        order_snapshot = [
            (row.id, row.status, row.quantity_ordered)
            for row in session.scalars(
                select(PurchaseOrder)
                .where(PurchaseOrder.dataset_id == report.dataset_id)
                .order_by(PurchaseOrder.id)
            )
        ]

    response = TestClient(create_app(engine)).get("/api/v1/readiness")
    assert response.status_code == 200
    payload = response.json()
    assert payload["database"]["status"] == "healthy"
    assert payload["dataset_provenance"]["dataset_id"] == report.dataset_id
    assert payload["forecasting"]["status"] == "healthy"
    assert payload["optimizer"]["status"] != "not_checked"
    assert payload["crisis_lab"]["status"] != "not_checked"
    assert payload["evaluation"]["status"] == "healthy"

    with Session(engine) as session:
        assert batch_snapshot == [
            (row.id, row.quantity_on_hand, row.quantity_reserved)
            for row in session.scalars(
                select(InventoryBatch)
                .where(InventoryBatch.dataset_id == report.dataset_id)
                .order_by(InventoryBatch.id)
            )
        ]
        assert movement_count == session.scalar(
            select(func.count())
            .select_from(InventoryMovement)
            .where(InventoryMovement.dataset_id == report.dataset_id)
        )
        assert order_snapshot == [
            (row.id, row.status, row.quantity_ordered)
            for row in session.scalars(
                select(PurchaseOrder)
                .where(PurchaseOrder.dataset_id == report.dataset_id)
                .order_by(PurchaseOrder.id)
            )
        ]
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


def test_restore_refuses_unqualified_database_even_with_demo_mode_enabled(
    engine, monkeypatch
):
    monkeypatch.setenv("MEDINEXUS_DEMO_MODE", "1")
    monkeypatch.setenv(
        "MEDINEXUS_DEMO_DATABASE_PATH",
        str(engine.url.database),
    )
    client = TestClient(create_app(engine))

    response = client.post(
        "/api/v1/demo/restore-baseline",
        json={"confirmation": "RESTORE SYNTHETIC DEMO BASELINE"},
        headers=_auth_headers(),
    )

    assert response.status_code == 409
    assert "allowlisted isolated SQLite" in response.json()["detail"]


def test_demo_restore_is_disabled_without_explicit_demo_mode(tmp_path, monkeypatch):
    database_path = tmp_path / "medinexus-demo-disabled.db"
    demo_engine = create_database_engine(f"sqlite:///{database_path.as_posix()}")
    create_schema(demo_engine)
    monkeypatch.delenv("MEDINEXUS_DEMO_MODE", raising=False)
    monkeypatch.setenv("MEDINEXUS_DEMO_DATABASE_PATH", str(database_path.resolve()))
    client = TestClient(create_app(demo_engine))
    try:
        response = client.post(
            "/api/v1/demo/restore-baseline",
            json={"confirmation": "RESTORE SYNTHETIC DEMO BASELINE"},
            headers=_auth_headers(),
        )

        assert response.status_code == 409
        assert "Disabled" in response.json()["detail"]
        with Session(demo_engine) as session:
            assert session.scalars(select(DatasetMetadata)).all() == []
    finally:
        demo_engine.dispose()


def test_demo_restore_requires_confirmation_and_preserves_history(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "medinexus-demo.db"
    demo_engine = create_database_engine(f"sqlite:///{database_path.as_posix()}")
    create_schema(demo_engine)
    monkeypatch.setenv("MEDINEXUS_DEMO_MODE", "1")
    monkeypatch.setenv("MEDINEXUS_DEMO_DATABASE_PATH", str(database_path.resolve()))
    client = TestClient(create_app(demo_engine))
    try:
        invalid_confirmation = client.post(
            "/api/v1/demo/restore-baseline",
            json={"confirmation": "restore it"},
            headers=_auth_headers(),
        )
        assert invalid_confirmation.status_code == 422

        restored = client.post(
            "/api/v1/demo/restore-baseline",
            json={"confirmation": "RESTORE SYNTHETIC DEMO BASELINE"},
            headers=_auth_headers(),
        )
        assert restored.status_code == 200
        dataset_id = restored.json()["dataset"]["dataset_id"]
        assert restored.json()["dataset"]["random_seed"] == 42
        assert restored.json()["dataset"]["is_synthetic"] is True

        with Session(demo_engine) as session:
            metadata = session.get(DatasetMetadata, dataset_id)
            assert metadata is not None
            generated_at = metadata.generated_at
            batch_count = session.scalar(
                select(func.count())
                .select_from(InventoryBatch)
                .where(InventoryBatch.dataset_id == dataset_id)
            )
            session.add(
                CrisisLabRun(
                    id="crisis-existing-demo-history",
                    dataset_id=dataset_id,
                    request_json="{}",
                    response_json="{}",
                    created_at=generated_at,
                )
            )
            session.commit()

        refused = client.post(
            "/api/v1/demo/restore-baseline",
            json={"confirmation": "RESTORE SYNTHETIC DEMO BASELINE"},
            headers=_auth_headers(),
        )
        assert refused.status_code == 409
        assert "preserve those records" in refused.json()["detail"]

        with Session(demo_engine) as session:
            metadata_after = session.get(DatasetMetadata, dataset_id)
            assert metadata_after is not None
            assert metadata_after.generated_at == generated_at
            assert session.scalar(
                select(func.count())
                .select_from(InventoryBatch)
                .where(InventoryBatch.dataset_id == dataset_id)
            ) == batch_count
            assert session.get(CrisisLabRun, "crisis-existing-demo-history") is not None
    finally:
        demo_engine.dispose()


def test_demo_restore_requires_configured_local_operator_auth(tmp_path, monkeypatch):
    database_path = tmp_path / "medinexus-demo-auth.db"
    demo_engine = create_database_engine(f"sqlite:///{database_path.as_posix()}")
    create_schema(demo_engine)
    monkeypatch.setenv("MEDINEXUS_DEMO_MODE", "1")
    monkeypatch.setenv("MEDINEXUS_DEMO_DATABASE_PATH", str(database_path.resolve()))
    client = TestClient(create_app(demo_engine))
    try:
        request = {
            "confirmation": "RESTORE SYNTHETIC DEMO BASELINE",
        }
        missing_auth = client.post("/api/v1/demo/restore-baseline", json=request)
        invalid_auth = client.post(
            "/api/v1/demo/restore-baseline",
            json=request,
            headers=_auth_headers("invalid-token"),
        )

        assert missing_auth.status_code == 401
        assert invalid_auth.status_code == 401
        with Session(demo_engine) as session:
            assert session.scalars(select(DatasetMetadata)).all() == []

        monkeypatch.delenv("MEDINEXUS_OPERATOR_01_TOKEN")
        unconfigured_auth = client.post(
            "/api/v1/demo/restore-baseline",
            json=request,
            headers=_auth_headers(),
        )
        assert unconfigured_auth.status_code == 503
        with Session(demo_engine) as session:
            assert session.scalars(select(DatasetMetadata)).all() == []
    finally:
        demo_engine.dispose()


def test_demo_restore_requires_exact_allowlisted_database_path(tmp_path, monkeypatch):
    database_path = tmp_path / "medinexus-demo-actual.db"
    allowed_database_path = tmp_path / "medinexus-demo-expected.db"
    demo_engine = create_database_engine(f"sqlite:///{database_path.as_posix()}")
    create_schema(demo_engine)
    monkeypatch.setenv("MEDINEXUS_DEMO_MODE", "1")
    monkeypatch.setenv(
        "MEDINEXUS_DEMO_DATABASE_PATH",
        str(allowed_database_path.resolve()),
    )
    client = TestClient(create_app(demo_engine))
    try:
        response = client.post(
            "/api/v1/demo/restore-baseline",
            json={"confirmation": "RESTORE SYNTHETIC DEMO BASELINE"},
            headers=_auth_headers(),
        )

        assert response.status_code == 409
        assert "allowlisted isolated SQLite" in response.json()["detail"]
        with Session(demo_engine) as session:
            assert session.scalars(select(DatasetMetadata)).all() == []
    finally:
        demo_engine.dispose()


def test_demo_restore_is_disabled_without_database_path_allowlist(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "medinexus-demo-no-allowlist.db"
    demo_engine = create_database_engine(f"sqlite:///{database_path.as_posix()}")
    create_schema(demo_engine)
    monkeypatch.setenv("MEDINEXUS_DEMO_MODE", "1")
    monkeypatch.delenv("MEDINEXUS_DEMO_DATABASE_PATH", raising=False)
    client = TestClient(create_app(demo_engine))
    try:
        response = client.post(
            "/api/v1/demo/restore-baseline",
            json={"confirmation": "RESTORE SYNTHETIC DEMO BASELINE"},
            headers=_auth_headers(),
        )

        assert response.status_code == 409
        assert "MEDINEXUS_DEMO_DATABASE_PATH" in response.json()["detail"]
        with Session(demo_engine) as session:
            assert session.scalars(select(DatasetMetadata)).all() == []
    finally:
        demo_engine.dispose()


def test_demo_restore_rejects_sqlite_uri_and_unsupported_driver_targets(
    tmp_path, monkeypatch, engine
):
    database_path = tmp_path / "medinexus-demo-uri.db"
    uri_url = (
        f"sqlite:///file:{database_path.as_posix()}?mode=ro&uri=true"
    )
    uri_engine = create_engine(uri_url)
    bare_file_uri_engine = create_engine(
        f"sqlite:///file:{database_path.as_posix()}"
    )
    relative_engine = create_engine("sqlite:///medinexus-demo-relative.db")
    monkeypatch.setenv("MEDINEXUS_DEMO_MODE", "1")
    monkeypatch.setenv(
        "MEDINEXUS_DEMO_DATABASE_PATH",
        str(database_path.resolve()),
    )
    try:
        uri_enabled, _ = _demo_baseline_restoration_status(uri_engine)
        bare_file_uri_enabled, _ = _demo_baseline_restoration_status(
            bare_file_uri_engine
        )
        relative_enabled, _ = _demo_baseline_restoration_status(relative_engine)
        unsupported_engine = SimpleNamespace(
            dialect=engine.dialect,
            url=engine.url.set(drivername="sqlite+unsupported"),
        )
        unsupported_enabled, _ = _demo_baseline_restoration_status(
            unsupported_engine
        )

        assert uri_enabled is False
        assert bare_file_uri_enabled is False
        assert relative_enabled is False
        assert unsupported_enabled is False
        assert not database_path.exists()
    finally:
        uri_engine.dispose()
        bare_file_uri_engine.dispose()
        relative_engine.dispose()


def test_health_and_readiness_database_errors_are_sanitized(engine, monkeypatch):
    client = TestClient(create_app(engine))
    marker = "private-db-path-and-token-marker"
    original_execute = Session.execute

    def fail_health_query(self, statement, *args, **kwargs):
        if str(statement).strip().upper() == "SELECT 1":
            raise RuntimeError(marker)
        return original_execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", fail_health_query)

    health = client.get("/health")
    readiness = client.get("/api/v1/readiness")

    assert health.status_code == 200
    assert readiness.status_code == 200
    assert health.json()["database"]["detail"] == (
        "Database is unavailable; see server logs for details."
    )
    assert marker not in health.text
    assert marker not in readiness.text


def test_readiness_probe_errors_are_sanitized(engine, monkeypatch):
    import app.main as main_module

    generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    client = TestClient(create_app(engine))
    marker = "private-service-path-and-token-marker"

    def fail_forecast(*args, **kwargs):
        raise RuntimeError(marker)

    monkeypatch.setattr(main_module, "get_forecasts", fail_forecast)
    response = client.get("/api/v1/readiness")

    assert response.status_code == 200
    assert response.json()["forecasting"]["status"] == "unavailable"
    assert response.json()["forecasting"]["detail"] == (
        "Service check failed; see server logs for details."
    )
    assert marker not in response.text

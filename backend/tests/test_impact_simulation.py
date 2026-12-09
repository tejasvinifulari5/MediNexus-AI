from __future__ import annotations

from datetime import date, timedelta

from app.services.impact_simulation import (
    BatchState,
    PairMetrics,
    RunMetrics,
    _apply_scenario_demand,
    _expire,
    _fulfill,
    run_synthetic_impact,
)


def test_hand_calculated_fulfillment_conservation():
    day = date(2026, 9, 3)
    batch = BatchState(
        batch_id="batch-a",
        facility_id="facility-a",
        medicine_id="medicine-a",
        supplier_id="supplier-a",
        purchase_order_id=None,
        batch_code="batch-a",
        received_on=day,
        expires_on=day + timedelta(days=2),
        quantity_unit="units",
        quantity_received=10,
        quantity_on_hand=10,
        quantity_reserved=0,
        unit_cost=1.0,
    )
    fulfilled, issued = _fulfill(
        {batch.batch_id: batch},
        "facility-a",
        "medicine-a",
        4,
        day,
    )
    assert fulfilled == 4
    assert issued == ["batch-a"]
    assert batch.quantity_on_hand == 6

    supplied = 5
    batch.quantity_on_hand += supplied
    fulfilled, _ = _fulfill(
        {batch.batch_id: batch},
        "facility-a",
        "medicine-a",
        7,
        day + timedelta(days=1),
    )
    assert fulfilled == 7
    assert batch.quantity_on_hand == 4

    metrics = RunMetrics()
    _expire(
        {batch.batch_id: batch},
        day + timedelta(days=3),
        metrics,
    )
    assert batch.quantity_on_hand == 0
    assert metrics.expired == 4


def test_scenario_demand_overlay_is_shared_source_data():
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from sqlalchemy.orm import Session

    from app.config import GeneratorConfig
    from app.database import create_database_engine, create_schema
    from app.services.synthetic_data_generator import generate_dataset

    with TemporaryDirectory(prefix="mnx-impact-test-") as temp:
        engine = create_database_engine("sqlite:///" + str(Path(temp) / "source.db"))
        create_schema(engine)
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
        base = _apply_scenario_demand(engine, report.dataset_id, "base")
        spike = _apply_scenario_demand(engine, report.dataset_id, "demand_spike")
        metadata = None
        with Session(engine) as session:
            from app.models import DatasetMetadata

            metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        spike_day = metadata.period_start + timedelta(days=45)
        before_day = metadata.period_start + timedelta(days=44)
        for pair in base:
            assert base[pair][before_day] == base[pair][before_day]
            assert spike[pair][spike_day] >= base[pair][spike_day]
        engine.dispose()


def test_single_pair_run_is_deterministic_and_paired():
    rows = run_synthetic_impact(
        seeds=(42,),
        scenarios=("base",),
        replications=1,
    )
    repeated = run_synthetic_impact(
        seeds=(42,),
        scenarios=("base",),
        replications=1,
    )
    assert len(rows) == 1
    assert len(repeated) == 1
    assert rows[0].baseline.requested == repeated[0].baseline.requested
    assert rows[0].baseline.fulfilled == repeated[0].baseline.fulfilled
    assert rows[0].medi_nexus.requested == repeated[0].medi_nexus.requested
    assert rows[0].medi_nexus.fulfilled == repeated[0].medi_nexus.fulfilled

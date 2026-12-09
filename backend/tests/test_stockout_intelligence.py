from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.models import DailyConsumption, Facility, InventoryBatch, Medicine
from app.services.stockout_intelligence import get_forecasts, get_stockout_risk
from app.services.stockout_intelligence import _recent_trend
from app.services.synthetic_data_generator import generate_dataset


def _config(days=90):
    return GeneratorConfig(
        seed=42,
        facility_count=2,
        medicine_count=2,
        supplier_count=1,
        historical_days=days,
    )


def test_short_series_returns_insufficient_status_not_a_forecast(engine):
    config = _config(days=20)
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        response = get_forecasts(session, report.dataset_id, horizon=14)
    assert len(response.forecasts) == 4
    assert all(item.data_sufficiency_status.value == "insufficient" for item in response.forecasts)
    assert all(item.forecast_method is None for item in response.forecasts)
    assert all(item.predicted_daily_demand == [] for item in response.forecasts)
    assert all(item.predicted_demand_next_14_days is None for item in response.forecasts)


def test_forecast_api_service_is_reproducible_and_returns_both_totals(engine):
    report = generate_dataset(engine, _config())
    with Session(engine) as session:
        first = get_forecasts(session, report.dataset_id, horizon=14)
        second = get_forecasts(session, report.dataset_id, horizon=14)
    assert first.model_dump() == second.model_dump()
    assert len(first.forecasts) == 4
    item = first.forecasts[0]
    assert len(item.predicted_daily_demand) == 14
    assert item.predicted_demand_next_7_days is not None
    assert item.predicted_demand_next_14_days is not None
    assert item.forecast_generation_date == _config().as_of_date
    assert item.method_comparison


def test_usable_inventory_excludes_expired_and_reserved_stock(engine):
    report = generate_dataset(engine, _config())
    with Session(engine) as session:
        facility = session.scalars(
            select(Facility).where(Facility.dataset_id == report.dataset_id)
        ).first()
        medicine = session.scalars(
            select(Medicine).where(Medicine.dataset_id == report.dataset_id)
        ).first()
        assert facility is not None and medicine is not None
        batches = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.facility_id == facility.id,
                InventoryBatch.medicine_id == medicine.id,
            )
        ).all()
        as_of = _config().as_of_date
        expired = next(batch for batch in batches if batch.expires_on < as_of)
        unexpired = next(batch for batch in batches if batch.expires_on >= as_of)
        for batch in batches:
            batch.quantity_on_hand = 0
            batch.quantity_reserved = 0
        expired.quantity_on_hand = 9
        unexpired.quantity_on_hand = 20
        unexpired.quantity_reserved = 5
        session.commit()

        risk = get_stockout_risk(
            session, report.dataset_id, facility.id, medicine.id
        )

    assert risk.usable_stock == 15
    assert risk.contributing_factors.unexpired_on_hand_inventory == 20
    assert risk.contributing_factors.reserved_inventory_excluded == 5
    assert risk.contributing_factors.expired_inventory_excluded == 9


def test_zero_usable_stock_gets_immediate_critical_risk(engine):
    report = generate_dataset(engine, _config())
    with Session(engine) as session:
        facility = session.scalars(
            select(Facility).where(Facility.dataset_id == report.dataset_id)
        ).first()
        medicine = session.scalars(
            select(Medicine).where(Medicine.dataset_id == report.dataset_id)
        ).first()
        assert facility is not None and medicine is not None
        batches = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.facility_id == facility.id,
                InventoryBatch.medicine_id == medicine.id,
            )
        ).all()
        for batch in batches:
            batch.quantity_on_hand = 0
            batch.quantity_reserved = 0
        session.commit()
        risk = get_stockout_risk(
            session, report.dataset_id, facility.id, medicine.id
        )
    assert risk.usable_stock == 0
    assert risk.risk_level.value == "critical"
    assert risk.estimated_stockout_date == _config().as_of_date


def test_recent_trend_handles_zero_previous_demand_without_infinite_percent():
    direction, change_percent = _recent_trend([0] * 7 + [2] * 7)
    assert direction == "increasing"
    assert change_percent is None

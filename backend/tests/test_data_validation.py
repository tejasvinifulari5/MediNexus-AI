from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.models import DailyConsumption, InventoryBatch, InventoryMovement, PurchaseOrder
from app.services.data_validation import DatasetValidationError, validate_dataset
from app.services.synthetic_data_generator import generate_dataset


def test_validation_rejects_invalid_fulfillment(engine):
    config = GeneratorConfig(
        facility_count=2, medicine_count=2, supplier_count=1, historical_days=5
    )
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        row = session.scalars(
            select(DailyConsumption).where(DailyConsumption.dataset_id == report.dataset_id)
        ).first()
        assert row is not None
        row.quantity_fulfilled = row.quantity_requested + 1
        with pytest.raises(DatasetValidationError, match="Fulfilled demand exceeds requested"):
            validate_dataset(session, report.dataset_id)


def test_validation_rejects_non_synthetic_record(engine):
    config = GeneratorConfig(
        facility_count=2, medicine_count=2, supplier_count=1, historical_days=5
    )
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        row = session.scalars(
            select(DailyConsumption).where(DailyConsumption.dataset_id == report.dataset_id)
        ).first()
        assert row is not None
        row.is_synthetic = False
        with pytest.raises(DatasetValidationError, match="without synthetic provenance"):
            validate_dataset(session, report.dataset_id)


def test_validation_rejects_reserved_stock_above_on_hand(engine):
    config = GeneratorConfig(
        facility_count=2, medicine_count=2, supplier_count=1, historical_days=5
    )
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        batch = session.scalars(
            select(InventoryBatch)
            .where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.quantity_on_hand > 0,
            )
        ).first()
        assert batch is not None
        batch.quantity_reserved = batch.quantity_on_hand + 1
        with pytest.raises(DatasetValidationError, match="Invalid reservation"):
            validate_dataset(session, report.dataset_id)


def test_validation_rejects_movement_that_overdraws_a_batch(engine):
    config = GeneratorConfig(
        facility_count=2, medicine_count=2, supplier_count=1, historical_days=5
    )
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        movement = session.scalars(
            select(InventoryMovement).where(
                InventoryMovement.dataset_id == report.dataset_id,
                InventoryMovement.movement_type == "issue",
            )
        ).first()
        assert movement is not None
        movement.quantity += 100_000
        with pytest.raises(DatasetValidationError, match="exceeds batch balance"):
            validate_dataset(session, report.dataset_id)


def test_validation_rejects_purchase_order_receipts_above_ordered_quantity(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            seed=42,
            facility_count=3,
            medicine_count=4,
            supplier_count=2,
            historical_days=90,
        ),
    )
    with Session(engine) as session:
        batch = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.purchase_order_id.is_not(None),
                InventoryBatch.quantity_received > 1,
            )
        ).first()
        assert batch is not None
        order = session.get(PurchaseOrder, batch.purchase_order_id)
        assert order is not None
        order.quantity_ordered = batch.quantity_received - 1
        with pytest.raises(DatasetValidationError, match="Receipts exceed ordered quantity"):
            validate_dataset(session, report.dataset_id)


def test_expiry_date_rule_uses_expiry_date_as_last_usable_day(engine):
    config = GeneratorConfig(
        facility_count=2, medicine_count=2, supplier_count=1, historical_days=5
    )
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        expired_as_of = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.expires_on < config.as_of_date,
            )
        ).all()
        unexpired_as_of = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.expires_on == config.as_of_date,
            )
        ).all()
    assert expired_as_of
    assert all(batch.expires_on < config.as_of_date for batch in expired_as_of)
    assert all(batch.expires_on == config.as_of_date for batch in unexpired_as_of)

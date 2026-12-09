from datetime import timedelta
import random

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import app.services.synthetic_data_generator as generator_module
from app.config import GeneratorConfig
from app.database import create_database_engine, create_schema
from app.models import (
    DailyConsumption,
    DatasetKnowledgeEvent,
    DatasetKnowledgeHistory,
    DatasetMetadata,
    DatasetReservationHistory,
    Facility,
    InventoryBatch,
    InventoryMovement,
    InventoryReservationEvent,
    Medicine,
    PurchaseOrder,
    Supplier,
    TransportRoute,
)
from app.services.synthetic_data_generator import generate_dataset


def _small_config(seed=42):
    return GeneratorConfig(
        seed=seed,
        facility_count=3,
        medicine_count=4,
        supplier_count=2,
        historical_days=90,
    )


def _logical_snapshot(engine, dataset_id):
    with Session(engine) as session:
        tables = (
            Facility,
            Medicine,
            Supplier,
            InventoryBatch,
            DailyConsumption,
            InventoryMovement,
            InventoryReservationEvent,
            DatasetKnowledgeHistory,
            DatasetKnowledgeEvent,
            DatasetReservationHistory,
            TransportRoute,
            PurchaseOrder,
        )
        snapshot = {}
        for model in tables:
            columns = [
                column.name
                for column in model.__table__.columns
                if column.name != "recorded_at"
            ]
            rows = session.execute(
                select(model).where(model.dataset_id == dataset_id).order_by(*model.__table__.primary_key)
            ).scalars().all()
            snapshot[model.__tablename__] = [
                tuple(getattr(row, column) for column in columns) for row in rows
            ]
        return snapshot


def test_successful_generation_has_expected_catalog_and_history(engine):
    config = _small_config()
    report = generate_dataset(engine, config)
    assert report.facilities_created == 3
    assert report.medicines_created == 4
    assert report.suppliers_created == 2
    assert report.consumption_observations_created == 3 * 4 * 90
    assert report.inventory_batches_created >= 3 * 4
    assert report.purchase_orders_created > 0
    assert report.received_orders_created + report.open_orders_created == report.purchase_orders_created
    assert report.validation_status == "passed"


def test_same_seed_and_configuration_reproduce_logical_records(engine):
    config = _small_config()
    first_report = generate_dataset(engine, config)
    first = _logical_snapshot(engine, first_report.dataset_id)
    second_report = generate_dataset(engine, config)
    second = _logical_snapshot(engine, second_report.dataset_id)
    assert first_report.dataset_id == second_report.dataset_id
    assert first == second


def test_same_seed_is_reproducible_across_isolated_databases(engine, tmp_path):
    config = _small_config()
    second_engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'second-synthetic.db').as_posix()}"
    )
    try:
        create_schema(second_engine)
        first_report = generate_dataset(engine, config)
        second_report = generate_dataset(second_engine, config)
        assert first_report.dataset_id == second_report.dataset_id
        assert _logical_snapshot(engine, first_report.dataset_id) == (
            _logical_snapshot(second_engine, second_report.dataset_id)
        )
    finally:
        second_engine.dispose()


def test_repeated_generation_preserves_the_original_reservation_ledger(engine):
    config = _small_config()
    first_report = generate_dataset(engine, config)
    with Session(engine) as session:
        first_metadata = session.get(DatasetMetadata, first_report.dataset_id)
        assert first_metadata is not None
        first_generated_at = first_metadata.generated_at
        first_events = session.scalars(
            select(InventoryReservationEvent)
            .where(
                InventoryReservationEvent.dataset_id == first_report.dataset_id
            )
            .order_by(
                InventoryReservationEvent.batch_id,
                InventoryReservationEvent.batch_sequence,
            )
        ).all()
        first_event_snapshot = [
            (
                event.id,
                event.recorded_at,
                event.event_type,
                event.quantity,
                event.batch_sequence,
            )
            for event in first_events
        ]

    second_report = generate_dataset(engine, config)
    with Session(engine) as session:
        second_metadata = session.get(DatasetMetadata, second_report.dataset_id)
        assert second_metadata is not None
        second_events = session.scalars(
            select(InventoryReservationEvent)
            .where(
                InventoryReservationEvent.dataset_id == second_report.dataset_id
            )
            .order_by(
                InventoryReservationEvent.batch_id,
                InventoryReservationEvent.batch_sequence,
            )
        ).all()
        second_event_snapshot = [
            (
                event.id,
                event.recorded_at,
                event.event_type,
                event.quantity,
                event.batch_sequence,
            )
            for event in second_events
        ]

    assert first_report == second_report
    assert second_metadata.generated_at == first_generated_at
    assert second_event_snapshot == first_event_snapshot


def test_different_seed_produces_different_consumption(engine):
    first_report = generate_dataset(engine, _small_config(seed=42))
    second_report = generate_dataset(engine, _small_config(seed=43))
    with Session(engine) as session:
        first_rows = session.scalars(
            select(DailyConsumption.quantity_requested)
            .where(DailyConsumption.dataset_id == first_report.dataset_id)
            .order_by(
                DailyConsumption.facility_id,
                DailyConsumption.medicine_id,
                DailyConsumption.consumption_date,
            )
        ).all()
        second_rows = session.scalars(
            select(DailyConsumption.quantity_requested)
            .where(DailyConsumption.dataset_id == second_report.dataset_id)
            .order_by(
                DailyConsumption.facility_id,
                DailyConsumption.medicine_id,
                DailyConsumption.consumption_date,
            )
        ).all()
    assert first_report.dataset_id != second_report.dataset_id
    assert first_rows != second_rows


def test_opening_stock_is_independent_of_future_demand_realizations(
    engine, tmp_path, monkeypatch
):
    config = _small_config()
    first_report = generate_dataset(engine, config)
    with Session(engine) as session:
        first_opening = {
            (batch.facility_id, batch.medicine_id): batch.quantity_received
            for batch in session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == first_report.dataset_id,
                    InventoryBatch.purchase_order_id.is_(None),
                )
            ).all()
        }

    original_demand = generator_module._demand_for_day

    def increase_future_demand(
        rng: random.Random,
        pattern: int,
        average: float,
        day: int,
        days: int,
    ) -> int:
        requested = original_demand(rng, pattern, average, day, days)
        return requested + 3 if day >= 30 else requested

    monkeypatch.setattr(
        generator_module, "_demand_for_day", increase_future_demand
    )
    second_engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'future-demand-changed.db').as_posix()}"
    )
    try:
        create_schema(second_engine)
        second_report = generate_dataset(second_engine, config)
        with Session(second_engine) as session:
            second_opening = {
                (batch.facility_id, batch.medicine_id): batch.quantity_received
                for batch in session.scalars(
                    select(InventoryBatch).where(
                        InventoryBatch.dataset_id == second_report.dataset_id,
                        InventoryBatch.purchase_order_id.is_(None),
                    )
                ).all()
            }
            future_demand = session.scalars(
                select(DailyConsumption)
                .where(
                    DailyConsumption.dataset_id == second_report.dataset_id,
                    DailyConsumption.consumption_date
                    >= config.start_date + timedelta(days=30),
                )
                .order_by(
                    DailyConsumption.facility_id,
                    DailyConsumption.medicine_id,
                    DailyConsumption.consumption_date,
                )
            ).first()
            assert future_demand is not None
            changed_future_quantity = future_demand.quantity_requested
    finally:
        second_engine.dispose()

    with Session(engine) as session:
        original_future_demand = session.scalars(
            select(DailyConsumption)
            .where(
                DailyConsumption.dataset_id == first_report.dataset_id,
                DailyConsumption.consumption_date
                >= config.start_date + timedelta(days=30),
            )
            .order_by(
                DailyConsumption.facility_id,
                DailyConsumption.medicine_id,
                DailyConsumption.consumption_date,
            )
        ).first()
        assert original_future_demand is not None

    assert first_opening == second_opening
    assert changed_future_quantity == original_future_demand.quantity_requested + 3


def test_history_has_exactly_90_consecutive_dates_per_pair(engine):
    config = _small_config()
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        rows = session.scalars(
            select(DailyConsumption).where(DailyConsumption.dataset_id == report.dataset_id)
        ).all()
    dates_by_pair = {}
    for row in rows:
        dates_by_pair.setdefault((row.facility_id, row.medicine_id), []).append(row.consumption_date)
    assert len(dates_by_pair) == config.facility_count * config.medicine_count
    for dates in dates_by_pair.values():
        assert len(dates) == 90
        ordered = sorted(dates)
        assert len(set(ordered)) == 90
        assert all((right - left).days == 1 for left, right in zip(ordered, ordered[1:]))


def test_demand_fulfillment_and_batch_balances_are_valid(engine):
    report = generate_dataset(engine, _small_config())
    with Session(engine) as session:
        consumption = session.scalars(
            select(DailyConsumption).where(DailyConsumption.dataset_id == report.dataset_id)
        ).all()
        batches = session.scalars(
            select(InventoryBatch).where(InventoryBatch.dataset_id == report.dataset_id)
        ).all()
        movements = session.scalars(
            select(InventoryMovement).where(InventoryMovement.dataset_id == report.dataset_id)
        ).all()
    assert all(row.quantity_fulfilled <= row.quantity_requested for row in consumption)
    assert all(row.is_synthetic for row in consumption)
    assert all(
        batch.quantity_on_hand >= 0
        and 0 <= batch.quantity_reserved <= batch.quantity_on_hand
        for batch in batches
    )
    balance_by_batch = {}
    for movement in movements:
        sign = 1 if movement.movement_type in ("opening", "receipt") else -1
        balance_by_batch[movement.batch_id] = (
            balance_by_batch.get(movement.batch_id, 0) + sign * movement.quantity
        )
    assert all(balance_by_batch[batch.id] == batch.quantity_on_hand for batch in batches)


def test_generated_reservation_history_matches_current_batch_aggregate(engine):
    report = generate_dataset(engine, _small_config())
    with Session(engine) as session:
        coverage = session.get(DatasetReservationHistory, report.dataset_id)
        batches = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id
            )
        ).all()
        events = session.scalars(
            select(InventoryReservationEvent).where(
                InventoryReservationEvent.dataset_id == report.dataset_id
            )
        ).all()
        from app.services.reservation_history import (
            get_batch_reservation_balance,
            validate_reservation_history,
        )

        assert coverage is not None
        assert coverage.complete_from_date == _small_config().start_date
        assert coverage.complete_through_date == _small_config().as_of_date
        assert validate_reservation_history(session, report.dataset_id)
        for batch in batches:
            balance = get_batch_reservation_balance(
                session,
                report.dataset_id,
                batch.id,
                coverage.complete_through_date,
            )
            assert balance.reserved_quantity == batch.quantity_reserved
    assert events
    assert any(event.event_type == "reserve" for event in events)
    assert any(event.event_type == "release" for event in events)


def test_purchase_order_receipts_are_linked_and_bounded_by_order_quantity(engine):
    report = generate_dataset(engine, _small_config())
    with Session(engine) as session:
        orders = session.scalars(
            select(PurchaseOrder).where(PurchaseOrder.dataset_id == report.dataset_id)
        ).all()
        batches = session.scalars(
            select(InventoryBatch).where(InventoryBatch.dataset_id == report.dataset_id)
        ).all()
        movements = session.scalars(
            select(InventoryMovement).where(InventoryMovement.dataset_id == report.dataset_id)
        ).all()

    received_by_order = {}
    for batch in batches:
        if batch.purchase_order_id:
            received_by_order[batch.purchase_order_id] = (
                received_by_order.get(batch.purchase_order_id, 0)
                + batch.quantity_received
            )
    assert orders
    assert any(order.status == "received" for order in orders)
    assert any(order.status == "open" for order in orders)
    for order in orders:
        received_quantity = received_by_order.get(order.id, 0)
        assert received_quantity <= order.quantity_ordered
        if order.status == "received":
            assert 0 < received_quantity <= order.quantity_ordered
        else:
            assert received_quantity == 0

    receipt_movements = {
        movement.batch_id: movement
        for movement in movements
        if movement.movement_type == "receipt"
    }
    for batch in batches:
        if batch.purchase_order_id is None:
            assert batch.id not in receipt_movements
        else:
            movement = receipt_movements[batch.id]
            assert movement.quantity == batch.quantity_received


def test_expired_batches_are_identifiable_at_as_of_date(engine):
    config = _small_config()
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        expired_count = session.scalar(
            select(func.count())
            .select_from(InventoryBatch)
            .where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.expires_on < config.as_of_date,
            )
        )
        near_expiry_count = session.scalar(
            select(func.count())
            .select_from(InventoryBatch)
            .where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.expires_on > config.as_of_date,
                InventoryBatch.expires_on <= config.as_of_date + timedelta(days=30),
            )
        )
        metadata = session.get(DatasetMetadata, report.dataset_id)
    assert expired_count > 0
    assert near_expiry_count > 0
    assert metadata is not None
    assert metadata.as_of_date == config.as_of_date


def test_routes_include_available_backbone_and_unavailable_cases(engine):
    config = _small_config()
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        routes = session.scalars(
            select(TransportRoute).where(TransportRoute.dataset_id == report.dataset_id)
        ).all()
        facility_ids = set(
            session.scalars(
                select(Facility.id).where(Facility.dataset_id == report.dataset_id)
            ).all()
        )
    assert any(route.is_available for route in routes)
    assert any(not route.is_available for route in routes)
    assert len(routes) < config.facility_count * (config.facility_count - 1)
    available_edges = {
        (route.origin_facility_id, route.destination_facility_id)
        for route in routes
        if route.is_available
    }
    reachable = {next(iter(facility_ids))}
    while True:
        newly_reachable = {
            destination
            for origin, destination in available_edges
            if origin in reachable
        }
        if newly_reachable.issubset(reachable):
            break
        reachable.update(newly_reachable)
    assert reachable == facility_ids


def test_regeneration_replaces_matching_dataset_without_duplicates(engine):
    config = _small_config()
    first = generate_dataset(engine, config)
    second = generate_dataset(engine, config)
    with Session(engine) as session:
        dataset_count = session.scalar(
            select(func.count())
            .select_from(DatasetMetadata)
            .where(DatasetMetadata.dataset_id == first.dataset_id)
        )
        observation_count = session.scalar(
            select(func.count())
            .select_from(DailyConsumption)
            .where(DailyConsumption.dataset_id == first.dataset_id)
        )
    assert first.dataset_id == second.dataset_id
    assert dataset_count == 1
    assert observation_count == config.facility_count * config.medicine_count * config.historical_days


def test_generation_failure_rolls_back_replacement(engine, monkeypatch):
    config = _small_config()
    initial_report = generate_dataset(engine, config)

    def fail_validation(_session, _dataset_id):
        raise RuntimeError("injected generation failure")

    monkeypatch.setattr(generator_module, "validate_dataset", fail_validation)
    try:
        generate_dataset(engine, config)
    except RuntimeError as error:
        assert str(error) == "injected generation failure"
    else:
        raise AssertionError("Generation unexpectedly succeeded")

    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, initial_report.dataset_id)
        observation_count = session.scalar(
            select(func.count())
            .select_from(DailyConsumption)
            .where(DailyConsumption.dataset_id == initial_report.dataset_id)
        )
    assert metadata is not None
    assert observation_count == config.facility_count * config.medicine_count * config.historical_days

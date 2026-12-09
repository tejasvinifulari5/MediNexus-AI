from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.models import (
    DailyConsumption,
    DatasetKnowledgeHistory,
    DatasetMetadata,
    DatasetReservationHistory,
    InventoryBatch,
    InventoryMovement,
    InventoryReservationEvent,
    PurchaseOrder,
)
from app.services.reservation_history import get_batch_reservation_balance
from app.services.knowledge_history import (
    KnowledgeHistoryError,
    append_knowledge_version,
    append_purchase_order_event,
    end_of_day,
)
from app.services.global_resource_optimizer import get_transfer_optimization
from app.services.inventory_position import get_inventory_positions
from app.services.point_in_time import (
    PointInTimeDataUnavailable,
    build_point_in_time_snapshot,
)
from app.services.stockout_intelligence import (
    get_forecasts,
    get_stockout_risks,
)
from app.services.synthetic_data_generator import generate_dataset


def _generate(engine, seed: int = 42):
    return generate_dataset(
        engine,
        GeneratorConfig(
            seed=seed,
            facility_count=3,
            medicine_count=3,
            supplier_count=2,
            historical_days=90,
        ),
    )


@pytest.mark.parametrize("seed", [42, 43, 44])
@pytest.mark.parametrize("cutoff_offset", [30, 59])
def test_historical_services_use_only_observations_through_cutoff(
    engine, seed: int, cutoff_offset: int
):
    report = _generate(engine, seed)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        cutoff = metadata.period_start + timedelta(days=cutoff_offset)
        snapshot = build_point_in_time_snapshot(session, report.dataset_id, cutoff)
        if snapshot.batches:
            batch = snapshot.batches[0]
            movements = session.scalars(
                select(InventoryMovement).where(
                    InventoryMovement.dataset_id == report.dataset_id,
                    InventoryMovement.batch_id == batch.id,
                    InventoryMovement.movement_date <= cutoff,
                )
            ).all()
            manually_reconstructed_on_hand = sum(
                movement.quantity
                if movement.movement_type in ("opening", "receipt")
                else -movement.quantity
                for movement in movements
            )
            reservation_balance = get_batch_reservation_balance(
                session, report.dataset_id, batch.id, cutoff
            )
            assert batch.quantity_on_hand == manually_reconstructed_on_hand
            assert batch.quantity_reserved == reservation_balance.reserved_quantity
        forecasts = get_forecasts(
            session, report.dataset_id, as_of_date=cutoff
        )
        risks = get_stockout_risks(
            session, report.dataset_id, as_of_date=cutoff
        )
        positions = get_inventory_positions(
            session,
            report.dataset_id,
            forecasts.forecasts,
            as_of_date=cutoff,
            point_in_time_snapshot=snapshot,
        )
        optimization = get_transfer_optimization(
            session, report.dataset_id, as_of_date=cutoff
        )

    expected_observations = cutoff_offset + 1
    assert forecasts.as_of_date == cutoff
    assert all(
        item.historical_observations == expected_observations
        and item.forecast_generation_date == cutoff
        for item in forecasts.forecasts
    )
    assert all(
        f"Only {expected_observations} daily observations are available"
        in item.limitations[1]
        for item in forecasts.forecasts
    )
    assert risks.as_of_date == cutoff
    assert positions.as_of_date == cutoff
    assert optimization.as_of_date == cutoff
    assert all(batch.received_on <= cutoff for batch in snapshot.batches)
    assert all(order.ordered_on <= cutoff for order in snapshot.orders)
    assert all(
        row.consumption_date <= cutoff for row in snapshot.demand_rows
    )


@pytest.mark.parametrize("seed", [42, 43, 44])
@pytest.mark.parametrize("cutoff_offset", [30, 59])
def test_future_records_do_not_change_earlier_cutoff_outputs(
    engine, seed: int, cutoff_offset: int
):
    report = _generate(engine, seed)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        cutoff = metadata.period_start + timedelta(days=cutoff_offset)

        before_forecasts = get_forecasts(
            session, report.dataset_id, as_of_date=cutoff
        ).model_dump()
        before_risks = get_stockout_risks(
            session, report.dataset_id, as_of_date=cutoff
        ).model_dump()
        before_optimization = get_transfer_optimization(
            session, report.dataset_id, as_of_date=cutoff
        ).model_dump()
        before_positions = get_inventory_positions(
            session,
            report.dataset_id,
            get_forecasts(
                session, report.dataset_id, as_of_date=cutoff
            ).forecasts,
            as_of_date=cutoff,
        ).model_dump()

        future_demand = session.scalars(
            select(DailyConsumption)
            .where(
                DailyConsumption.dataset_id == report.dataset_id,
                DailyConsumption.consumption_date > cutoff,
            )
            .order_by(DailyConsumption.consumption_date)
        ).first()
        future_movement = session.scalars(
            select(InventoryMovement)
            .where(
                InventoryMovement.dataset_id == report.dataset_id,
                InventoryMovement.movement_date > cutoff,
            )
            .order_by(InventoryMovement.movement_date)
        ).first()
        future_batch = session.scalars(
            select(InventoryBatch)
            .where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.received_on > cutoff,
            )
            .order_by(InventoryBatch.received_on)
        ).first()
        future_receipt_order = session.scalars(
            select(PurchaseOrder)
            .where(
                PurchaseOrder.dataset_id == report.dataset_id,
                PurchaseOrder.ordered_on <= cutoff,
                PurchaseOrder.received_on > cutoff,
            )
            .order_by(PurchaseOrder.received_on)
        ).first()
        assert future_demand is not None
        assert future_movement is not None
        assert future_batch is not None
        assert future_receipt_order is not None

        before_snapshot = build_point_in_time_snapshot(
            session, report.dataset_id, cutoff
        )
        as_of_order = next(
            order
            for order in before_snapshot.orders
            if order.id == future_receipt_order.id
        )
        assert as_of_order.status == "open"
        assert as_of_order.received_on is None

        future_demand.quantity_requested += 1000
        future_demand.quantity_fulfilled = 0
        append_knowledge_version(
            session,
            "demand",
            future_demand,
            event_type="corrected",
            effective_at=end_of_day(future_demand.consumption_date),
            recorded_at=end_of_day(future_demand.consumption_date),
            idempotency_key=f"test-demand-correction-{future_demand.consumption_date}",
        )
        future_movement.quantity += 1
        append_knowledge_version(
            session,
            "movement",
            future_movement,
            event_type="corrected",
            effective_at=end_of_day(future_movement.movement_date),
            recorded_at=end_of_day(future_movement.movement_date),
            idempotency_key=f"test-movement-correction-{future_movement.id}",
        )
        future_batch.quantity_on_hand += 1000
        known_batch = session.scalars(
            select(InventoryBatch)
            .where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.received_on <= cutoff,
            )
            .order_by(InventoryBatch.id)
        ).first()
        assert known_batch is not None
        known_batch.quantity_on_hand += 1000
        original_received_on = future_receipt_order.received_on
        future_receipt_order.received_on += timedelta(days=1)
        append_purchase_order_event(
            session,
            future_receipt_order,
            event_type="receipt_corrected",
            effective_at=end_of_day(future_receipt_order.received_on),
            recorded_at=datetime.now(timezone.utc),
            idempotency_key=f"test-po-receipt-correction-{future_receipt_order.id}",
        )
        assert future_receipt_order.received_on > original_received_on

        next_sequence = (
            session.scalar(
                select(func.max(InventoryReservationEvent.batch_sequence)).where(
                    InventoryReservationEvent.dataset_id == report.dataset_id,
                    InventoryReservationEvent.batch_id == known_batch.id,
                )
            )
            or 0
        ) + 1
        event_date = cutoff + timedelta(days=1)
        effective_at = datetime.combine(
            event_date, time.max, tzinfo=timezone.utc
        ).isoformat(timespec="microseconds")
        session.add(
            InventoryReservationEvent(
                id=f"pit-future-{uuid4().hex}",
                dataset_id=report.dataset_id,
                batch_id=known_batch.id,
                facility_id=known_batch.facility_id,
                medicine_id=known_batch.medicine_id,
                reservation_id=f"pit-future-reservation-{uuid4().hex}",
                event_type="reserve",
                quantity=1,
                effective_at=effective_at,
                effective_date=event_date,
                recorded_at=datetime.now(timezone.utc).isoformat(
                    timespec="microseconds"
                ),
                batch_sequence=next_sequence,
                idempotency_key=f"pit-future-key-{uuid4().hex}",
                reason="synthetic_generation",
                is_synthetic=True,
            )
        )
        session.commit()

        after_forecasts = get_forecasts(
            session, report.dataset_id, as_of_date=cutoff
        ).model_dump()
        after_risks = get_stockout_risks(
            session, report.dataset_id, as_of_date=cutoff
        ).model_dump()
        after_optimization = get_transfer_optimization(
            session, report.dataset_id, as_of_date=cutoff
        ).model_dump()
        after_positions = get_inventory_positions(
            session,
            report.dataset_id,
            get_forecasts(
                session, report.dataset_id, as_of_date=cutoff
            ).forecasts,
            as_of_date=cutoff,
        ).model_dump()

    assert after_forecasts == before_forecasts
    assert after_risks == before_risks
    assert after_positions == before_positions
    assert after_optimization == before_optimization


def test_malformed_reservation_timestamp_fails_before_cutoff_filtering(engine):
    report = _generate(engine, 42)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        cutoff = metadata.period_start + timedelta(days=30)
        batch = session.scalars(
            select(InventoryBatch)
            .where(InventoryBatch.dataset_id == report.dataset_id)
            .order_by(InventoryBatch.id)
        ).first()
        assert batch is not None
        sequence = (
            session.scalar(
                select(func.max(InventoryReservationEvent.batch_sequence)).where(
                    InventoryReservationEvent.dataset_id == report.dataset_id,
                    InventoryReservationEvent.batch_id == batch.id,
                )
            )
            or 0
        )
        session.add(
            InventoryReservationEvent(
                id=f"malformed-effective-{uuid4().hex}",
                dataset_id=report.dataset_id,
                batch_id=batch.id,
                facility_id=batch.facility_id,
                medicine_id=batch.medicine_id,
                reservation_id=f"malformed-reservation-{uuid4().hex}",
                event_type="reserve",
                quantity=1,
                effective_at=end_of_day(cutoff + timedelta(days=1)).isoformat(
                    timespec="microseconds"
                ),
                effective_date=cutoff,
                recorded_at=end_of_day(cutoff).isoformat(timespec="microseconds"),
                batch_sequence=sequence + 1,
                idempotency_key=f"malformed-key-{uuid4().hex}",
                reason="synthetic_generation",
                is_synthetic=True,
            )
        )
        session.flush()
        with pytest.raises(
            PointInTimeDataUnavailable,
            match="Reservation history failed temporal validation",
        ):
            build_point_in_time_snapshot(session, report.dataset_id, cutoff)
        session.rollback()


def test_coverage_manifests_recorded_after_cutoff_fail_closed(engine):
    report = _generate(engine, 43)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        cutoff = metadata.period_start + timedelta(days=30)
        knowledge = session.get(DatasetKnowledgeHistory, report.dataset_id)
        reservation_coverage = session.get(
            DatasetReservationHistory, report.dataset_id
        )
        assert knowledge is not None
        assert reservation_coverage is not None
        knowledge.recorded_at = end_of_day(cutoff + timedelta(days=1)).isoformat(
            timespec="microseconds"
        )
        session.flush()
        with pytest.raises(
            PointInTimeDataUnavailable,
            match="Knowledge-time history",
        ):
            build_point_in_time_snapshot(session, report.dataset_id, cutoff)
        session.rollback()

        reservation_coverage.recorded_at = end_of_day(
            cutoff + timedelta(days=1)
        ).isoformat(timespec="microseconds")
        session.flush()
        with pytest.raises(
            PointInTimeDataUnavailable,
            match="Reservation history",
        ):
            build_point_in_time_snapshot(session, report.dataset_id, cutoff)
        session.rollback()


def test_malformed_coverage_timestamp_is_explicitly_unavailable(engine):
    report = _generate(engine, 44)
    with Session(engine) as session:
        coverage = session.get(DatasetReservationHistory, report.dataset_id)
        knowledge = session.get(DatasetKnowledgeHistory, report.dataset_id)
        assert coverage is not None
        assert knowledge is not None
        coverage.recorded_at = "not-a-timestamp"
        session.flush()
        cutoff = session.get(DatasetMetadata, report.dataset_id)
        assert cutoff is not None
        with pytest.raises(
            PointInTimeDataUnavailable,
            match="Reservation coverage",
        ):
            build_point_in_time_snapshot(
                session,
                report.dataset_id,
                cutoff.period_start + timedelta(days=30),
            )
        session.rollback()

        knowledge.recorded_at = "not-a-timestamp"
        session.flush()
        with pytest.raises(
            PointInTimeDataUnavailable,
            match="recorded-time evidence",
        ):
            build_point_in_time_snapshot(
                session,
                report.dataset_id,
                session.get(DatasetMetadata, report.dataset_id).period_start
                + timedelta(days=30),
            )


def test_backdated_reservation_is_hidden_until_its_recorded_time(engine):
    report = _generate(engine, 47)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        cutoff = metadata.period_start + timedelta(days=30)
        snapshot = build_point_in_time_snapshot(session, report.dataset_id, cutoff)
        batch = next(
            item
            for item in snapshot.batches
            if item.quantity_on_hand > item.quantity_reserved
            and item.expires_on >= cutoff
        )
        before = get_batch_reservation_balance(
            session, report.dataset_id, batch.id, cutoff
        )
        sequence = (
            session.scalar(
                select(func.max(InventoryReservationEvent.batch_sequence)).where(
                    InventoryReservationEvent.dataset_id == report.dataset_id,
                    InventoryReservationEvent.batch_id == batch.id,
                )
            )
            or 0
        ) + 1
        event_recorded_at = end_of_day(cutoff + timedelta(days=1))
        event = InventoryReservationEvent(
            id=f"knowledge-time-late-{uuid4().hex}",
            dataset_id=report.dataset_id,
            batch_id=batch.id,
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            reservation_id=f"knowledge-time-late-reservation-{uuid4().hex}",
            event_type="reserve",
            quantity=1,
            effective_at=end_of_day(cutoff).isoformat(timespec="microseconds"),
            effective_date=cutoff,
            recorded_at=event_recorded_at.isoformat(timespec="microseconds"),
            batch_sequence=sequence,
            idempotency_key=f"knowledge-time-late-key-{uuid4().hex}",
            reason="synthetic_generation",
            is_synthetic=True,
        )
        session.add(event)
        session.commit()

        still_before = get_batch_reservation_balance(
            session, report.dataset_id, batch.id, cutoff
        )
        known_later = get_batch_reservation_balance(
            session,
            report.dataset_id,
            batch.id,
            cutoff + timedelta(days=2),
        )

    assert still_before.reserved_quantity == before.reserved_quantity
    assert known_later.reserved_quantity == before.reserved_quantity + 1


def test_purchase_order_changes_are_replayed_only_when_known(engine):
    report = _generate(engine, 48)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        cutoff = metadata.period_start + timedelta(days=30)
        source_batch = session.scalars(
            select(InventoryBatch)
            .where(InventoryBatch.dataset_id == report.dataset_id)
            .order_by(InventoryBatch.id)
        ).first()
        assert source_batch is not None
        scheduled_order = PurchaseOrder(
            id=f"{report.dataset_id}-knowledge-schedule-po",
            dataset_id=report.dataset_id,
            facility_id=source_batch.facility_id,
            supplier_id=source_batch.supplier_id,
            medicine_id=source_batch.medicine_id,
            quantity_unit=source_batch.quantity_unit,
            quantity_ordered=10,
            ordered_on=cutoff,
            expected_on=cutoff + timedelta(days=10),
            status="open",
            is_synthetic=True,
        )
        cancelled_order = PurchaseOrder(
            id=f"{report.dataset_id}-knowledge-cancel-po",
            dataset_id=report.dataset_id,
            facility_id=source_batch.facility_id,
            supplier_id=source_batch.supplier_id,
            medicine_id=source_batch.medicine_id,
            quantity_unit=source_batch.quantity_unit,
            quantity_ordered=12,
            ordered_on=cutoff,
            expected_on=cutoff + timedelta(days=12),
            status="open",
            is_synthetic=True,
        )
        session.add_all([scheduled_order, cancelled_order])
        session.flush()
        append_purchase_order_event(
            session,
            scheduled_order,
            event_type="created",
            effective_at=end_of_day(cutoff),
            recorded_at=end_of_day(cutoff),
            idempotency_key=f"created-{scheduled_order.id}",
        )
        append_purchase_order_event(
            session,
            cancelled_order,
            event_type="created",
            effective_at=end_of_day(cutoff),
            recorded_at=end_of_day(cutoff),
            idempotency_key=f"created-{cancelled_order.id}",
        )
        initial = build_point_in_time_snapshot(session, report.dataset_id, cutoff)
        original_scheduled = next(
            item for item in initial.orders if item.id == scheduled_order.id
        )
        original_cancelled = next(
            item for item in initial.orders if item.id == cancelled_order.id
        )
        effective_at = end_of_day(cutoff + timedelta(days=1))
        recorded_at = end_of_day(cutoff + timedelta(days=2))

        scheduled_order.expected_on += timedelta(days=1)
        schedule_event = append_purchase_order_event(
            session,
            scheduled_order,
            event_type="schedule_changed",
            effective_at=effective_at,
            recorded_at=recorded_at,
            idempotency_key=f"schedule-change-{scheduled_order.id}",
        )
        assert (
            append_purchase_order_event(
                session,
                scheduled_order,
                event_type="schedule_changed",
                effective_at=effective_at,
                recorded_at=recorded_at,
                idempotency_key=f"schedule-change-{scheduled_order.id}",
            ).id
            == schedule_event.id
        )
        scheduled_order.expected_on += timedelta(days=1)
        with pytest.raises(KnowledgeHistoryError, match="different event"):
            append_purchase_order_event(
                session,
                scheduled_order,
                event_type="schedule_changed",
                effective_at=effective_at,
                recorded_at=recorded_at,
                idempotency_key=f"schedule-change-{scheduled_order.id}",
            )
        scheduled_order.expected_on -= timedelta(days=1)
        scheduled_order.quantity_ordered += 1
        append_purchase_order_event(
            session,
            scheduled_order,
            event_type="quantity_changed",
            effective_at=effective_at + timedelta(days=1),
            recorded_at=recorded_at + timedelta(days=1),
            idempotency_key=f"quantity-change-{scheduled_order.id}",
        )
        cancelled_order.status = "cancelled"
        append_purchase_order_event(
            session,
            cancelled_order,
            event_type="cancelled",
            effective_at=effective_at,
            recorded_at=recorded_at,
            idempotency_key=f"cancel-order-{cancelled_order.id}",
        )
        session.commit()

        after = build_point_in_time_snapshot(session, report.dataset_id, cutoff)
        current_schedule = next(
            item for item in after.orders if item.id == scheduled_order.id
        )
        current_cancelled = next(
            item for item in after.orders if item.id == cancelled_order.id
        )
        assert current_schedule == original_scheduled
        assert current_cancelled == original_cancelled


def test_unversioned_mutable_source_fails_closed(engine):
        report = _generate(engine, 49)
        with Session(engine) as session:
            metadata = session.get(DatasetMetadata, report.dataset_id)
            assert metadata is not None
            cutoff = metadata.period_start + timedelta(days=30)
            demand = session.scalars(
                select(DailyConsumption)
                .where(DailyConsumption.dataset_id == report.dataset_id)
                .order_by(DailyConsumption.consumption_date)
            ).first()
            assert demand is not None
            demand.quantity_requested += 1
            session.commit()

            with pytest.raises(
                PointInTimeDataUnavailable,
                match="Current demand state has no matching append-only knowledge version",
            ):
                build_point_in_time_snapshot(session, report.dataset_id, cutoff)


def test_missing_historical_coverage_is_reported_not_zeroed(engine):
    report = _generate(engine, 45)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        cutoff = metadata.period_start + timedelta(days=30)
        session.delete(
            session.get(DatasetReservationHistory, report.dataset_id)
        )
        session.commit()

        with pytest.raises(
            PointInTimeDataUnavailable, match="Reservation history is unavailable"
        ):
            get_forecasts(session, report.dataset_id, as_of_date=cutoff)

        # Current-state callers retain their existing non-historical behavior.
        current = get_forecasts(session, report.dataset_id)
        assert current.as_of_date == metadata.as_of_date
        assert all(
            item.historical_observations == metadata.historical_days
            for item in current.forecasts
        )


def test_missing_movement_history_is_reported_as_unavailable(engine):
    report = _generate(engine, 46)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        cutoff = metadata.period_start + timedelta(days=30)
        batch = session.scalars(
            select(InventoryBatch)
            .where(
                InventoryBatch.dataset_id == report.dataset_id,
                InventoryBatch.received_on <= cutoff,
            )
            .order_by(InventoryBatch.id)
        ).first()
        assert batch is not None
        movement = session.scalars(
            select(InventoryMovement).where(
                InventoryMovement.dataset_id == report.dataset_id,
                InventoryMovement.batch_id == batch.id,
                InventoryMovement.movement_type.in_(("opening", "receipt")),
            )
        ).first()
        assert movement is not None
        session.delete(movement)
        session.commit()

        with pytest.raises(
            PointInTimeDataUnavailable,
            match="movement history is incomplete|Issue movements|Opening/receipt",
        ):
            build_point_in_time_snapshot(session, report.dataset_id, cutoff)

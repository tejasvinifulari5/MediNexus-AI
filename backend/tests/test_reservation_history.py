from datetime import date, datetime, time, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event as sqlalchemy_event, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.models import (
    DatasetMetadata,
    DatasetReservationHistory,
    Facility,
    InventoryBatch,
    InventoryMovement,
    InventoryReservationEvent,
    Medicine,
    Supplier,
)
from app.services.reservation_history import (
    ReservationHistoryError,
    ReservationHistoryUnavailable,
    append_release_event,
    append_reserve_event,
    get_batch_reservation_balance,
    get_reservation_outstanding_quantity,
    validate_reservation_history,
)
from app.services.knowledge_history import append_knowledge_version, end_of_day
from app.services.synthetic_data_generator import generate_dataset


def _config(seed=42):
    return GeneratorConfig(
        seed=seed,
        facility_count=2,
        medicine_count=2,
        supplier_count=1,
        historical_days=30,
        as_of_date=date.today(),
    )


def _create_context(engine, seed=42, received_offset=0):
    config = _config(seed)
    report = generate_dataset(engine, config)
    batch_id = f"{report.dataset_id}-reservation-test-batch"
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        facility = session.scalars(
            select(Facility)
            .where(Facility.dataset_id == report.dataset_id)
            .order_by(Facility.id)
        ).first()
        medicine = session.scalars(
            select(Medicine)
            .where(Medicine.dataset_id == report.dataset_id)
            .order_by(Medicine.id)
        ).first()
        supplier = session.scalars(
            select(Supplier)
            .where(Supplier.dataset_id == report.dataset_id)
            .order_by(Supplier.id)
        ).first()
        assert metadata is not None
        assert facility is not None
        assert medicine is not None
        assert supplier is not None
        batch = InventoryBatch(
            id=batch_id,
            dataset_id=report.dataset_id,
            facility_id=facility.id,
            medicine_id=medicine.id,
            supplier_id=supplier.id,
            purchase_order_id=None,
            batch_code=f"RES-{report.dataset_id[-8:]}",
            received_on=metadata.period_start + timedelta(days=received_offset),
            expires_on=metadata.as_of_date + timedelta(days=30),
            quantity_unit=medicine.quantity_unit,
            quantity_received=100,
            quantity_on_hand=100,
            quantity_reserved=0,
            unit_cost=1.0,
            is_synthetic=True,
        )
        movement = InventoryMovement(
            id=f"{batch_id}-opening",
            dataset_id=report.dataset_id,
            batch_id=batch_id,
            facility_id=facility.id,
            medicine_id=medicine.id,
            movement_date=metadata.period_start + timedelta(days=received_offset),
            movement_type="opening",
            quantity=100,
            quantity_unit=medicine.quantity_unit,
            is_synthetic=True,
        )
        session.add_all([batch, movement])
        append_knowledge_version(
            session,
            "batch",
            batch,
            event_type="received",
            effective_at=end_of_day(batch.received_on),
            recorded_at=end_of_day(batch.received_on),
            idempotency_key=f"reservation-context-batch-{batch_id}",
        )
        append_knowledge_version(
            session,
            "movement",
            movement,
            event_type="recorded",
            effective_at=end_of_day(movement.movement_date),
            recorded_at=end_of_day(movement.movement_date),
            idempotency_key=f"reservation-context-movement-{batch_id}",
        )
        session.commit()
    return report.dataset_id, batch_id


def _create_persisted_event(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        event = append_reserve_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="immutable-test-reservation",
            quantity=2,
            effective_date=metadata.as_of_date,
            idempotency_key="immutable-test-key",
        )
        session.commit()
        return dataset_id, batch_id, event.id


def _run_concurrent_reservations(engine, dataset_id, batch_id, effective_date, payloads):
    barrier = Barrier(len(payloads))

    def synchronize_before_batch_lock(
        connection, cursor, statement, parameters, context, executemany
    ):
        if "SET quantity_reserved=inventory_batches.quantity_reserved" in statement:
            barrier.wait(timeout=15)

    sqlalchemy_event.listen(
        engine, "before_cursor_execute", synchronize_before_batch_lock
    )

    def reserve(payload):
        try:
            with Session(engine) as session:
                event = append_reserve_event(
                    session,
                    dataset_id=dataset_id,
                    batch_id=batch_id,
                    effective_date=effective_date,
                    **payload,
                )
                session.commit()
                return ("committed", event.id)
        except ReservationHistoryError as error:
            return ("rejected", str(error))

    try:
        with ThreadPoolExecutor(max_workers=len(payloads)) as executor:
            return list(executor.map(reserve, payloads))
    finally:
        sqlalchemy_event.remove(
            engine, "before_cursor_execute", synchronize_before_batch_lock
        )


def _event(
    dataset_id,
    batch_id,
    facility_id,
    medicine_id,
    *,
    sequence,
    event_type,
    reservation_id,
    quantity,
    effective_date,
):
    timestamp = datetime.combine(
        effective_date, time.max, tzinfo=timezone.utc
    ).isoformat(timespec="microseconds")
    return InventoryReservationEvent(
        id=f"{batch_id}-manual-event-{sequence}",
        dataset_id=dataset_id,
        batch_id=batch_id,
        facility_id=facility_id,
        medicine_id=medicine_id,
        reservation_id=reservation_id,
        event_type=event_type,
        quantity=quantity,
        effective_at=timestamp,
        effective_date=effective_date,
        recorded_at=timestamp,
        batch_sequence=sequence,
        idempotency_key=f"{batch_id}-manual-key-{sequence}",
        reason="synthetic_generation",
        is_synthetic=True,
    )


def test_reconstructs_reserve_reserve_partial_release_at_historical_cutoffs(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None
        first_date = metadata.period_start + timedelta(days=5)
        second_date = first_date + timedelta(days=1)
        third_date = second_date + timedelta(days=1)
        session.add_all(
            [
                _event(
                    dataset_id,
                    batch_id,
                    batch.facility_id,
                    batch.medicine_id,
                    sequence=1,
                    event_type="reserve",
                    reservation_id="reservation-a",
                    quantity=20,
                    effective_date=first_date,
                ),
                _event(
                    dataset_id,
                    batch_id,
                    batch.facility_id,
                    batch.medicine_id,
                    sequence=2,
                    event_type="reserve",
                    reservation_id="reservation-b",
                    quantity=10,
                    effective_date=second_date,
                ),
                _event(
                    dataset_id,
                    batch_id,
                    batch.facility_id,
                    batch.medicine_id,
                    sequence=3,
                    event_type="release",
                    reservation_id="reservation-a",
                    quantity=5,
                    effective_date=third_date,
                ),
            ]
        )
        batch.quantity_reserved = 25
        session.commit()

        before = get_batch_reservation_balance(
            session, dataset_id, batch_id, first_date - timedelta(days=1)
        )
        after_first = get_batch_reservation_balance(
            session, dataset_id, batch_id, first_date
        )
        after_second = get_batch_reservation_balance(
            session, dataset_id, batch_id, second_date
        )
        after_release = get_batch_reservation_balance(
            session, dataset_id, batch_id, third_date
        )
        assert (before.reserved_quantity, before.available_quantity) == (0, 100)
        assert (after_first.reserved_quantity, after_first.available_quantity) == (20, 80)
        assert (after_second.reserved_quantity, after_second.available_quantity) == (30, 70)
        assert (after_release.reserved_quantity, after_release.available_quantity) == (25, 75)
        assert get_reservation_outstanding_quantity(
            session, dataset_id, batch_id, "reservation-a", third_date
        ) == 15
        assert get_reservation_outstanding_quantity(
            session, dataset_id, batch_id, "reservation-b", third_date
        ) == 10
        assert validate_reservation_history(session, dataset_id)


def test_batch_has_zero_on_hand_before_its_receipt_date(engine):
    dataset_id, batch_id = _create_context(engine, received_offset=5)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None

        balance = get_batch_reservation_balance(
            session,
            dataset_id,
            batch_id,
            metadata.period_start + timedelta(days=2),
        )
        assert balance.on_hand_quantity == 0
        assert balance.reserved_quantity == 0
        assert balance.available_quantity == 0


def test_append_service_reserves_and_partially_releases_transactionally(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        first = append_reserve_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="reservation-a",
            quantity=20,
            effective_date=metadata.as_of_date,
            idempotency_key="reserve-a-20",
        )
        second = append_reserve_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="reservation-b",
            quantity=10,
            effective_date=metadata.as_of_date,
            idempotency_key="reserve-b-10",
        )
        release = append_release_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="reservation-a",
            quantity=5,
            effective_date=metadata.as_of_date,
            idempotency_key="release-a-5",
        )
        session.commit()
        balance = get_batch_reservation_balance(
            session, dataset_id, batch_id, metadata.as_of_date
        )
        assert (first.batch_sequence, second.batch_sequence, release.batch_sequence) == (1, 2, 3)
        assert balance.reserved_quantity == 25
        assert balance.available_quantity == 75
        assert balance.outstanding_by_reservation == {
            "reservation-a": 15,
            "reservation-b": 10,
        }


def test_closed_reservation_identifier_cannot_be_reopened(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        append_reserve_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="closed-reservation",
            quantity=20,
            effective_date=metadata.as_of_date,
            idempotency_key="closed-reservation-add",
        )
        append_release_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="closed-reservation",
            quantity=20,
            effective_date=metadata.as_of_date,
            idempotency_key="closed-reservation-release",
        )
        with pytest.raises(ReservationHistoryError, match="closed reservation"):
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="closed-reservation",
                quantity=1,
                effective_date=metadata.as_of_date,
                idempotency_key="closed-reservation-reopen",
            )
        session.rollback()


def test_flush_failure_rolls_back_event_and_aggregate_update(engine, monkeypatch):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None
        original_flush = session.flush
        flush_count = 0

        def fail_during_aggregate_flush(*args, **kwargs):
            nonlocal flush_count
            flush_count += 1
            if flush_count == 3:
                raise RuntimeError("injected flush failure")
            return original_flush(*args, **kwargs)

        monkeypatch.setattr(session, "flush", fail_during_aggregate_flush)
        with pytest.raises(RuntimeError, match="injected flush failure"):
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="rollback-reservation",
                quantity=20,
                effective_date=metadata.as_of_date,
                idempotency_key="rollback-event",
            )
        monkeypatch.setattr(session, "flush", original_flush)
        assert session.scalar(
            select(func.count()).where(
                InventoryReservationEvent.dataset_id == dataset_id,
                InventoryReservationEvent.batch_id == batch_id,
                InventoryReservationEvent.reservation_id == "rollback-reservation",
            )
        ) == 0
        assert batch.quantity_reserved == 0


def test_concurrent_reservations_cannot_exceed_on_hand(engine):
    dataset_id, batch_id = _create_context(engine)
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        connection.commit()
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        effective_date = metadata.as_of_date

    results = _run_concurrent_reservations(
        engine,
        dataset_id,
        batch_id,
        effective_date,
        [
            {
                "reservation_id": "concurrent-a",
                "quantity": 60,
                "idempotency_key": "concurrent-key-a",
            },
            {
                "reservation_id": "concurrent-b",
                "quantity": 60,
                "idempotency_key": "concurrent-key-b",
            },
        ],
    )
    assert sorted(result[0] for result in results) == ["committed", "rejected"]

    with Session(engine) as session:
        batch = session.get(InventoryBatch, batch_id)
        assert batch is not None
        balance = get_batch_reservation_balance(
            session, dataset_id, batch_id, effective_date
        )
        assert balance.reserved_quantity == batch.quantity_reserved == 60
        assert balance.reserved_quantity <= batch.quantity_on_hand == 100
        assert validate_reservation_history(session, dataset_id)


def test_concurrent_idempotency_retries_create_one_event(engine):
    dataset_id, batch_id = _create_context(engine)
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA journal_mode=WAL")
        connection.commit()
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        effective_date = metadata.as_of_date

    payload = {
        "reservation_id": "concurrent-retry",
        "quantity": 20,
        "idempotency_key": "concurrent-retry-key",
    }
    results = _run_concurrent_reservations(
        engine,
        dataset_id,
        batch_id,
        effective_date,
        [payload, payload],
    )
    assert sorted(result[0] for result in results) == ["committed", "rejected"]

    with Session(engine) as session:
        existing = append_reserve_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            effective_date=effective_date,
            **payload,
        )
        session.commit()
        assert session.scalar(
            select(func.count()).where(
                InventoryReservationEvent.dataset_id == dataset_id,
                InventoryReservationEvent.batch_id == batch_id,
                InventoryReservationEvent.idempotency_key
                == payload["idempotency_key"],
            )
        ) == 1
        assert get_batch_reservation_balance(
            session, dataset_id, batch_id, effective_date
        ).reserved_quantity == 20
        assert existing.id == next(
            result[1]
            for result in results
            if result[0] == "committed"
        )


def test_rejects_over_release_without_partial_write(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        append_reserve_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="reservation-a",
            quantity=20,
            effective_date=metadata.as_of_date,
            idempotency_key="reserve-a",
        )
        session.commit()
        before_count = session.scalar(
            select(func.count()).select_from(InventoryReservationEvent)
        )
        batch = session.get(InventoryBatch, batch_id)
        assert batch is not None
        before_reserved = batch.quantity_reserved
        with pytest.raises(ReservationHistoryError, match="exceeds the outstanding"):
            append_release_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="reservation-a",
                quantity=21,
                effective_date=metadata.as_of_date,
                idempotency_key="release-too-much",
            )
        assert session.scalar(
            select(func.count()).select_from(InventoryReservationEvent)
        ) == before_count
        assert batch.quantity_reserved == before_reserved


def test_rejects_over_reservation_and_insufficient_on_hand(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None
        append_reserve_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="reservation-a",
            quantity=25,
            effective_date=metadata.as_of_date,
            idempotency_key="reserve-25",
        )
        with pytest.raises(ReservationHistoryError, match="available on-hand"):
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="reservation-b",
                quantity=76,
                effective_date=metadata.as_of_date,
                idempotency_key="reserve-76",
            )
        assert batch.quantity_reserved == 25
        session.rollback()

    dataset_id, batch_id = _create_context(engine, seed=43)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None
        issue = InventoryMovement(
            id=f"{batch_id}-issue-95",
            dataset_id=dataset_id,
            batch_id=batch_id,
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            movement_date=metadata.as_of_date,
            movement_type="issue",
            quantity=95,
            quantity_unit=batch.quantity_unit,
            is_synthetic=True,
        )
        session.add(issue)
        append_knowledge_version(
            session,
            "movement",
            issue,
            event_type="recorded",
            effective_at=end_of_day(metadata.as_of_date),
            recorded_at=end_of_day(metadata.as_of_date),
            idempotency_key=f"reservation-issue-{batch_id}",
        )
        batch.quantity_on_hand = 5
        session.commit()
        with pytest.raises(ReservationHistoryError, match="available on-hand"):
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="reservation-small",
                quantity=6,
                effective_date=metadata.as_of_date,
                idempotency_key="reserve-6",
            )


def test_rejects_reservation_for_expired_batch(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None
        batch.expires_on = metadata.as_of_date - timedelta(days=1)
        session.commit()
        with pytest.raises(ReservationHistoryError, match="Expired batch"):
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="expired-reservation",
                quantity=1,
                effective_date=metadata.as_of_date,
                idempotency_key="reserve-expired",
            )


def test_same_timestamp_events_have_stable_batch_sequence(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        events = [
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="same-time-a",
                quantity=20,
                effective_date=metadata.as_of_date,
                idempotency_key="same-time-a",
            ),
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="same-time-b",
                quantity=10,
                effective_date=metadata.as_of_date,
                idempotency_key="same-time-b",
            ),
            append_release_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="same-time-a",
                quantity=5,
                effective_date=metadata.as_of_date,
                idempotency_key="same-time-release",
            ),
        ]
        session.commit()
        assert len({event.effective_at for event in events}) == 1
        assert [event.batch_sequence for event in events] == [1, 2, 3]
        assert get_batch_reservation_balance(
            session, dataset_id, batch_id, metadata.as_of_date
        ).reserved_quantity == 25


def test_idempotency_retry_returns_existing_without_double_count(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        kwargs = dict(
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="retry-reservation",
            quantity=20,
            effective_date=metadata.as_of_date,
            idempotency_key="retry-key",
        )
        first = append_reserve_event(session, **kwargs)
        retry = append_reserve_event(session, **kwargs)
        assert first.id == retry.id
        with pytest.raises(ReservationHistoryError, match="different event"):
            append_reserve_event(
                session,
                **{**kwargs, "quantity": 21},
            )
        assert get_batch_reservation_balance(
            session, dataset_id, batch_id, metadata.as_of_date
        ).reserved_quantity == 20


def test_database_rejects_duplicate_event_identifiers(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None
        event = append_reserve_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="unique-event-id",
            quantity=1,
            effective_date=metadata.as_of_date,
            idempotency_key="unique-event-idempotency",
        )
        session.flush()
        with pytest.raises(IntegrityError):
            session.execute(
                insert(InventoryReservationEvent).values(
                    id=event.id,
                    dataset_id=dataset_id,
                    batch_id=batch_id,
                    facility_id=batch.facility_id,
                    medicine_id=batch.medicine_id,
                    reservation_id="another-reservation",
                    event_type="reserve",
                    quantity=1,
                    effective_at=event.effective_at,
                    effective_date=event.effective_date,
                    recorded_at=event.recorded_at,
                    batch_sequence=2,
                    idempotency_key="another-idempotency-key",
                    reason="synthetic_generation",
                    is_synthetic=True,
                )
            )
        session.rollback()


def test_orm_update_of_reservation_event_is_rejected(engine):
    dataset_id, _, event_id = _create_persisted_event(engine)
    with Session(engine) as session:
        event = session.get(InventoryReservationEvent, event_id)
        assert event is not None
        event.reason = "cancelled"
        with pytest.raises(IntegrityError, match="append-only"):
            session.commit()
        session.rollback()
    with Session(engine) as session:
        event = session.get(InventoryReservationEvent, event_id)
        assert event is not None
        assert event.reason == "operator"
        assert event.dataset_id == dataset_id


def test_orm_delete_of_reservation_event_is_rejected(engine):
    _, _, event_id = _create_persisted_event(engine)
    with Session(engine) as session:
        event = session.get(InventoryReservationEvent, event_id)
        assert event is not None
        session.delete(event)
        with pytest.raises(IntegrityError, match="append-only"):
            session.commit()
        session.rollback()
    with Session(engine) as session:
        assert session.get(InventoryReservationEvent, event_id) is not None


def test_direct_sql_update_of_reservation_event_is_rejected(engine):
    _, _, event_id = _create_persisted_event(engine)
    with pytest.raises(IntegrityError, match="append-only"):
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE inventory_reservation_events "
                "SET reason='cancelled' WHERE id=?",
                (event_id,),
            )
    with Session(engine) as session:
        event = session.get(InventoryReservationEvent, event_id)
        assert event is not None
        assert event.reason == "operator"


def test_direct_sql_delete_of_reservation_event_is_rejected(engine):
    _, _, event_id = _create_persisted_event(engine)
    with pytest.raises(IntegrityError, match="append-only"):
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "DELETE FROM inventory_reservation_events WHERE id=?",
                (event_id,),
            )
    with Session(engine) as session:
        assert session.get(InventoryReservationEvent, event_id) is not None


def test_parent_cascade_cannot_delete_reservation_events(engine):
    dataset_id, _, event_id = _create_persisted_event(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        session.delete(metadata)
        with pytest.raises(
            IntegrityError, match="append-only|FOREIGN KEY constraint failed"
        ):
            session.commit()
        session.rollback()
    with Session(engine) as session:
        assert session.get(InventoryReservationEvent, event_id) is not None
        assert session.get(DatasetMetadata, dataset_id) is not None


def test_replace_conflict_cannot_mutate_reservation_events(engine):
    _, _, event_id = _create_persisted_event(engine)
    with Session(engine) as session:
        row = session.get(InventoryReservationEvent, event_id)
        assert row is not None
        values = (
            row.id,
            row.dataset_id,
            row.batch_id,
            row.facility_id,
            row.medicine_id,
            row.reservation_id,
            row.event_type,
            row.quantity,
            row.effective_at,
            row.effective_date.isoformat(),
            row.recorded_at,
            row.batch_sequence,
            row.idempotency_key,
            "cancelled",
            1,
        )
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA recursive_triggers=OFF")
        connection.commit()
        try:
            with pytest.raises(IntegrityError, match="append-only"):
                with connection.begin():
                    connection.exec_driver_sql(
                        "INSERT OR REPLACE INTO inventory_reservation_events "
                        "(id, dataset_id, batch_id, facility_id, medicine_id, "
                        "reservation_id, event_type, quantity, effective_at, "
                        "effective_date, recorded_at, batch_sequence, "
                        "idempotency_key, reason, is_synthetic) VALUES "
                        "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        values,
                    )
        finally:
            if connection.in_transaction():
                connection.rollback()
            connection.exec_driver_sql("PRAGMA recursive_triggers=ON")
            connection.commit()
    with Session(engine) as session:
        row = session.get(InventoryReservationEvent, event_id)
        assert row is not None
        assert row.reason == "operator"


def test_database_rejects_reservation_id_reuse_on_another_batch(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None
        second_batch_id = f"{batch_id}-second"
        second_batch = InventoryBatch(
            id=second_batch_id,
            dataset_id=dataset_id,
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            supplier_id=batch.supplier_id,
            purchase_order_id=None,
            batch_code=f"{batch.batch_code}-SECOND",
            received_on=metadata.period_start,
            expires_on=metadata.as_of_date + timedelta(days=30),
            quantity_unit=batch.quantity_unit,
            quantity_received=100,
            quantity_on_hand=100,
            quantity_reserved=0,
            unit_cost=1.0,
            is_synthetic=True,
        )
        movement = InventoryMovement(
            id=f"{second_batch_id}-opening",
            dataset_id=dataset_id,
            batch_id=second_batch_id,
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            movement_date=metadata.period_start,
            movement_type="opening",
            quantity=100,
            quantity_unit=batch.quantity_unit,
            is_synthetic=True,
        )
        session.add_all([second_batch, movement])
        session.commit()

        append_reserve_event(
            session,
            dataset_id=dataset_id,
            batch_id=batch_id,
            reservation_id="one-batch-only",
            quantity=2,
            effective_date=metadata.as_of_date,
            idempotency_key="one-batch-only-first",
        )
        session.commit()

        session.add(
            _event(
                dataset_id,
                second_batch_id,
                second_batch.facility_id,
                second_batch.medicine_id,
                sequence=1,
                event_type="reserve",
                reservation_id="one-batch-only",
                quantity=1,
                effective_date=metadata.as_of_date,
            )
        )
        with pytest.raises(IntegrityError, match="multiple batches"):
            session.flush()
        session.rollback()


def test_rejects_non_synthetic_and_mismatched_batch(engine):
    dataset_id, batch_id = _create_context(engine)
    other_dataset, other_batch_id = _create_context(engine, seed=44)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None
        with pytest.raises(ReservationHistoryError, match="Unknown synthetic inventory"):
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=other_batch_id,
                reservation_id="wrong-dataset",
                quantity=1,
                effective_date=metadata.as_of_date,
                idempotency_key="wrong-dataset",
            )

        batch.is_synthetic = False
        with pytest.raises(IntegrityError, match="ck_batch_is_synthetic"):
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="non-synthetic",
                quantity=1,
                effective_date=metadata.as_of_date,
                idempotency_key="non-synthetic",
            )
        session.rollback()
    assert other_dataset != dataset_id


def test_detects_mismatch_with_current_reserved_aggregate(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        batch = session.get(InventoryBatch, batch_id)
        assert metadata is not None
        assert batch is not None
        batch.quantity_reserved = 1
        session.flush()
        with pytest.raises(ReservationHistoryError, match="disagrees with current batch"):
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id="mismatch",
                quantity=1,
                effective_date=metadata.as_of_date,
                idempotency_key="mismatch",
            )
        session.rollback()


@pytest.mark.parametrize("seed", [42, 43, 44])
def test_application_rejects_backdated_reservation_corrections(engine, seed):
    dataset_id, batch_id = _create_context(engine, seed=seed)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        assert metadata is not None
        backdated = metadata.as_of_date - timedelta(days=1)
        with pytest.raises(
            ReservationHistoryError,
            match="effective on the dataset as-of date",
        ):
            append_reserve_event(
                session,
                dataset_id=dataset_id,
                batch_id=batch_id,
                reservation_id=f"unsupported-backdated-{seed}",
                quantity=1,
                effective_date=backdated,
                idempotency_key=f"unsupported-backdated-{seed}",
            )
        session.rollback()


def test_missing_or_out_of_range_coverage_is_explicit(engine):
    dataset_id, batch_id = _create_context(engine)
    with Session(engine) as session:
        coverage = session.get(DatasetReservationHistory, dataset_id)
        metadata = session.get(DatasetMetadata, dataset_id)
        assert coverage is not None
        assert metadata is not None
        with pytest.raises(ReservationHistoryUnavailable, match="requested date"):
            get_batch_reservation_balance(
                session,
                dataset_id,
                batch_id,
                coverage.complete_from_date - timedelta(days=1),
            )
        with pytest.raises(ReservationHistoryUnavailable, match="requested date"):
            get_batch_reservation_balance(
                session,
                dataset_id,
                batch_id,
                coverage.complete_through_date + timedelta(days=1),
            )
        session.delete(coverage)
        session.flush()
        with pytest.raises(ReservationHistoryUnavailable, match="unavailable"):
            get_batch_reservation_balance(
                session, dataset_id, batch_id, metadata.as_of_date
            )


def test_generated_events_are_deterministic_for_fixed_seed(engine):
    config = _config()
    report = generate_dataset(engine, config)
    with Session(engine) as session:
        first = session.scalars(
            select(InventoryReservationEvent)
            .where(InventoryReservationEvent.dataset_id == report.dataset_id)
            .order_by(
                InventoryReservationEvent.batch_id,
                InventoryReservationEvent.batch_sequence,
            )
        ).all()
        first_snapshot = [
            (
                event.id,
                event.batch_id,
                event.reservation_id,
                event.event_type,
                event.quantity,
                event.effective_at,
                event.effective_date,
                event.batch_sequence,
                event.idempotency_key,
            )
            for event in first
        ]

    generate_dataset(engine, config)
    with Session(engine) as session:
        second = session.scalars(
            select(InventoryReservationEvent)
            .where(InventoryReservationEvent.dataset_id == report.dataset_id)
            .order_by(
                InventoryReservationEvent.batch_id,
                InventoryReservationEvent.batch_sequence,
            )
        ).all()
        second_snapshot = [
            (
                event.id,
                event.batch_id,
                event.reservation_id,
                event.event_type,
                event.quantity,
                event.effective_at,
                event.effective_date,
                event.batch_sequence,
                event.idempotency_key,
            )
            for event in second
        ]
    assert first_snapshot
    assert first_snapshot == second_snapshot

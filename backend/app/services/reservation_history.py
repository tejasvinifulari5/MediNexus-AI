from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
import sqlite3
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm import Session

from app.models import (
    DatasetMetadata,
    DatasetKnowledgeHistory,
    DatasetReservationHistory,
    InventoryBatch,
    InventoryMovement,
    InventoryReservationEvent,
)
from app.services.knowledge_history import (
    KnowledgeHistoryError,
    deserialize_payload,
    events_known_at,
    parse_utc_timestamp,
)


class ReservationHistoryError(ValueError):
    pass


class ReservationHistoryUnavailable(LookupError):
    pass


def _is_sqlite_lock_error(error: OperationalError) -> bool:
    code = getattr(error.orig, "sqlite_errorcode", None)
    return isinstance(code, int) and code & 0xFF in (
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    )


@dataclass(frozen=True)
class ReservationBalance:
    dataset_id: str
    batch_id: str
    cutoff_date: date
    on_hand_quantity: int
    reserved_quantity: int
    available_quantity: int
    outstanding_by_reservation: dict[str, int]


def _end_of_day_timestamp(value: date) -> str:
    timestamp = datetime.combine(value, time.max, tzinfo=timezone.utc)
    return timestamp.isoformat(timespec="microseconds")


def _get_coverage(
    session: Session, dataset_id: str, cutoff_date: date
) -> DatasetReservationHistory:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None or not metadata.is_synthetic:
        raise ReservationHistoryUnavailable(
            "Reservation history is unavailable for this dataset"
        )
    coverage = session.get(DatasetReservationHistory, dataset_id)
    knowledge = session.get(DatasetKnowledgeHistory, dataset_id)
    if coverage is None or not coverage.is_synthetic:
        raise ReservationHistoryUnavailable(
            "Reservation history is unavailable for this dataset"
        )
    if not coverage.complete_from_date <= cutoff_date <= coverage.complete_through_date:
        raise ReservationHistoryUnavailable(
            "Reservation history is unavailable for the requested date"
        )
    try:
        coverage_recorded_at = parse_utc_timestamp(coverage.recorded_at)
    except KnowledgeHistoryError as error:
        raise ReservationHistoryUnavailable(
            "Reservation coverage has invalid recorded-time evidence"
        ) from error
    cutoff_recorded_at = datetime.combine(
        cutoff_date, time.max, tzinfo=timezone.utc
    )
    if coverage_recorded_at > cutoff_recorded_at:
        raise ReservationHistoryUnavailable(
            "Reservation coverage was recorded after the requested cutoff"
        )
    if (
        knowledge is None
        or not knowledge.is_synthetic
        or not knowledge.complete_from_date
        <= cutoff_date
        <= knowledge.complete_through_date
    ):
        raise ReservationHistoryUnavailable(
            "Knowledge-time history is unavailable for this dataset"
        )
    try:
        knowledge_recorded_at = parse_utc_timestamp(knowledge.recorded_at)
    except KnowledgeHistoryError as error:
        raise ReservationHistoryUnavailable(
            "Knowledge coverage has invalid recorded-time evidence"
        ) from error
    if knowledge_recorded_at > cutoff_recorded_at:
        raise ReservationHistoryUnavailable(
            "Knowledge coverage was recorded after the requested cutoff"
        )
    if knowledge_recorded_at < datetime.combine(
        knowledge.complete_from_date, time.min, tzinfo=timezone.utc
    ):
        raise ReservationHistoryUnavailable(
            "Knowledge coverage predates its declared complete-from date"
        )
    return coverage


def _get_batch(
    session: Session, dataset_id: str, batch_id: str
) -> InventoryBatch:
    batch = session.get(InventoryBatch, batch_id)
    if (
        batch is None
        or batch.dataset_id != dataset_id
        or not batch.is_synthetic
    ):
        raise ReservationHistoryError("Unknown synthetic inventory batch")
    return batch


def _on_hand_at(
    session: Session, dataset_id: str, batch_id: str, cutoff_date: date
) -> int:
    batch = _get_batch(session, dataset_id, batch_id)
    try:
        movement_events = events_known_at(
            session, dataset_id, "movement", cutoff_date
        )
    except KnowledgeHistoryError as error:
        raise ReservationHistoryError(
            f"Inventory movement knowledge history is invalid for batch {batch_id}"
        ) from error
    movements = [
        deserialize_payload(event.payload_json)
        for event in movement_events.values()
        if event.entity_id
        and deserialize_payload(event.payload_json).get("batch_id") == batch_id
    ]
    movements.sort(
        key=lambda movement: (
            str(movement["movement_date"]),
            str(movement["id"]),
        )
    )
    if not movements:
        if batch.received_on <= cutoff_date:
            raise ReservationHistoryError(
                f"Inventory movement history is missing for batch {batch_id}"
            )
        return 0

    quantity = 0
    for movement in movements:
        if not movement.get("is_synthetic"):
            raise ReservationHistoryError(
                f"Non-synthetic inventory movement found for batch {batch_id}"
            )
        movement_date = date.fromisoformat(str(movement["movement_date"]))
        if movement_date > cutoff_date:
            continue
        if movement["movement_type"] in ("opening", "receipt"):
            quantity += int(movement["quantity"])
        elif movement["movement_type"] in ("issue", "expiry"):
            quantity -= int(movement["quantity"])
        else:
            raise ReservationHistoryError(
                f"Unsupported inventory movement type for batch {batch_id}"
            )
        if quantity < 0:
            raise ReservationHistoryError(
                f"Inventory movement history overdraws batch {batch_id}"
            )
    return quantity


def apply_reservation_change(
    outstanding: dict[str, int],
    event_type: str,
    reservation_id: str,
    quantity: int,
    on_hand_quantity: int,
) -> int:
    if quantity <= 0:
        raise ReservationHistoryError("Reservation quantity must be positive")
    if event_type == "reserve":
        if reservation_id in outstanding and outstanding[reservation_id] == 0:
            raise ReservationHistoryError(
                "A closed reservation cannot be reopened"
            )
        reserved_before = sum(outstanding.values())
        if reserved_before + quantity > on_hand_quantity:
            raise ReservationHistoryError(
                "Reservation exceeds available on-hand stock"
            )
        outstanding[reservation_id] = (
            outstanding.get(reservation_id, 0) + quantity
        )
    elif event_type == "release":
        reserved_for_id = outstanding.get(reservation_id, 0)
        if quantity > reserved_for_id:
            raise ReservationHistoryError(
                "Release exceeds the outstanding reservation quantity"
            )
        outstanding[reservation_id] = reserved_for_id - quantity
    else:
        raise ReservationHistoryError("Unsupported reservation event type")

    reserved_after = sum(outstanding.values())
    if reserved_after > on_hand_quantity:
        raise ReservationHistoryError(
            "Reserved quantity exceeds on-hand stock"
        )
    return reserved_after


def _outstanding_at(
    session: Session,
    dataset_id: str,
    batch_id: str,
    cutoff_date: date,
    on_hand_quantity: int,
    recorded_cutoff: datetime,
) -> dict[str, int]:
    events = session.scalars(
        select(InventoryReservationEvent)
        .where(
            InventoryReservationEvent.dataset_id == dataset_id,
            InventoryReservationEvent.batch_id == batch_id,
            InventoryReservationEvent.effective_at
            <= _end_of_day_timestamp(cutoff_date),
        )
        .order_by(
            InventoryReservationEvent.effective_at,
            InventoryReservationEvent.batch_sequence,
        )
    ).all()
    outstanding: dict[str, int] = {}
    reservation_batches: dict[str, str] = {}
    on_hand_by_date: dict[date, int] = {}
    for event in events:
        if not event.is_synthetic:
            raise ReservationHistoryError(
                f"Non-synthetic reservation event found for batch {batch_id}"
            )
        try:
            if parse_utc_timestamp(event.recorded_at) > recorded_cutoff:
                continue
        except KnowledgeHistoryError as error:
            raise ReservationHistoryError(
                f"Invalid recorded timestamp on event {event.id}"
            ) from error
        previous_batch = reservation_batches.setdefault(
            event.reservation_id, event.batch_id
        )
        if previous_batch != event.batch_id:
            raise ReservationHistoryError(
                "Reservation ID is associated with more than one batch"
            )
        if event.effective_date not in on_hand_by_date:
            on_hand_by_date[event.effective_date] = _on_hand_at(
                session, dataset_id, batch_id, event.effective_date
            )
        apply_reservation_change(
            outstanding,
            event.event_type,
            event.reservation_id,
            event.quantity,
            on_hand_by_date[event.effective_date],
        )
    return outstanding


def get_batch_reservation_balance(
    session: Session,
    dataset_id: str,
    batch_id: str,
    cutoff_date: date,
    *,
    recorded_cutoff: datetime | None = None,
) -> ReservationBalance:
    validate_reservation_event_stream(session, dataset_id)
    _get_coverage(session, dataset_id, cutoff_date)
    batch = _get_batch(session, dataset_id, batch_id)
    try:
        batch_event = events_known_at(session, dataset_id, "batch", cutoff_date).get(
            batch_id
        )
    except KnowledgeHistoryError as error:
        raise ReservationHistoryError(
            f"Batch knowledge history is invalid for batch {batch_id}"
        ) from error
    if batch_event is None:
        if batch.received_on <= cutoff_date:
            raise ReservationHistoryError(
                f"Batch knowledge history is missing for batch {batch_id}"
            )
        return ReservationBalance(
            dataset_id=dataset_id,
            batch_id=batch_id,
            cutoff_date=cutoff_date,
            on_hand_quantity=0,
            reserved_quantity=0,
            available_quantity=0,
            outstanding_by_reservation={},
        )
    batch_state = deserialize_payload(batch_event.payload_json)
    on_hand = _on_hand_at(session, dataset_id, batch_id, cutoff_date)
    outstanding = _outstanding_at(
        session,
        dataset_id,
        batch_id,
        cutoff_date,
        on_hand,
        (
            recorded_cutoff.astimezone(timezone.utc)
            if recorded_cutoff is not None
            else datetime.combine(cutoff_date, time.max, tzinfo=timezone.utc)
        ),
    )
    reserved = sum(outstanding.values())
    if reserved > on_hand:
        raise ReservationHistoryError(
            f"Reserved quantity exceeds on-hand stock for batch {batch_id}"
        )
    expires_on = date.fromisoformat(str(batch_state["expires_on"]))
    available = 0 if cutoff_date > expires_on else on_hand - reserved
    return ReservationBalance(
        dataset_id=dataset_id,
        batch_id=batch_id,
        cutoff_date=cutoff_date,
        on_hand_quantity=on_hand,
        reserved_quantity=reserved,
        available_quantity=available,
        outstanding_by_reservation=outstanding,
    )


def validate_reservation_event_stream(
    session: Session,
    dataset_id: str,
) -> None:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None or not metadata.is_synthetic:
        raise ReservationHistoryError("Unknown synthetic dataset")
    coverage = session.get(DatasetReservationHistory, dataset_id)
    if coverage is None:
        event_count = session.scalar(
            select(func.count())
            .select_from(InventoryReservationEvent)
            .where(InventoryReservationEvent.dataset_id == dataset_id)
        ) or 0
        if event_count:
            raise ReservationHistoryUnavailable(
                "Reservation history is unavailable: events exist without declared coverage"
            )
        raise ReservationHistoryUnavailable(
            "Reservation history is unavailable for this dataset"
        )
    if not coverage.is_synthetic:
        raise ReservationHistoryError(
            "Reservation history coverage must be synthetic"
        )
    try:
        coverage_recorded_at = parse_utc_timestamp(coverage.recorded_at)
    except KnowledgeHistoryError as error:
        raise ReservationHistoryError(
            "Reservation history coverage has invalid recorded-time evidence"
        ) from error
    if coverage_recorded_at > datetime.combine(
        coverage.complete_through_date, time.max, tzinfo=timezone.utc
    ):
        raise ReservationHistoryError(
            "Reservation history coverage is recorded after its coverage period"
        )

    events = session.scalars(
        select(InventoryReservationEvent)
        .where(InventoryReservationEvent.dataset_id == dataset_id)
        .order_by(
            InventoryReservationEvent.effective_at,
            InventoryReservationEvent.batch_sequence,
        )
    ).all()
    seen_idempotency: set[str] = set()
    last_sequence: dict[str, int] = {}
    reservation_batches: dict[str, str] = {}
    for event in events:
        if not event.is_synthetic:
            raise ReservationHistoryError(
                "Reservation event is not marked synthetic"
            )
        if event.quantity <= 0:
            raise ReservationHistoryError(
                f"Reservation event {event.id} has nonpositive quantity"
            )
        if event.event_type not in {"reserve", "release"}:
            raise ReservationHistoryError(
                f"Reservation event {event.id} has unsupported event type"
            )
        try:
            effective_at = datetime.fromisoformat(event.effective_at)
        except (TypeError, ValueError) as error:
            raise ReservationHistoryError(
                f"Invalid effective timestamp on event {event.id}"
            ) from error
        if (
            effective_at.tzinfo is None
            or effective_at.utcoffset() != timezone.utc.utcoffset(effective_at)
            or effective_at.time() != time.max
            or effective_at.date() != event.effective_date
        ):
            raise ReservationHistoryError(
                f"Reservation event {event.id} has inconsistent effective time"
            )
        try:
            recorded_at = parse_utc_timestamp(event.recorded_at)
        except KnowledgeHistoryError as error:
            raise ReservationHistoryError(
                f"Invalid recorded timestamp on event {event.id}"
            ) from error
        if not (
            coverage.complete_from_date
            <= event.effective_date
            <= coverage.complete_through_date
        ):
            raise ReservationHistoryError(
                f"Event {event.id} falls outside declared history coverage"
            )
        if event.idempotency_key in seen_idempotency:
            raise ReservationHistoryError(
                "Duplicate reservation event idempotency key"
            )
        seen_idempotency.add(event.idempotency_key)
        if event.batch_sequence <= last_sequence.get(event.batch_id, 0):
            raise ReservationHistoryError(
                f"Reservation event ordering is invalid for batch {event.batch_id}"
            )
        last_sequence[event.batch_id] = event.batch_sequence
        previous_batch = reservation_batches.setdefault(
            event.reservation_id, event.batch_id
        )
        if previous_batch != event.batch_id:
            raise ReservationHistoryError(
                "Reservation ID is associated with more than one batch"
            )
        batch = session.get(InventoryBatch, event.batch_id)
        if (
            batch is None
            or batch.dataset_id != dataset_id
            or not batch.is_synthetic
            or event.facility_id != batch.facility_id
            or event.medicine_id != batch.medicine_id
        ):
            raise ReservationHistoryError(
                f"Reservation event {event.id} does not match its batch"
            )


def get_reservation_outstanding_quantity(
    session: Session,
    dataset_id: str,
    batch_id: str,
    reservation_id: str,
    cutoff_date: date,
) -> int:
    balance = get_batch_reservation_balance(
        session, dataset_id, batch_id, cutoff_date
    )
    return balance.outstanding_by_reservation.get(reservation_id, 0)


def _append_event(
    session: Session,
    *,
    dataset_id: str,
    batch_id: str,
    reservation_id: str,
    event_type: str,
    quantity: int,
    effective_date: date,
    idempotency_key: str,
    reason: str,
) -> InventoryReservationEvent:
    if not idempotency_key.strip():
        raise ReservationHistoryError("Idempotency key must not be empty")
    if len(idempotency_key) > 128 or len(reservation_id) > 120:
        raise ReservationHistoryError("Reservation identifier is too long")
    if not reservation_id.strip():
        raise ReservationHistoryError("Reservation ID must not be empty")
    if quantity <= 0:
        raise ReservationHistoryError("Reservation quantity must be positive")
    if session.get_bind().dialect.name != "sqlite":
        raise ReservationHistoryError(
            "Reservation writes require SQLite ledger protections"
        )
    if reason not in {
        "operator",
        "fulfilled",
        "cancelled",
        "expired",
        "synthetic_generation",
    }:
        raise ReservationHistoryError("Unsupported reservation event reason")

    timestamp = _end_of_day_timestamp(effective_date)
    try:
        with session.begin_nested():
            metadata = session.get(DatasetMetadata, dataset_id)
            if metadata is None or not metadata.is_synthetic:
                raise ReservationHistoryError("Unknown synthetic dataset")
            if effective_date != metadata.as_of_date:
                raise ReservationHistoryError(
                    "Reservation writes must be effective on the dataset as-of date"
                )
            coverage = _get_coverage(session, dataset_id, effective_date)

            def find_existing_event() -> InventoryReservationEvent | None:
                existing = session.scalar(
                    select(InventoryReservationEvent).where(
                        InventoryReservationEvent.dataset_id == dataset_id,
                        InventoryReservationEvent.idempotency_key == idempotency_key,
                    )
                )
                if existing is None:
                    return None
                same_payload = (
                    existing.batch_id == batch_id
                    and existing.reservation_id == reservation_id
                    and existing.event_type == event_type
                    and existing.quantity == quantity
                    and existing.effective_at == timestamp
                    and existing.reason == reason
                )
                if same_payload:
                    return existing
                raise ReservationHistoryError(
                    "Idempotency key was already used for a different event"
                )

            existing = find_existing_event()
            if existing is not None:
                return existing
            if effective_date < coverage.complete_through_date:
                raise ReservationHistoryError(
                    "Reservation events cannot be backdated into completed history"
                )

            lock_result = session.execute(
                update(InventoryBatch)
                .where(
                    InventoryBatch.dataset_id == dataset_id,
                    InventoryBatch.id == batch_id,
                    InventoryBatch.is_synthetic.is_(True),
                )
                .values(quantity_reserved=InventoryBatch.quantity_reserved)
                .execution_options(synchronize_session=False)
            )
            if lock_result.rowcount != 1:
                raise ReservationHistoryError("Unknown synthetic inventory batch")

            batch = session.get(InventoryBatch, batch_id)
            if batch is None:
                raise ReservationHistoryError("Unknown synthetic inventory batch")
            session.refresh(batch)
            if batch.dataset_id != dataset_id or not batch.is_synthetic:
                raise ReservationHistoryError("Unknown synthetic inventory batch")
            if batch.received_on > effective_date:
                raise ReservationHistoryError(
                    "Reservation event is outside the batch eligibility dates"
                )
            if event_type == "reserve" and batch.expires_on < effective_date:
                raise ReservationHistoryError("Expired batch cannot be reserved")

            existing = find_existing_event()
            if existing is not None:
                return existing
            if session.scalar(
                select(func.count())
                .select_from(InventoryReservationEvent)
                .where(
                    InventoryReservationEvent.dataset_id == dataset_id,
                    InventoryReservationEvent.reservation_id == reservation_id,
                    InventoryReservationEvent.batch_id != batch_id,
                )
            ):
                raise ReservationHistoryError(
                    "Reservation ID is associated with another batch"
                )

            recorded_at = datetime.now(timezone.utc)
            current_balance = get_batch_reservation_balance(
                session,
                dataset_id,
                batch_id,
                effective_date,
                recorded_cutoff=recorded_at,
            )
            validate_reservation_history(session, dataset_id)
            if current_balance.reserved_quantity != batch.quantity_reserved:
                raise ReservationHistoryError(
                    "Reservation history disagrees with current batch aggregate "
                    f"for {batch_id}"
                )
            on_hand = _on_hand_at(
                session, dataset_id, batch_id, effective_date
            )
            outstanding = dict(current_balance.outstanding_by_reservation)
            apply_reservation_change(
                outstanding, event_type, reservation_id, quantity, on_hand
            )
            reserved_after = sum(outstanding.values())
            latest_sequence = session.scalar(
                select(func.max(InventoryReservationEvent.batch_sequence)).where(
                    InventoryReservationEvent.dataset_id == dataset_id,
                    InventoryReservationEvent.batch_id == batch_id,
                )
            ) or 0
            event = InventoryReservationEvent(
                id=str(uuid4()),
                dataset_id=dataset_id,
                batch_id=batch_id,
                facility_id=batch.facility_id,
                medicine_id=batch.medicine_id,
                reservation_id=reservation_id,
                event_type=event_type,
                quantity=quantity,
                effective_at=timestamp,
                effective_date=effective_date,
                recorded_at=recorded_at.isoformat(timespec="microseconds"),
                batch_sequence=latest_sequence + 1,
                idempotency_key=idempotency_key,
                reason=reason,
                is_synthetic=True,
            )

            update_result = session.execute(
                update(InventoryBatch)
                .where(
                    InventoryBatch.dataset_id == dataset_id,
                    InventoryBatch.id == batch_id,
                    InventoryBatch.is_synthetic.is_(True),
                    InventoryBatch.quantity_reserved
                    == current_balance.reserved_quantity,
                    InventoryBatch.quantity_on_hand >= reserved_after,
                )
                .values(quantity_reserved=reserved_after)
                .execution_options(synchronize_session=False)
            )
            if update_result.rowcount != 1:
                raise ReservationHistoryError(
                    "Inventory changed concurrently; retry reservation"
                )
            session.add(event)
            session.flush()
            set_committed_value(batch, "quantity_reserved", reserved_after)
            return event
    except OperationalError as error:
        if (
            session.get_bind().dialect.name == "sqlite"
            and _is_sqlite_lock_error(error)
        ):
            raise ReservationHistoryError(
                "Inventory changed concurrently; retry reservation"
            ) from error
        raise


def append_reserve_event(
    session: Session,
    *,
    dataset_id: str,
    batch_id: str,
    reservation_id: str,
    quantity: int,
    effective_date: date,
    idempotency_key: str,
    reason: str = "operator",
) -> InventoryReservationEvent:
    return _append_event(
        session,
        dataset_id=dataset_id,
        batch_id=batch_id,
        reservation_id=reservation_id,
        event_type="reserve",
        quantity=quantity,
        effective_date=effective_date,
        idempotency_key=idempotency_key,
        reason=reason,
    )


def append_release_event(
    session: Session,
    *,
    dataset_id: str,
    batch_id: str,
    reservation_id: str,
    quantity: int,
    effective_date: date,
    idempotency_key: str,
    reason: str = "operator",
) -> InventoryReservationEvent:
    return _append_event(
        session,
        dataset_id=dataset_id,
        batch_id=batch_id,
        reservation_id=reservation_id,
        event_type="release",
        quantity=quantity,
        effective_date=effective_date,
        idempotency_key=idempotency_key,
        reason=reason,
    )


def validate_reservation_history(
    session: Session, dataset_id: str, *, allow_missing: bool = False
) -> bool:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None or not metadata.is_synthetic:
        raise ReservationHistoryError("Unknown synthetic dataset")
    coverage = session.get(DatasetReservationHistory, dataset_id)
    event_count = session.scalar(
        select(func.count())
        .select_from(InventoryReservationEvent)
        .where(InventoryReservationEvent.dataset_id == dataset_id)
    ) or 0
    if coverage is None:
        if event_count:
            raise ReservationHistoryError(
                "Reservation events exist without declared history coverage"
            )
        if allow_missing:
            return False
        raise ReservationHistoryUnavailable(
            "Reservation history is unavailable for this dataset"
        )
    if not coverage.is_synthetic:
        raise ReservationHistoryError(
            "Reservation history coverage must be synthetic"
        )
    if (
        coverage.complete_from_date > coverage.complete_through_date
        or coverage.complete_from_date < metadata.period_start
        or coverage.complete_through_date > metadata.as_of_date
        or not coverage.policy_version.strip()
    ):
        raise ReservationHistoryError("Reservation history coverage is invalid")
    try:
        coverage_recorded_at = parse_utc_timestamp(coverage.recorded_at)
    except KnowledgeHistoryError as error:
        raise ReservationHistoryError(
            "Reservation history coverage has invalid recorded-time evidence"
        ) from error
    if coverage_recorded_at > datetime.combine(
        metadata.as_of_date, time.max, tzinfo=timezone.utc
    ):
        raise ReservationHistoryError(
            "Reservation history coverage is recorded after the dataset period"
        )
    if coverage_recorded_at < datetime.combine(
        coverage.complete_from_date, time.min, tzinfo=timezone.utc
    ):
        raise ReservationHistoryError(
            "Reservation history coverage predates its declared complete-from date"
        )

    batches = session.scalars(
        select(InventoryBatch).where(InventoryBatch.dataset_id == dataset_id)
    ).all()
    movements = session.scalars(
        select(InventoryMovement)
        .where(
            InventoryMovement.dataset_id == dataset_id,
            InventoryMovement.movement_date <= coverage.complete_through_date,
        )
        .order_by(
            InventoryMovement.movement_date,
            InventoryMovement.id,
        )
    ).all()
    events = session.scalars(
        select(InventoryReservationEvent)
        .where(InventoryReservationEvent.dataset_id == dataset_id)
        .order_by(
            InventoryReservationEvent.effective_at,
            InventoryReservationEvent.batch_sequence,
        )
    ).all()

    movement_deltas: dict[tuple[str, date], int] = {}
    for movement in movements:
        if not movement.is_synthetic:
            raise ReservationHistoryError(
                "Reservation history references non-synthetic stock movements"
            )
        sign = 1 if movement.movement_type in ("opening", "receipt") else -1
        key = (movement.batch_id, movement.movement_date)
        movement_deltas[key] = (
            movement_deltas.get(key, 0) + sign * movement.quantity
        )

    events_by_batch_date: dict[
        tuple[str, date], list[InventoryReservationEvent]
    ] = {}
    seen_idempotency: set[str] = set()
    last_sequence: dict[str, int] = {}
    for event in events:
        if not event.is_synthetic:
            raise ReservationHistoryError(
                "Reservation event is not marked synthetic"
            )
        try:
            parsed_at = datetime.fromisoformat(event.effective_at)
        except ValueError as error:
            raise ReservationHistoryError(
                f"Invalid effective timestamp on event {event.id}"
            ) from error
        if (
            parsed_at.tzinfo is None
            or parsed_at.utcoffset() != timezone.utc.utcoffset(parsed_at)
            or parsed_at.date() != event.effective_date
            or parsed_at.time() != time.max
        ):
            raise ReservationHistoryError(
                f"Event {event.id} does not use the supported UTC end-of-day cutoff"
            )
        try:
            parse_utc_timestamp(event.recorded_at)
        except KnowledgeHistoryError as error:
            raise ReservationHistoryError(
                f"Invalid recorded timestamp on event {event.id}"
            ) from error
        if not (
            coverage.complete_from_date
            <= event.effective_date
            <= coverage.complete_through_date
        ):
            raise ReservationHistoryError(
                f"Event {event.id} falls outside declared history coverage"
            )
        if event.idempotency_key in seen_idempotency:
            raise ReservationHistoryError(
                "Duplicate reservation event idempotency key"
            )
        seen_idempotency.add(event.idempotency_key)
        if event.batch_sequence <= last_sequence.get(event.batch_id, 0):
            raise ReservationHistoryError(
                f"Reservation event ordering is invalid for batch {event.batch_id}"
            )
        last_sequence[event.batch_id] = event.batch_sequence
        events_by_batch_date.setdefault(
            (event.batch_id, event.effective_date), []
        ).append(event)

    reservation_batch_by_id: dict[str, str] = {}
    initial_on_hand: dict[str, int] = {}
    for movement in movements:
        if movement.movement_date < coverage.complete_from_date:
            sign = 1 if movement.movement_type in ("opening", "receipt") else -1
            initial_on_hand[movement.batch_id] = (
                initial_on_hand.get(movement.batch_id, 0)
                + sign * movement.quantity
            )

    reservation_batch_by_id: dict[str, str] = {}
    for batch in batches:
        if not batch.is_synthetic:
            raise ReservationHistoryError(
                f"Batch {batch.id} is not marked synthetic"
            )
        on_hand = initial_on_hand.get(batch.id, 0)
        outstanding: dict[str, int] = {}
        for day_offset in range(
            (coverage.complete_through_date - coverage.complete_from_date).days + 1
        ):
            current_date = coverage.complete_from_date.fromordinal(
                coverage.complete_from_date.toordinal() + day_offset
            )
            on_hand += movement_deltas.get((batch.id, current_date), 0)
            if on_hand < 0:
                raise ReservationHistoryError(
                    f"Inventory movement history overdraws batch {batch.id}"
                )
            daily_events = events_by_batch_date.get(
                (batch.id, current_date), []
            )
            daily_events.sort(
                key=lambda item: (item.effective_at, item.batch_sequence)
            )
            for event in daily_events:
                previous_batch = reservation_batch_by_id.setdefault(
                    event.reservation_id, batch.id
                )
                if previous_batch != batch.id:
                    raise ReservationHistoryError(
                        "Reservation ID is associated with more than one batch"
                    )
                if event.facility_id != batch.facility_id or event.medicine_id != batch.medicine_id:
                    raise ReservationHistoryError(
                        f"Reservation event {event.id} does not match its batch"
                    )
                if current_date < batch.received_on:
                    raise ReservationHistoryError(
                        f"Reservation event {event.id} precedes batch receipt"
                    )
                if event.event_type == "reserve" and current_date > batch.expires_on:
                    raise ReservationHistoryError(
                        f"Expired batch {batch.id} cannot be reserved"
                    )
                apply_reservation_change(
                    outstanding,
                    event.event_type,
                    event.reservation_id,
                    event.quantity,
                    on_hand,
                )
            reserved = sum(outstanding.values())
            if reserved > on_hand:
                raise ReservationHistoryError(
                    f"Reserved quantity exceeds on-hand stock for batch {batch.id}"
                )
            if current_date > batch.expires_on and (on_hand or reserved):
                raise ReservationHistoryError(
                    f"Expired batch {batch.id} retains stock or reservations"
                )
            if on_hand == 0 and reserved:
                raise ReservationHistoryError(
                    f"Batch {batch.id} has reservations without on-hand stock"
                )
        if (
            coverage.complete_through_date == metadata.as_of_date
            and on_hand != batch.quantity_on_hand
        ):
            raise ReservationHistoryError(
                f"Inventory history disagrees with current balance for batch {batch.id}"
            )
        if (
            coverage.complete_through_date == metadata.as_of_date
            and sum(outstanding.values()) != batch.quantity_reserved
        ):
            raise ReservationHistoryError(
                f"Reservation history disagrees with current batch aggregate for {batch.id}"
            )
    return True

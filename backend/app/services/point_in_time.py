from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DailyConsumption,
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
from app.services.knowledge_history import (
    KnowledgeHistoryError,
    deserialize_payload,
    entity_id,
    entity_payload,
    events_known_at,
    latest_events,
    parse_utc_timestamp,
    serialize_payload,
    validate_purchase_order_history,
)
from app.services.reservation_history import (
    ReservationHistoryError,
    ReservationHistoryUnavailable,
    validate_reservation_event_stream,
    get_batch_reservation_balance,
)


class PointInTimeDataUnavailable(ValueError):
    pass


@dataclass(frozen=True)
class PointInTimeBatch:
    id: str
    dataset_id: str
    facility_id: str
    medicine_id: str
    supplier_id: str
    purchase_order_id: str | None
    batch_code: str
    received_on: date
    expires_on: date
    quantity_unit: str
    quantity_received: int
    quantity_on_hand: int
    quantity_reserved: int
    unit_cost: float
    is_synthetic: bool


@dataclass(frozen=True)
class PointInTimeFacility:
    id: str
    dataset_id: str
    name: str
    region: str
    is_active: bool
    is_synthetic: bool


@dataclass(frozen=True)
class PointInTimeMedicine:
    id: str
    dataset_id: str
    name: str
    strength: str
    form: str
    quantity_unit: str
    is_synthetic: bool


@dataclass(frozen=True)
class PointInTimeSupplier:
    id: str
    dataset_id: str
    name: str
    is_synthetic: bool


@dataclass(frozen=True)
class PointInTimeRoute:
    id: str
    dataset_id: str
    origin_facility_id: str
    destination_facility_id: str
    travel_time_hours: float
    capacity_units: int
    capacity_unit: str
    cost_per_unit: float
    is_available: bool
    is_synthetic: bool


@dataclass(frozen=True)
class PointInTimeMovement:
    id: str
    dataset_id: str
    batch_id: str
    facility_id: str
    medicine_id: str
    movement_date: date
    movement_type: str
    quantity: int
    quantity_unit: str
    is_synthetic: bool


@dataclass(frozen=True)
class PointInTimeDemand:
    dataset_id: str
    facility_id: str
    medicine_id: str
    consumption_date: date
    quantity_unit: str
    quantity_requested: int
    quantity_fulfilled: int
    is_synthetic: bool


@dataclass(frozen=True)
class PointInTimeOrder:
    id: str
    dataset_id: str
    facility_id: str
    supplier_id: str
    medicine_id: str
    quantity_unit: str
    quantity_ordered: int
    ordered_on: date
    expected_on: date
    received_on: date | None
    status: str
    is_synthetic: bool


@dataclass(frozen=True)
class PointInTimeSnapshot:
    dataset_id: str
    cutoff_date: date
    metadata: DatasetMetadata
    facilities: tuple[PointInTimeFacility, ...]
    medicines: tuple[PointInTimeMedicine, ...]
    suppliers: tuple[PointInTimeSupplier, ...]
    routes: tuple[PointInTimeRoute, ...]
    demand_rows: tuple[PointInTimeDemand, ...]
    batches: tuple[PointInTimeBatch, ...]
    orders: tuple[PointInTimeOrder, ...]


def _end_of_day(value: date) -> str:
    return datetime.combine(value, time.max, tzinfo=timezone.utc).isoformat(
        timespec="microseconds"
    )


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise PointInTimeDataUnavailable(
            "Knowledge history contains an invalid date"
        ) from error


def _known_payloads(
    session: Session,
    dataset_id: str,
    entity_type: str,
    cutoff_date: date,
) -> dict[str, dict[str, object]]:
    try:
        events = events_known_at(session, dataset_id, entity_type, cutoff_date)
        return {
            key: deserialize_payload(event.payload_json)
            for key, event in events.items()
        }
    except KnowledgeHistoryError as error:
        raise PointInTimeDataUnavailable(
            f"Knowledge-time {entity_type} history is invalid: {error}"
        ) from error


def _validate_current_knowledge_sources(
    session: Session,
    dataset_id: str,
) -> None:
    sources: tuple[tuple[str, type[object]], ...] = (
        ("facility", Facility),
        ("medicine", Medicine),
        ("supplier", Supplier),
        ("route", TransportRoute),
        ("batch", InventoryBatch),
        ("movement", InventoryMovement),
        ("demand", DailyConsumption),
        ("purchase_order", PurchaseOrder),
    )
    try:
        validate_purchase_order_history(session, dataset_id)
        for entity_type, model in sources:
            rows = session.scalars(
                select(model).where(model.dataset_id == dataset_id)
            ).all()
            current = {
                entity_id(entity_type, entity_payload(entity_type, row)): row
                for row in rows
            }
            latest = latest_events(session, dataset_id, entity_type)
            if set(current) != set(latest):
                raise PointInTimeDataUnavailable(
                    f"Knowledge-time {entity_type} history is incomplete"
                )
            for key, row in current.items():
                if serialize_payload(entity_payload(entity_type, row)) != (
                    latest[key].payload_json
                ):
                    raise PointInTimeDataUnavailable(
                        f"Current {entity_type} state has no matching append-only "
                        "knowledge version"
                    )
    except KnowledgeHistoryError as error:
        raise PointInTimeDataUnavailable(
            f"Knowledge-time source history is invalid: {error}"
        ) from error


def build_point_in_time_snapshot(
    session: Session, dataset_id: str, cutoff_date: date
) -> PointInTimeSnapshot:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None or not metadata.is_synthetic:
        raise PointInTimeDataUnavailable(
            "Point-in-time inputs are available only for known synthetic datasets"
        )
    if not metadata.period_start <= cutoff_date <= metadata.as_of_date:
        raise PointInTimeDataUnavailable(
            "The requested cutoff is outside the dataset's recorded period"
        )

    knowledge = session.get(DatasetKnowledgeHistory, dataset_id)
    knowledge_recorded_at = None
    if knowledge is not None:
        try:
            knowledge_recorded_at = parse_utc_timestamp(knowledge.recorded_at)
        except KnowledgeHistoryError as error:
            raise PointInTimeDataUnavailable(
                "Knowledge-time coverage has invalid recorded-time evidence"
            ) from error
    if (
        knowledge is None
        or not knowledge.is_synthetic
        or knowledge_recorded_at is None
        or knowledge_recorded_at
        > datetime.combine(cutoff_date, time.max, tzinfo=timezone.utc)
        or knowledge_recorded_at
        < datetime.combine(knowledge.complete_from_date, time.min, tzinfo=timezone.utc)
        or knowledge.complete_from_date > cutoff_date
        or knowledge.complete_through_date < cutoff_date
        or knowledge.complete_from_date < metadata.period_start
        or knowledge.complete_through_date > metadata.as_of_date
        or not knowledge.policy_version.strip()
    ):
        raise PointInTimeDataUnavailable(
            "Knowledge-time history is unavailable for the requested cutoff"
        )
    _validate_current_knowledge_sources(session, dataset_id)

    coverage = session.get(DatasetReservationHistory, dataset_id)
    coverage_recorded_at = None
    if coverage is not None:
        try:
            coverage_recorded_at = parse_utc_timestamp(coverage.recorded_at)
        except KnowledgeHistoryError as error:
            raise PointInTimeDataUnavailable(
                "Reservation coverage has invalid recorded-time evidence"
            ) from error
    if (
        coverage is None
        or not coverage.is_synthetic
        or coverage_recorded_at is None
        or coverage_recorded_at
        > datetime.combine(cutoff_date, time.max, tzinfo=timezone.utc)
        or coverage_recorded_at
        < datetime.combine(coverage.complete_from_date, time.min, tzinfo=timezone.utc)
        or not coverage.complete_from_date
        <= cutoff_date
        <= coverage.complete_through_date
    ):
        raise PointInTimeDataUnavailable(
            "Reservation history is unavailable for the requested cutoff"
        )
    try:
        validate_reservation_event_stream(session, dataset_id)
    except (ReservationHistoryError, ReservationHistoryUnavailable) as error:
        raise PointInTimeDataUnavailable(
            f"Reservation history failed temporal validation: {error}"
        ) from error

    facility_payloads = _known_payloads(
        session, dataset_id, "facility", cutoff_date
    )
    medicine_payloads = _known_payloads(
        session, dataset_id, "medicine", cutoff_date
    )
    supplier_payloads = _known_payloads(
        session, dataset_id, "supplier", cutoff_date
    )
    route_payloads = _known_payloads(session, dataset_id, "route", cutoff_date)
    facilities = tuple(
        PointInTimeFacility(**facility_payloads[key])
        for key in sorted(facility_payloads)
    )
    medicines = tuple(
        PointInTimeMedicine(**medicine_payloads[key])
        for key in sorted(medicine_payloads)
    )
    suppliers = tuple(
        PointInTimeSupplier(**supplier_payloads[key])
        for key in sorted(supplier_payloads)
    )
    routes = tuple(
        PointInTimeRoute(**route_payloads[key])
        for key in sorted(route_payloads)
    )
    if not facilities or not medicines:
        raise PointInTimeDataUnavailable(
            "Facility or medicine history is unavailable for this dataset"
        )
    if any(not row.is_synthetic for row in (*facilities, *medicines)):
        raise PointInTimeDataUnavailable(
            "Point-in-time inputs contain non-synthetic catalog records"
        )

    demand_payloads = _known_payloads(
        session, dataset_id, "demand", cutoff_date
    )
    demand_rows = tuple(
        PointInTimeDemand(
            dataset_id=str(payload["dataset_id"]),
            facility_id=str(payload["facility_id"]),
            medicine_id=str(payload["medicine_id"]),
            consumption_date=_date(str(payload["consumption_date"])),
            quantity_unit=str(payload["quantity_unit"]),
            quantity_requested=int(payload["quantity_requested"]),
            quantity_fulfilled=int(payload["quantity_fulfilled"]),
            is_synthetic=bool(payload["is_synthetic"]),
        )
        for _, payload in sorted(demand_payloads.items())
    )
    demand_by_pair: dict[tuple[str, str], list[PointInTimeDemand]] = defaultdict(list)
    for row in demand_rows:
        if not row.is_synthetic:
            raise PointInTimeDataUnavailable(
                "Point-in-time demand contains non-synthetic observations"
            )
        demand_by_pair[(row.facility_id, row.medicine_id)].append(row)

    expected_dates = tuple(
        metadata.period_start + timedelta(days=offset)
        for offset in range((cutoff_date - metadata.period_start).days + 1)
    )
    for facility in facilities:
        for medicine in medicines:
            rows = demand_by_pair[(facility.id, medicine.id)]
            if tuple(row.consumption_date for row in rows) != expected_dates:
                raise PointInTimeDataUnavailable(
                    "Demand history is incomplete through the requested cutoff "
                    f"for {facility.id}/{medicine.id}"
                )

    batch_payloads = _known_payloads(
        session, dataset_id, "batch", cutoff_date
    )
    batches_in_scope = [
        PointInTimeBatch(
            id=str(payload["id"]),
            dataset_id=str(payload["dataset_id"]),
            facility_id=str(payload["facility_id"]),
            medicine_id=str(payload["medicine_id"]),
            supplier_id=str(payload["supplier_id"]),
            purchase_order_id=(
                str(payload["purchase_order_id"])
                if payload["purchase_order_id"] is not None
                else None
            ),
            batch_code=str(payload["batch_code"]),
            received_on=_date(str(payload["received_on"])),
            expires_on=_date(str(payload["expires_on"])),
            quantity_unit=str(payload["quantity_unit"]),
            quantity_received=int(payload["quantity_received"]),
            quantity_on_hand=0,
            quantity_reserved=0,
            unit_cost=float(payload["unit_cost"]),
            is_synthetic=bool(payload["is_synthetic"]),
        )
        for _, payload in sorted(batch_payloads.items())
        if _date(str(payload["received_on"])) <= cutoff_date
    ]
    if any(not batch.is_synthetic for batch in batches_in_scope):
        raise PointInTimeDataUnavailable(
            "Point-in-time inventory contains a non-synthetic batch"
        )
    batch_ids = {batch.id for batch in batches_in_scope}

    movement_payloads = _known_payloads(
        session, dataset_id, "movement", cutoff_date
    )
    movements = [
        PointInTimeMovement(
            id=str(payload["id"]),
            dataset_id=str(payload["dataset_id"]),
            batch_id=str(payload["batch_id"]),
            facility_id=str(payload["facility_id"]),
            medicine_id=str(payload["medicine_id"]),
            movement_date=_date(str(payload["movement_date"])),
            movement_type=str(payload["movement_type"]),
            quantity=int(payload["quantity"]),
            quantity_unit=str(payload["quantity_unit"]),
            is_synthetic=bool(payload["is_synthetic"]),
        )
        for _, payload in sorted(movement_payloads.items())
        if _date(str(payload["movement_date"])) <= cutoff_date
    ]
    if any(not movement.is_synthetic for movement in movements):
        raise PointInTimeDataUnavailable(
            "Point-in-time inventory contains a non-synthetic movement"
        )
    if any(movement.batch_id not in batch_ids for movement in movements):
        raise PointInTimeDataUnavailable(
            "A movement exists without a batch received by the cutoff"
        )

    movements_by_batch: dict[str, list[PointInTimeMovement]] = defaultdict(list)
    batches_by_id = {batch.id: batch for batch in batches_in_scope}
    issued_by_pair_date: dict[tuple[str, str, date], int] = defaultdict(int)
    for movement in movements:
        movements_by_batch[movement.batch_id].append(movement)
        if movement.movement_type in ("opening", "receipt"):
            batch = batches_by_id.get(movement.batch_id)
            if batch is None or movement.quantity_unit != batch.quantity_unit:
                raise PointInTimeDataUnavailable(
                    f"Receipt movement unit is inconsistent for {movement.batch_id}"
                )
        elif movement.movement_type == "issue":
            issued_by_pair_date[
                (
                    movement.facility_id,
                    movement.medicine_id,
                    movement.movement_date,
                )
            ] += movement.quantity

    fulfilled_by_pair_date = {
        (
            row.facility_id,
            row.medicine_id,
            row.consumption_date,
        ): row.quantity_fulfilled
        for row in demand_rows
    }
    for key, fulfilled in fulfilled_by_pair_date.items():
        if issued_by_pair_date.get(key, 0) != fulfilled:
            raise PointInTimeDataUnavailable(
                "Issue movements do not reconcile with demand fulfillment "
                f"through {cutoff_date}"
            )
    if any(
        key not in fulfilled_by_pair_date and quantity
        for key, quantity in issued_by_pair_date.items()
    ):
        raise PointInTimeDataUnavailable(
            "Issue movements exist without matching demand observations"
        )

    cutoff_events = session.scalars(
        select(InventoryReservationEvent).where(
            InventoryReservationEvent.dataset_id == dataset_id,
            InventoryReservationEvent.effective_at <= _end_of_day(cutoff_date),
        )
    ).all()
    for event in cutoff_events:
        try:
            recorded_before_cutoff = (
                parse_utc_timestamp(event.recorded_at)
                <= datetime.combine(cutoff_date, time.max, tzinfo=timezone.utc)
            )
        except KnowledgeHistoryError as error:
            raise PointInTimeDataUnavailable(
                f"Reservation event {event.id} has invalid recorded-time evidence"
            ) from error
        if not recorded_before_cutoff:
            continue
        if (
            not event.is_synthetic
            or event.batch_id not in batch_ids
            or event.effective_date > cutoff_date
            or event.effective_at != _end_of_day(event.effective_date)
        ):
            raise PointInTimeDataUnavailable(
                "Reservation event timing or provenance is invalid at the cutoff"
            )

    point_in_time_batches: list[PointInTimeBatch] = []
    for batch in batches_in_scope:
        batch_movements = movements_by_batch.get(batch.id, [])
        receipts = [
            movement
            for movement in batch_movements
            if movement.movement_type in ("opening", "receipt")
        ]
        if (
            len(receipts) != 1
            or receipts[0].movement_date != batch.received_on
            or receipts[0].quantity != batch.quantity_received
        ):
            raise PointInTimeDataUnavailable(
                f"Opening/receipt movement history is incomplete for {batch.id}"
            )
        try:
            balance = get_batch_reservation_balance(
                session, dataset_id, batch.id, cutoff_date
            )
        except (ReservationHistoryError, ReservationHistoryUnavailable) as error:
            raise PointInTimeDataUnavailable(
                f"Historical inventory or reservation state is unavailable for {batch.id}: "
                f"{error}",
            ) from error
        if batch.expires_on < cutoff_date and balance.on_hand_quantity:
            raise PointInTimeDataUnavailable(
                f"Expiry movement history is incomplete for expired batch {batch.id}"
            )
        point_in_time_batches.append(
            PointInTimeBatch(
                id=batch.id,
                dataset_id=batch.dataset_id,
                facility_id=batch.facility_id,
                medicine_id=batch.medicine_id,
                supplier_id=batch.supplier_id,
                purchase_order_id=batch.purchase_order_id,
                batch_code=batch.batch_code,
                received_on=batch.received_on,
                expires_on=batch.expires_on,
                quantity_unit=batch.quantity_unit,
                quantity_received=batch.quantity_received,
                quantity_on_hand=balance.on_hand_quantity,
                quantity_reserved=balance.reserved_quantity,
                unit_cost=batch.unit_cost,
                is_synthetic=batch.is_synthetic,
            )
        )

    order_payloads = _known_payloads(
        session, dataset_id, "purchase_order", cutoff_date
    )
    point_in_time_orders = [
        PointInTimeOrder(
            id=str(payload["id"]),
            dataset_id=str(payload["dataset_id"]),
            facility_id=str(payload["facility_id"]),
            supplier_id=str(payload["supplier_id"]),
            medicine_id=str(payload["medicine_id"]),
            quantity_unit=str(payload["quantity_unit"]),
            quantity_ordered=int(payload["quantity_ordered"]),
            ordered_on=_date(str(payload["ordered_on"])),
            expected_on=_date(str(payload["expected_on"])),
            received_on=(
                _date(str(payload["received_on"]))
                if payload["received_on"] is not None
                else None
            ),
            status=str(payload["status"]),
            is_synthetic=bool(payload["is_synthetic"]),
        )
        for _, payload in sorted(order_payloads.items())
    ]
    order_ids = {order.id for order in point_in_time_orders}
    if any(
        batch.purchase_order_id is not None
        and batch.purchase_order_id not in order_ids
        for batch in point_in_time_batches
    ):
        raise PointInTimeDataUnavailable(
            "A received batch references a purchase order not yet known at the cutoff"
        )

    return PointInTimeSnapshot(
        dataset_id=dataset_id,
        cutoff_date=cutoff_date,
        metadata=metadata,
        facilities=facilities,
        medicines=medicines,
        suppliers=suppliers,
        routes=routes,
        demand_rows=demand_rows,
        batches=tuple(point_in_time_batches),
        orders=tuple(point_in_time_orders),
    )

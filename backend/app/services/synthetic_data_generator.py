from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import math
import random

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.config import (
    GENERATOR_VERSION,
    RESERVATION_POLICY_VERSION,
    GeneratorConfig,
)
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
    SupplierMedicine,
    TransportRoute,
)
from app.services.data_validation import validate_dataset
from app.services.knowledge_history import (
    end_of_day,
    entity_id,
    entity_payload,
    make_knowledge_event,
)
from app.services.reservation_history import apply_reservation_change


@dataclass(frozen=True)
class GenerationReport:
    dataset_id: str
    seed: int
    facilities_created: int
    medicines_created: int
    suppliers_created: int
    inventory_batches_created: int
    consumption_observations_created: int
    routes_created: int
    purchase_orders_created: int
    received_orders_created: int
    open_orders_created: int
    delayed_orders_created: int
    short_delivered_orders_created: int
    validation_status: str


@dataclass
class _BatchState:
    row: InventoryBatch
    remaining: int = 0
    reserved: int = 0
    reservation_id: str | None = None
    release_on: date | None = None
    reservation_attempted: bool = False
    reservation_event_sequence: int = 0


@dataclass
class _OrderPlan:
    row: PurchaseOrder
    delivery_on: date
    delivered_quantity: int
    expires_on: date


_REGIONS = ("Synthetic North", "Synthetic South", "Synthetic East", "Synthetic West")
_FORMS = (
    ("tablet", "tablets", "250 mg"),
    ("capsule", "capsules", "500 mg"),
    ("oral solution", "mL", "100 mg/5 mL"),
    ("vial", "vials", "1 g"),
    ("inhaler", "inhalers", "100 mcg/dose"),
)
_SHOWCASE_DONORS = {0: 0, 5: 4, 10: 7}
_REVIEW_FRACTIONS = (1, 2, 3, 4)


def _demand_for_day(rng: random.Random, pattern: int, average: float, day: int, days: int) -> int:
    if pattern == 0:
        mean = average
    elif pattern == 1:
        if rng.random() > 0.28:
            return 0
        return max(1, int(round(average * rng.uniform(2.0, 4.0))))
    else:
        progression = 0.65 + 0.7 * (day / max(days - 1, 1))
        mean = average * progression
    return max(1 if pattern == 0 else 0, int(round(rng.gauss(mean, max(0.7, mean**0.5 * 0.45)))))


def _transfer_layout(config: GeneratorConfig) -> dict[int, int]:
    if config.facility_count >= 10 and config.medicine_count >= 11:
        return {
            medicine_index: donor_index
            for medicine_index, donor_index in _SHOWCASE_DONORS.items()
            if medicine_index < config.medicine_count
        }
    return {}


def _pair_role(
    facility_index: int,
    medicine_index: int,
    config: GeneratorConfig,
    transfer_layout: dict[int, int],
) -> str:
    donor_index = transfer_layout.get(medicine_index)
    if donor_index is not None:
        if facility_index == donor_index:
            return "donor"
        receiver_indices = {
            (donor_index + offset) % config.facility_count for offset in (1, 2)
        }
        if facility_index in receiver_indices:
            return "receiver"
    if (
        config.facility_count >= 10
        and config.medicine_count >= 14
        and medicine_index == 12
        and facility_index == config.facility_count - 1
    ):
        return "near_expiry"
    if (
        config.facility_count >= 10
        and config.medicine_count >= 14
        and medicine_index == 13
        and facility_index == config.facility_count - 2
    ):
        return "expiry_writeoff"
    if (
        config.facility_count >= 10
        and config.medicine_count >= 20
        and medicine_index == config.medicine_count - 1
    ):
        return "procurement_gap"
    return "general"


def _record_synthetic_reservation_event(
    events: list[InventoryReservationEvent],
    state: _BatchState,
    *,
    dataset_id: str,
    event_number: int,
    event_type: str,
    reservation_id: str,
    quantity: int,
    effective_date: date,
    recorded_at: str,
) -> int:
    outstanding = (
        {state.reservation_id: state.reserved}
        if state.reservation_id is not None
        else {}
    )
    state.reserved = apply_reservation_change(
        outstanding,
        event_type,
        reservation_id,
        quantity,
        state.remaining,
    )
    state.reservation_id = reservation_id
    state.reservation_event_sequence += 1
    event_number += 1
    events.append(
        InventoryReservationEvent(
            id=f"{dataset_id}-reservation-event-{event_number:07d}",
            dataset_id=dataset_id,
            batch_id=state.row.id,
            facility_id=state.row.facility_id,
            medicine_id=state.row.medicine_id,
            reservation_id=reservation_id,
            event_type=event_type,
            quantity=quantity,
            effective_at=datetime.combine(
                effective_date, time.max, tzinfo=timezone.utc
            ).isoformat(timespec="microseconds"),
            effective_date=effective_date,
            recorded_at=recorded_at,
            batch_sequence=state.reservation_event_sequence,
            idempotency_key=(
                f"{dataset_id}:reservation-event:{event_number:07d}"
            ),
            reason="synthetic_generation",
            is_synthetic=True,
        )
    )
    return event_number


def _review_offsets(historical_days: int) -> tuple[int, ...]:
    return tuple(
        sorted(
            {
                min(historical_days - 1, max(1, historical_days * fraction // 5))
                for fraction in _REVIEW_FRACTIONS
            }
        )
    )


def _target_cover_days(role: str, review_index: int, review_count: int, rng: random.Random) -> int:
    is_last_review = review_index == review_count - 1
    if role == "donor":
        return 48 if is_last_review else 34
    if role == "receiver":
        return 6 if is_last_review else 22
    if role == "procurement_gap":
        return 4 if is_last_review else 11
    if role == "near_expiry":
        return 48 if is_last_review else 24
    if role == "expiry_writeoff" and review_index == 0:
        return 42
    return rng.randint(18, 36)


def _candidate_routes(
    rng: random.Random,
    dataset_id: str,
    facilities: list[Facility],
    required_pairs: set[tuple[int, int]],
) -> list[TransportRoute]:
    route_rows = []
    selected_pairs: set[tuple[int, int]] = set()
    count = len(facilities)
    backbone_pairs = {
        (origin_index, (origin_index + 1) % count) for origin_index in range(count)
    }
    selected_pairs.update(backbone_pairs)
    selected_pairs.update(required_pairs)
    if count >= 3 and selected_pairs == backbone_pairs:
        selected_pairs.add((0, 2))

    for origin_index in range(count):
        for destination_index in range(count):
            if origin_index == destination_index or (origin_index, destination_index) in selected_pairs:
                continue
            if rng.random() < 0.22:
                selected_pairs.add((origin_index, destination_index))

    ordered_pairs = sorted(selected_pairs)
    extra_pairs = [pair for pair in ordered_pairs if pair not in backbone_pairs]
    forced_unavailable_pair = next(
        (pair for pair in extra_pairs if pair not in required_pairs), None
    )
    for route_number, (origin_index, destination_index) in enumerate(ordered_pairs, 1):
        pair = (origin_index, destination_index)
        is_available = pair in backbone_pairs or pair in required_pairs
        if pair not in backbone_pairs and pair not in required_pairs:
            is_available = pair != forced_unavailable_pair and rng.random() >= 0.12
        route_rows.append(
            TransportRoute(
                id=f"{dataset_id}-route-{route_number:04d}",
                dataset_id=dataset_id,
                origin_facility_id=facilities[origin_index].id,
                destination_facility_id=facilities[destination_index].id,
                travel_time_hours=round(rng.uniform(0.5, 16.0), 2),
                capacity_units=rng.randint(20, 500),
                capacity_unit="medicine_units_per_planning_period",
                cost_per_unit=round(rng.uniform(0.05, 2.5), 2),
                is_available=is_available,
                is_synthetic=True,
            )
        )
    return route_rows


def _choose_supplier_link(
    links: list[SupplierMedicine],
    role: str,
    review_index: int,
    review_count: int,
    rng: random.Random,
) -> SupplierMedicine:
    if role in {"donor", "near_expiry", "expiry_writeoff"}:
        return min(links, key=lambda link: (link.lead_time_days, link.supplier_id))
    if role in {"receiver", "procurement_gap"} and review_index == review_count - 1:
        return max(links, key=lambda link: (link.lead_time_days, link.supplier_id))
    return rng.choice(links)


def _opening_expiry(
    pair_number: int, config: GeneratorConfig, rng: random.Random
) -> date:
    if pair_number == 0:
        return config.start_date + timedelta(days=max(1, config.historical_days // 3))
    if pair_number == 1:
        return config.as_of_date
    if pair_number == 2:
        return config.as_of_date + timedelta(days=15)
    return config.start_date + timedelta(days=rng.randint(150, 360))


def _existing_generation_report(
    session: Session,
    config: GeneratorConfig,
    metadata: DatasetMetadata,
) -> GenerationReport:
    if (
        metadata.random_seed != config.seed
        or metadata.generator_version != GENERATOR_VERSION
        or metadata.as_of_date != config.as_of_date
        or metadata.facility_count != config.facility_count
        or metadata.medicine_count != config.medicine_count
        or metadata.supplier_count != config.supplier_count
        or metadata.historical_days != config.historical_days
    ):
        raise ValueError(
            "Existing deterministic dataset metadata does not match its configuration"
        )

    validate_dataset(session, metadata.dataset_id)
    orders = session.scalars(
        select(PurchaseOrder).where(
            PurchaseOrder.dataset_id == metadata.dataset_id
        )
    ).all()
    received_orders = [order for order in orders if order.status == "received"]
    delayed_orders = [
        order
        for order in orders
        if (
            order.received_on is not None
            and order.received_on > order.expected_on
        )
        or (
            order.status == "open"
            and order.expected_on < config.as_of_date
        )
    ]
    order_receipts = {
        order_id: quantity
        for order_id, quantity in session.execute(
            select(
                InventoryBatch.purchase_order_id,
                func.sum(InventoryBatch.quantity_received),
            )
            .where(
                InventoryBatch.dataset_id == metadata.dataset_id,
                InventoryBatch.purchase_order_id.is_not(None),
            )
            .group_by(InventoryBatch.purchase_order_id)
        ).all()
    }
    short_orders = [
        order
        for order in received_orders
        if order_receipts.get(order.id, 0) < order.quantity_ordered
    ]
    return GenerationReport(
        dataset_id=metadata.dataset_id,
        seed=config.seed,
        facilities_created=metadata.facility_count,
        medicines_created=metadata.medicine_count,
        suppliers_created=metadata.supplier_count,
        inventory_batches_created=session.scalar(
            select(func.count())
            .select_from(InventoryBatch)
            .where(InventoryBatch.dataset_id == metadata.dataset_id)
        ),
        consumption_observations_created=session.scalar(
            select(func.count())
            .select_from(DailyConsumption)
            .where(DailyConsumption.dataset_id == metadata.dataset_id)
        ),
        routes_created=session.scalar(
            select(func.count())
            .select_from(TransportRoute)
            .where(TransportRoute.dataset_id == metadata.dataset_id)
        ),
        purchase_orders_created=len(orders),
        received_orders_created=len(received_orders),
        open_orders_created=len(orders) - len(received_orders),
        delayed_orders_created=len(delayed_orders),
        short_delivered_orders_created=len(short_orders),
        validation_status="passed",
    )


def generate_dataset(engine: Engine, config: GeneratorConfig | None = None) -> GenerationReport:
    """Create a deterministic dataset once and preserve it on subsequent calls."""
    config = config or GeneratorConfig()
    dataset_id = config.dataset_id
    rng = random.Random(config.seed)
    start_date = config.start_date
    transfer_layout = _transfer_layout(config)
    reservation_rng = random.Random(config.seed ^ 0x5EED5EED)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    required_routes = {
        (donor_index, (donor_index + offset) % config.facility_count)
        for donor_index in transfer_layout.values()
        for offset in (1, 2)
    }

    with Session(engine, expire_on_commit=False) as session:
        with session.begin():
            existing_metadata = session.get(DatasetMetadata, dataset_id)
            if existing_metadata is not None:
                return _existing_generation_report(
                    session, config, existing_metadata
                )
            metadata = DatasetMetadata(
                dataset_id=dataset_id,
                random_seed=config.seed,
                generator_version=GENERATOR_VERSION,
                as_of_date=config.as_of_date,
                generated_at=generated_at,
                facility_count=config.facility_count,
                medicine_count=config.medicine_count,
                supplier_count=config.supplier_count,
                historical_days=config.historical_days,
                period_start=start_date,
                is_synthetic=True,
            )
            session.add(metadata)
            session.flush()

            facilities = [
                Facility(
                    id=f"{dataset_id}-facility-{index:03d}",
                    dataset_id=dataset_id,
                    name=f"Synthetic Care Center {index:02d}",
                    region=_REGIONS[(index - 1) % len(_REGIONS)],
                    is_active=True,
                    is_synthetic=True,
                )
                for index in range(1, config.facility_count + 1)
            ]
            medicines = [
                Medicine(
                    id=f"{dataset_id}-medicine-{index:03d}",
                    dataset_id=dataset_id,
                    name=f"Synthetic Medicine {index:02d}",
                    strength=_FORMS[(index - 1) % len(_FORMS)][2],
                    form=_FORMS[(index - 1) % len(_FORMS)][0],
                    quantity_unit=_FORMS[(index - 1) % len(_FORMS)][1],
                    is_synthetic=True,
                )
                for index in range(1, config.medicine_count + 1)
            ]
            suppliers = [
                Supplier(
                    id=f"{dataset_id}-supplier-{index:03d}",
                    dataset_id=dataset_id,
                    name=f"Synthetic Supplier {index:02d}",
                    is_synthetic=True,
                )
                for index in range(1, config.supplier_count + 1)
            ]
            session.add_all([*facilities, *medicines, *suppliers])
            session.flush()

            supplier_medicines = [
                SupplierMedicine(
                    dataset_id=dataset_id,
                    supplier_id=supplier.id,
                    medicine_id=medicine.id,
                    lead_time_days=3 + ((supplier_index * 7 + medicine_index * 3) % 25),
                    minimum_order_quantity=1 + ((supplier_index + medicine_index) % 5),
                    is_synthetic=True,
                )
                for supplier_index, supplier in enumerate(suppliers)
                for medicine_index, medicine in enumerate(medicines)
            ]
            session.add_all(supplier_medicines)
            session.flush()
            supplier_links_by_medicine: dict[str, list[SupplierMedicine]] = {
                medicine.id: [
                    link for link in supplier_medicines if link.medicine_id == medicine.id
                ]
                for medicine in medicines
            }
            requested_by_pair: dict[tuple[str, str], list[int]] = {}
            demand_baseline_by_pair: dict[tuple[str, str], float] = {}
            roles_by_pair: dict[tuple[str, str], str] = {}
            for facility_index, facility in enumerate(facilities):
                for medicine_index, medicine in enumerate(medicines):
                    role = _pair_role(
                        facility_index, medicine_index, config, transfer_layout
                    )
                    roles_by_pair[(facility.id, medicine.id)] = role
                    pair_seed = rng.uniform(1.0, 8.0)
                    pattern = (facility_index + medicine_index * 2) % 3
                    if role in {"donor", "receiver", "near_expiry", "expiry_writeoff"}:
                        pattern = 0
                    demand_baseline_by_pair[(facility.id, medicine.id)] = (
                        pair_seed * 0.84 if pattern == 1 else pair_seed
                    )
                    requested_by_pair[(facility.id, medicine.id)] = [
                        _demand_for_day(
                            rng, pattern, pair_seed, day, config.historical_days
                        )
                        for day in range(config.historical_days)
                    ]

            batches: list[InventoryBatch] = []
            purchase_orders: list[PurchaseOrder] = []
            movements: list[InventoryMovement] = []
            reservation_events: list[InventoryReservationEvent] = []
            consumption_rows: list[DailyConsumption] = []
            movement_number = 0
            reservation_event_number = 0
            batch_number = 0
            order_number = 0
            review_offsets = _review_offsets(config.historical_days)

            for facility_index, facility in enumerate(facilities):
                for medicine_index, medicine in enumerate(medicines):
                    pair = (facility.id, medicine.id)
                    role = roles_by_pair[pair]
                    requests = requested_by_pair[pair]
                    # Preserve later scenario RNG draws while isolating opening stock.
                    rng.uniform(8.0, 28.0)
                    rng.uniform(0.8, 1.2)
                    opening_rng = random.Random(
                        f"{config.seed}:{facility_index}:{medicine_index}:opening"
                    )
                    opening_quantity = max(
                        1,
                        int(
                            round(
                                demand_baseline_by_pair[pair]
                                * opening_rng.uniform(8.0, 28.0)
                                * opening_rng.uniform(0.8, 1.2)
                            )
                        ),
                    )
                    opening_supplier = suppliers[
                        (facility_index + medicine_index) % len(suppliers)
                    ]
                    pair_number = facility_index * len(medicines) + medicine_index
                    batch_number += 1
                    opening_batch = InventoryBatch(
                        id=f"{dataset_id}-batch-{batch_number:06d}",
                        dataset_id=dataset_id,
                        facility_id=facility.id,
                        medicine_id=medicine.id,
                        supplier_id=opening_supplier.id,
                        purchase_order_id=None,
                        batch_code=f"SYN-{dataset_id[-6:].upper()}-{batch_number:06d}",
                        received_on=start_date,
                        expires_on=_opening_expiry(pair_number, config, rng),
                        quantity_unit=medicine.quantity_unit,
                        quantity_received=opening_quantity,
                        quantity_on_hand=0,
                        quantity_reserved=0,
                        unit_cost=round(rng.uniform(0.1, 35.0), 2),
                        is_synthetic=True,
                    )
                    batches.append(opening_batch)
                    states = [_BatchState(opening_batch)]
                    order_plans: list[_OrderPlan] = []
                    pending_orders: list[_OrderPlan] = []

                    for day_offset in range(config.historical_days):
                        current_date = start_date + timedelta(days=day_offset)
                        event_recorded_at = end_of_day(current_date).isoformat(
                            timespec="microseconds"
                        )
                        if day_offset == 0:
                            states[0].remaining = opening_quantity
                            movement_number += 1
                            movements.append(
                                _movement(
                                    dataset_id,
                                    movement_number,
                                    opening_batch,
                                    current_date,
                                    "opening",
                                    opening_quantity,
                                )
                            )

                        for plan in pending_orders:
                            if plan.delivery_on != current_date:
                                continue
                            batch_number += 1
                            batch = InventoryBatch(
                                id=f"{dataset_id}-batch-{batch_number:06d}",
                                dataset_id=dataset_id,
                                facility_id=facility.id,
                                medicine_id=medicine.id,
                                supplier_id=plan.row.supplier_id,
                                purchase_order_id=plan.row.id,
                                batch_code=f"SYN-{dataset_id[-6:].upper()}-{batch_number:06d}",
                                received_on=current_date,
                                expires_on=plan.expires_on,
                                quantity_unit=medicine.quantity_unit,
                                quantity_received=plan.delivered_quantity,
                                quantity_on_hand=0,
                                quantity_reserved=0,
                                unit_cost=round(rng.uniform(0.1, 35.0), 2),
                                is_synthetic=True,
                            )
                            batches.append(batch)
                            states.append(_BatchState(batch, plan.delivered_quantity))
                            plan.row.status = "received"
                            plan.row.received_on = current_date
                            movement_number += 1
                            movements.append(
                                _movement(
                                    dataset_id,
                                    movement_number,
                                    batch,
                                    current_date,
                                    "receipt",
                                    plan.delivered_quantity,
                                )
                            )

                        for state in states:
                            if state.row.expires_on < current_date and state.remaining > 0:
                                if state.reserved:
                                    raise ValueError(
                                        f"Reservation was not released before expiry for {state.row.id}"
                                    )
                                expired_quantity = state.remaining
                                state.remaining = 0
                                movement_number += 1
                                movements.append(
                                    _movement(
                                        dataset_id,
                                        movement_number,
                                        state.row,
                                        current_date,
                                        "expiry",
                                        expired_quantity,
                                    )
                                )

                        requested = requests[day_offset]
                        remaining_demand = requested
                        available_batches = sorted(
                            (
                                state
                                for state in states
                                if state.remaining > state.reserved
                                and state.row.expires_on >= current_date
                            ),
                            key=lambda state: (
                                state.row.expires_on,
                                state.row.received_on,
                                state.row.id,
                            ),
                        )
                        for state in available_batches:
                            if remaining_demand == 0:
                                break
                            issued = min(
                                state.remaining - state.reserved,
                                remaining_demand,
                            )
                            state.remaining -= issued
                            remaining_demand -= issued
                            movement_number += 1
                            movements.append(
                                _movement(
                                    dataset_id,
                                    movement_number,
                                    state.row,
                                    current_date,
                                    "issue",
                                    issued,
                                )
                            )

                        consumption_rows.append(
                            DailyConsumption(
                                dataset_id=dataset_id,
                                facility_id=facility.id,
                                medicine_id=medicine.id,
                                consumption_date=current_date,
                                quantity_unit=medicine.quantity_unit,
                                quantity_requested=requested,
                                quantity_fulfilled=requested - remaining_demand,
                                is_synthetic=True,
                            )
                        )

                        for state in states:
                            if (
                                state.reservation_id is not None
                                and state.reserved > 0
                                and state.release_on is not None
                                and state.release_on <= current_date
                            ):
                                reservation_event_number = (
                                    _record_synthetic_reservation_event(
                                        reservation_events,
                                        state,
                                        dataset_id=dataset_id,
                                        event_number=reservation_event_number,
                                        event_type="release",
                                        reservation_id=state.reservation_id,
                                        quantity=state.reserved,
                                        effective_date=current_date,
                                        recorded_at=event_recorded_at,
                                    )
                                )
                                state.release_on = None

                            if (
                                state.reservation_attempted
                                or state.row.expires_on < current_date
                                or state.row.received_on > current_date
                            ):
                                continue
                            state.reservation_attempted = True
                            available_for_reservation = (
                                state.remaining - state.reserved
                            )
                            if (
                                available_for_reservation <= 0
                                or reservation_rng.random() >= 0.45
                            ):
                                continue

                            reserved_quantity = min(
                                available_for_reservation,
                                max(
                                    1,
                                    int(round(state.row.quantity_received * 0.05)),
                                ),
                            )
                            hold_days = reservation_rng.randint(2, 5)
                            release_on = min(
                                current_date + timedelta(days=hold_days),
                                state.row.expires_on,
                            )
                            reservation_id = (
                                f"{state.row.id}-reservation-001"
                            )
                            reservation_event_number = (
                                _record_synthetic_reservation_event(
                                    reservation_events,
                                    state,
                                    dataset_id=dataset_id,
                                    event_number=reservation_event_number,
                                    event_type="reserve",
                                    reservation_id=reservation_id,
                                    quantity=reserved_quantity,
                                    effective_date=current_date,
                                    recorded_at=event_recorded_at,
                                )
                            )
                            state.release_on = release_on
                            if release_on <= current_date:
                                reservation_event_number = (
                                    _record_synthetic_reservation_event(
                                        reservation_events,
                                        state,
                                        dataset_id=dataset_id,
                                        event_number=reservation_event_number,
                                        event_type="release",
                                        reservation_id=reservation_id,
                                        quantity=state.reserved,
                                        effective_date=current_date,
                                        recorded_at=event_recorded_at,
                                    )
                                )
                                state.release_on = None

                        if day_offset not in review_offsets:
                            continue
                        review_index = review_offsets.index(day_offset)
                        last_review = review_index == len(review_offsets) - 1
                        if role == "procurement_gap" and not last_review:
                            continue
                        links = supplier_links_by_medicine[medicine.id]
                        supplier_link = _choose_supplier_link(
                            links, role, review_index, len(review_offsets), rng
                        )
                        inventory_position = sum(
                            state.remaining
                            for state in states
                            if state.row.expires_on >= current_date
                        ) + sum(
                            plan.row.quantity_ordered
                            for plan in order_plans
                            if plan.row.status == "open"
                            and plan.delivery_on > current_date
                        )
                        recent_start = max(0, day_offset - 13)
                        recent_average = sum(requests[recent_start : day_offset + 1]) / (
                            day_offset - recent_start + 1
                        )
                        target_days = _target_cover_days(
                            role, review_index, len(review_offsets), rng
                        )
                        target_position = math.ceil(
                            recent_average
                            * (supplier_link.lead_time_days + target_days)
                        )
                        gap = max(0, target_position - inventory_position)
                        if gap == 0:
                            continue
                        order_multiplier = rng.uniform(0.9, 1.12)
                        if role == "donor" and review_index == len(review_offsets) - 1:
                            order_multiplier = max(order_multiplier, 1.08)
                        if role == "expiry_writeoff" and review_index == 0:
                            order_multiplier *= 1.6
                        if role == "procurement_gap":
                            quantity_ordered = max(
                                supplier_link.minimum_order_quantity,
                                int(math.ceil(recent_average * 2)),
                            )
                        else:
                            quantity_ordered = max(
                                supplier_link.minimum_order_quantity,
                                int(math.ceil(gap * order_multiplier)),
                            )

                        delay_days = 0
                        delivery_fraction = 1.0
                        if role in {"receiver", "procurement_gap"} and last_review:
                            delay_days = rng.randint(8, 15)
                            delivery_fraction = rng.uniform(0.6, 0.85)
                        elif role == "near_expiry" and last_review:
                            delay_days = 0
                        elif role == "expiry_writeoff" and review_index == 0:
                            delay_days = 0
                        elif role != "donor":
                            if rng.random() < 0.16:
                                delay_days = rng.randint(3, 10)
                            if rng.random() < 0.12:
                                delivery_fraction = rng.uniform(0.6, 0.9)
                        quantity_delivered = max(
                            1,
                            min(
                                quantity_ordered,
                                int(math.floor(quantity_ordered * delivery_fraction)),
                            ),
                        )

                        ordered_on = current_date
                        expected_on = ordered_on + timedelta(
                            days=supplier_link.lead_time_days
                        )
                        delivery_on = expected_on + timedelta(days=delay_days)
                        order_number += 1
                        order = PurchaseOrder(
                            id=f"{dataset_id}-po-{order_number:06d}",
                            dataset_id=dataset_id,
                            facility_id=facility.id,
                            supplier_id=supplier_link.supplier_id,
                            medicine_id=medicine.id,
                            quantity_unit=medicine.quantity_unit,
                            quantity_ordered=quantity_ordered,
                            ordered_on=ordered_on,
                            expected_on=expected_on,
                            received_on=None,
                            status="open",
                            is_synthetic=True,
                        )
                        if role == "near_expiry" and last_review:
                            expires_on = max(
                                delivery_on, config.as_of_date + timedelta(days=15)
                            )
                        elif role == "expiry_writeoff" and review_index == 0:
                            expires_on = delivery_on + timedelta(days=14)
                        else:
                            shelf_life = rng.randint(120, 300)
                            if rng.random() < 0.04:
                                shelf_life = rng.randint(35, 70)
                            expires_on = delivery_on + timedelta(days=shelf_life)
                        plan = _OrderPlan(
                            row=order,
                            delivery_on=delivery_on,
                            delivered_quantity=quantity_delivered,
                            expires_on=expires_on,
                        )
                        purchase_orders.append(order)
                        order_plans.append(plan)
                        pending_orders.append(plan)

                    for state in states:
                        state.row.quantity_on_hand = state.remaining
                        state.row.quantity_reserved = state.reserved

            session.add_all(purchase_orders)
            session.flush()
            session.add_all(batches)
            session.add_all(movements)
            session.add_all(reservation_events)
            session.add_all(consumption_rows)
            routes = _candidate_routes(rng, dataset_id, facilities, required_routes)
            session.add_all(routes)

            knowledge_events: list[DatasetKnowledgeEvent] = []

            def add_knowledge_event(
                entity_type: str,
                row: object,
                event_type: str,
                effective_date: date,
                sequence: int = 1,
                **overrides: object,
            ) -> None:
                payload = entity_payload(entity_type, row, **overrides)
                knowledge_events.append(
                    make_knowledge_event(
                        dataset_id=dataset_id,
                        entity_type=entity_type,
                        entity_id_value=entity_id(entity_type, payload),
                        event_type=event_type,
                        effective_at=end_of_day(effective_date),
                        recorded_at=end_of_day(effective_date),
                        entity_sequence=sequence,
                        payload=payload,
                    )
                )

            for row in facilities:
                add_knowledge_event("facility", row, "created", start_date)
            for row in medicines:
                add_knowledge_event("medicine", row, "created", start_date)
            for row in suppliers:
                add_knowledge_event("supplier", row, "created", start_date)
            for row in routes:
                add_knowledge_event("route", row, "created", start_date)
            for row in batches:
                add_knowledge_event("batch", row, "received", row.received_on)
            for row in movements:
                add_knowledge_event("movement", row, "recorded", row.movement_date)
            for row in consumption_rows:
                add_knowledge_event("demand", row, "observed", row.consumption_date)
            for row in purchase_orders:
                add_knowledge_event(
                    "purchase_order",
                    row,
                    "created",
                    row.ordered_on,
                    status="open",
                    received_on=None,
                )
                if row.status == "received" and row.received_on is not None:
                    add_knowledge_event(
                        "purchase_order",
                        row,
                        "received",
                        row.received_on,
                        sequence=2,
                    )

            session.add_all(knowledge_events)
            session.add(
                DatasetKnowledgeHistory(
                    dataset_id=dataset_id,
                    complete_from_date=start_date,
                    complete_through_date=config.as_of_date,
                    policy_version="knowledge-time-1.0.0",
                    recorded_at=datetime.combine(
                        start_date, time.max, tzinfo=timezone.utc
                    ).isoformat(timespec="microseconds"),
                    is_synthetic=True,
                )
            )
            session.add(
                DatasetReservationHistory(
                    dataset_id=dataset_id,
                    complete_from_date=start_date,
                    complete_through_date=config.as_of_date,
                    policy_version=RESERVATION_POLICY_VERSION,
                    recorded_at=datetime.combine(
                        start_date, time.max, tzinfo=timezone.utc
                    ).isoformat(timespec="microseconds"),
                    is_synthetic=True,
                )
            )
            session.flush()
            validate_dataset(session, dataset_id)

            order_receipts = {
                order_id: quantity
                for order_id, quantity in session.execute(
                    select(
                        InventoryBatch.purchase_order_id,
                        func.sum(InventoryBatch.quantity_received),
                    )
                    .where(
                        InventoryBatch.dataset_id == dataset_id,
                        InventoryBatch.purchase_order_id.is_not(None),
                    )
                    .group_by(InventoryBatch.purchase_order_id)
                ).all()
            }
            received_orders = [order for order in purchase_orders if order.status == "received"]
            delayed_orders = [
                order
                for order in purchase_orders
                if (
                    order.received_on is not None
                    and order.received_on > order.expected_on
                )
                or (
                    order.status == "open"
                    and order.expected_on < config.as_of_date
                )
            ]
            short_orders = [
                order
                for order in received_orders
                if order_receipts.get(order.id, 0) < order.quantity_ordered
            ]

            report = GenerationReport(
                dataset_id=dataset_id,
                seed=config.seed,
                facilities_created=session.scalar(
                    select(func.count()).select_from(Facility).where(Facility.dataset_id == dataset_id)
                ),
                medicines_created=session.scalar(
                    select(func.count()).select_from(Medicine).where(Medicine.dataset_id == dataset_id)
                ),
                suppliers_created=session.scalar(
                    select(func.count()).select_from(Supplier).where(Supplier.dataset_id == dataset_id)
                ),
                inventory_batches_created=session.scalar(
                    select(func.count())
                    .select_from(InventoryBatch)
                    .where(InventoryBatch.dataset_id == dataset_id)
                ),
                consumption_observations_created=session.scalar(
                    select(func.count())
                    .select_from(DailyConsumption)
                    .where(DailyConsumption.dataset_id == dataset_id)
                ),
                routes_created=session.scalar(
                    select(func.count())
                    .select_from(TransportRoute)
                    .where(TransportRoute.dataset_id == dataset_id)
                ),
                purchase_orders_created=len(purchase_orders),
                received_orders_created=len(received_orders),
                open_orders_created=len(purchase_orders) - len(received_orders),
                delayed_orders_created=len(delayed_orders),
                short_delivered_orders_created=len(short_orders),
                validation_status="passed",
            )

    return report


def _movement(
    dataset_id: str,
    movement_number: int,
    batch: InventoryBatch,
    movement_date: date,
    movement_type: str,
    quantity: int,
) -> InventoryMovement:
    return InventoryMovement(
        id=f"{dataset_id}-mov-{movement_number:07d}",
        dataset_id=dataset_id,
        batch_id=batch.id,
        facility_id=batch.facility_id,
        medicine_id=batch.medicine_id,
        movement_date=movement_date,
        movement_type=movement_type,
        quantity=quantity,
        quantity_unit=batch.quantity_unit,
        is_synthetic=True,
    )

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import math
import random
import statistics
from collections import defaultdict
from typing import Iterable

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.database import create_database_engine, create_schema
from app.models import (
    DailyConsumption,
    DatasetMetadata,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    Supplier,
    SupplierMedicine,
    TransportRoute,
)
from app.services.global_resource_optimizer import get_transfer_optimization
from app.services.point_in_time import build_point_in_time_snapshot
from app.services.synthetic_data_generator import generate_dataset


SEEDS = (42, 43, 44)
SCENARIOS = (
    "base",
    "demand_spike",
    "uneven_demand",
    "delayed_supply",
    "short_supply",
    "supply_disruption",
    "route_stress",
    "combined_stress",
)


@dataclass
class BatchState:
    batch_id: str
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


@dataclass
class EmergencyOrder:
    order_id: str
    facility_id: str
    medicine_id: str
    supplier_id: str
    ordered_on: date
    received_on: date
    quantity: int
    quantity_unit: str
    expires_on: date


@dataclass
class TransferInTransit:
    dispatch_date: date
    arrival_date: date
    batch_id: str
    donor_id: str
    receiver_id: str
    medicine_id: str
    dispatched_quantity: int
    arrived_quantity: int
    status: str
    quantity_unit: str = "units"
    supplier_id: str = "synthetic-transfer"


@dataclass
class PairMetrics:
    stockout_days: int = 0
    stockout_events: int = 0
    fulfilled: int = 0
    requested: int = 0
    unfulfilled: int = 0
    expired: int = 0
    emergency_ordered: int = 0
    emergency_received: int = 0
    dispatched: int = 0
    arrived: int = 0
    failed: int = 0
    partial: int = 0


@dataclass
class RunMetrics:
    stockout_days: int = 0
    stockout_events: int = 0
    fulfilled: int = 0
    requested: int = 0
    unfulfilled: int = 0
    expired: int = 0
    emergency_ordered: int = 0
    emergency_received: int = 0
    dispatched: int = 0
    arrived: int = 0
    failed: int = 0
    partial: int = 0
    success_dispatches: int = 0
    dispatch_outcomes: int = 0
    invalid_runs: int = 0
    pair_metrics: dict[tuple[str, str], PairMetrics] = field(default_factory=dict)

    def record_consumption(
        self,
        facility_id: str,
        medicine_id: str,
        requested: int,
        fulfilled: int,
        stockout: bool,
    ) -> None:
        pair = (facility_id, medicine_id)
        pm = self.pair_metrics.setdefault(pair, PairMetrics())
        unfulfilled = max(0, requested - fulfilled)
        pm.requested += requested
        pm.fulfilled += fulfilled
        pm.unfulfilled += unfulfilled
        if stockout:
            pm.stockout_days += 1
            self.stockout_days += 1
        self.requested += requested
        self.fulfilled += fulfilled
        self.unfulfilled += unfulfilled


@dataclass
class ScenarioSummary:
    seed: int
    replication: int
    scenario: str
    baseline: RunMetrics
    medi_nexus: RunMetrics


def _sum_or_zero(values: Iterable[int]) -> int:
    return sum(values)


def _realized_demand(
    base_requested: int,
    scenario: str,
    current_date: date,
    period_start: date,
) -> int:
    day_offset = (current_date - period_start).days
    if scenario in ("demand_spike", "combined_stress") and 45 <= day_offset <= 60:
        multiplier = 1.25 if scenario == "demand_spike" else 1.15
        return math.ceil(base_requested * multiplier)
    if scenario == "uneven_demand" and 30 <= day_offset <= 75:
        return base_requested
    return base_requested


def _copy_model(session: Session, source: object, model_type: type) -> object:
    values = {
        column.name: getattr(source, column.name)
        for column in source.__table__.columns
    }
    return model_type(**values)


def _create_replay_database(source_engine, source_dataset_id: str):
    engine = create_database_engine("sqlite:///:memory:")
    create_schema(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
    with Session(source_engine) as source_session, Session(engine) as target_session:
        metadata = source_session.get(DatasetMetadata, source_dataset_id)
        if metadata is None:
            raise RuntimeError("Synthetic source dataset is missing")
        target_session.add(_copy_model(target_session, metadata, DatasetMetadata))
        target_session.flush()

        for model, source_filter in (
            (Facility, Facility.dataset_id == source_dataset_id),
            (Medicine, Medicine.dataset_id == source_dataset_id),
            (Supplier, Supplier.dataset_id == source_dataset_id),
        ):
            for row in source_session.scalars(select(model).where(source_filter)).all():
                target_session.add(_copy_model(target_session, row, model))
        target_session.flush()
        for model, source_filter in (
            (SupplierMedicine, SupplierMedicine.dataset_id == source_dataset_id),
            (TransportRoute, TransportRoute.dataset_id == source_dataset_id),
            (PurchaseOrder, PurchaseOrder.dataset_id == source_dataset_id),
        ):
            for row in source_session.scalars(select(model).where(source_filter)).all():
                target_session.add(_copy_model(target_session, row, model))
            target_session.flush()
        for row in source_session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == source_dataset_id
            )
        ).all():
            target_session.add(_copy_model(target_session, row, InventoryBatch))
        for row in source_session.scalars(
            select(DailyConsumption).where(
                DailyConsumption.dataset_id == source_dataset_id
            )
        ).all():
            target_session.add(_copy_model(target_session, row, DailyConsumption))
        target_session.commit()
    return engine


def _replay_batch_states(
    source_engine,
    dataset_id: str,
    cutoff: date,
) -> dict[str, BatchState]:
    snapshot = build_point_in_time_snapshot(
        Session(source_engine),
        dataset_id,
        cutoff,
    )
    return {
        batch.id: BatchState(
            batch_id=batch.id,
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            supplier_id=batch.supplier_id,
            purchase_order_id=batch.purchase_order_id,
            batch_code=batch.batch_code,
            received_on=batch.received_on,
            expires_on=batch.expires_on,
            quantity_unit=batch.quantity_unit,
            quantity_received=batch.quantity_received,
            quantity_on_hand=batch.quantity_on_hand,
            quantity_reserved=batch.quantity_reserved,
            unit_cost=batch.unit_cost,
        )
        for batch in snapshot.batches
    }


def _synchronize_clone(
    replay_engine,
    cutoff: date,
    batch_states: dict[str, BatchState],
    demand_by_pair: dict[tuple[str, str], dict[date, int]],
) -> None:
    with Session(replay_engine) as session:
        session.execute(
            delete(DailyConsumption).where(DailyConsumption.consumption_date > cutoff)
        )
        for row in session.scalars(select(DailyConsumption)).all():
            realized = demand_by_pair.get(
                (row.facility_id, row.medicine_id), {}
            ).get(row.consumption_date)
            if realized is not None:
                row.quantity_requested = realized
                row.quantity_fulfilled = 0
        session.execute(delete(InventoryBatch))
        for po in session.scalars(select(PurchaseOrder)).all():
            if po.ordered_on > cutoff:
                session.delete(po)
            elif po.received_on is not None and po.received_on > cutoff:
                po.status = "open"
                po.received_on = None
        metadata = session.scalars(select(DatasetMetadata)).first()
        if metadata is not None:
            metadata.as_of_date = cutoff
        session.flush()
        for state in batch_states.values():
            if state.received_on > cutoff:
                continue
            session.add(
                InventoryBatch(
                    id=state.batch_id,
                    dataset_id=metadata.dataset_id if metadata is not None else "",
                    facility_id=state.facility_id,
                    medicine_id=state.medicine_id,
                    supplier_id=state.supplier_id,
                    purchase_order_id=state.purchase_order_id,
                    batch_code=state.batch_code,
                    received_on=state.received_on,
                    expires_on=state.expires_on,
                    quantity_unit=state.quantity_unit,
                    quantity_received=state.quantity_received,
                    quantity_on_hand=state.quantity_on_hand,
                    quantity_reserved=state.quantity_reserved,
                    unit_cost=state.unit_cost,
                    is_synthetic=True,
                )
            )
        session.commit()


def _pair_index(pair: tuple[str, str]) -> int:
    facility, medicine = pair
    digits = "".join(character for character in f"{facility}{medicine}" if character.isdigit())
    return int(digits[-4:]) if digits else 0


def _apply_scenario_demand(
    source_engine,
    dataset_id: str,
    scenario: str,
) -> dict[tuple[str, str], dict[date, int]]:
    metadata = None
    with Session(source_engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        rows = session.scalars(
            select(DailyConsumption).where(
                DailyConsumption.dataset_id == dataset_id
            ).order_by(
                DailyConsumption.facility_id,
                DailyConsumption.medicine_id,
                DailyConsumption.consumption_date,
            )
        ).all()
    if metadata is None:
        raise RuntimeError("Synthetic source metadata is missing")
    result: dict[tuple[str, str], dict[date, int]] = defaultdict(dict)
    for row in rows:
        pair = (row.facility_id, row.medicine_id)
        requested = row.quantity_requested
        day_offset = (row.consumption_date - metadata.period_start).days
        if scenario in ("demand_spike", "combined_stress") and 45 <= day_offset <= 60:
            multiplier = 1.25 if scenario == "demand_spike" else 1.15
            requested = math.ceil(requested * multiplier)
        elif scenario == "uneven_demand" and 30 <= day_offset <= 75:
            if _pair_index(pair) % 2 == 0:
                requested = math.ceil(requested * 1.35)
        result[pair][row.consumption_date] = requested
    return result


def _fulfill(
    batch_states: dict[str, BatchState],
    facility_id: str,
    medicine_id: str,
    requested: int,
    current_date: date,
) -> tuple[int, list[str]]:
    eligible = [
        batch
        for batch in batch_states.values()
        if batch.facility_id == facility_id
        and batch.medicine_id == medicine_id
        and batch.received_on <= current_date
        and batch.expires_on >= current_date
        and batch.quantity_on_hand - batch.quantity_reserved > 0
    ]
    eligible.sort(
        key=lambda batch: (
            batch.expires_on,
            batch.received_on,
            batch.batch_id,
        )
    )
    remaining = requested
    issued_batch_ids: list[str] = []
    for batch in eligible:
        if remaining <= 0:
            break
        available = batch.quantity_on_hand - batch.quantity_reserved
        issued = min(available, remaining)
        if issued <= 0:
            continue
        batch.quantity_on_hand -= issued
        remaining -= issued
        issued_batch_ids.append(batch.batch_id)
    return requested - remaining, issued_batch_ids


def _expire(
    batch_states: dict[str, BatchState],
    current_date: date,
    metrics: RunMetrics,
) -> None:
    for batch in batch_states.values():
        if batch.expires_on < current_date:
            if batch.quantity_reserved > 0:
                batch.quantity_reserved = 0
            if batch.quantity_on_hand > 0:
                metrics.expired += batch.quantity_on_hand
                batch.quantity_on_hand = 0


def _copy_source_po_schedules(
    source_engine,
    dataset_id: str,
    scenario: str,
) -> list[dict[str, object]]:
    with Session(source_engine) as session:
        orders = session.scalars(
            select(PurchaseOrder).where(PurchaseOrder.dataset_id == dataset_id)
        ).all()
        batches = session.scalars(
            select(InventoryBatch).where(InventoryBatch.dataset_id == dataset_id)
        ).all()
    received_by_po: dict[str, int] = defaultdict(int)
    for batch in batches:
        if batch.purchase_order_id is not None:
            received_by_po[batch.purchase_order_id] += batch.quantity_received
    plans: list[dict[str, object]] = []
    for order in orders:
        ordered_on = order.ordered_on
        quantity = max(
            0,
            received_by_po.get(order.id, order.quantity_ordered),
        )
        received_on = order.received_on
        if received_on is None:
            received_on = order.expected_on
        if scenario == "delayed_supply" and received_on is not None:
            received_on += timedelta(days=3)
        if scenario in ("short_supply", "combined_stress") and quantity > 0:
            quantity = max(1, math.floor(quantity * 0.80))
        plans.append(
            {
                "order_id": order.id,
                "facility_id": order.facility_id,
                "medicine_id": order.medicine_id,
                "supplier_id": order.supplier_id,
                "quantity_unit": order.quantity_unit,
                "ordered_on": ordered_on,
                "received_on": received_on,
                "quantity": quantity,
            }
        )
    return plans


def _apply_supplier_receipts(
    po_plans: list[dict[str, object]],
    emergency_orders: list[EmergencyOrder],
    batch_states: dict[str, BatchState],
    current_date: date,
    source_engine,
    dataset_id: str,
    scenario: str,
    supplier_rng: random.Random,
    metrics: RunMetrics,
) -> None:
    with Session(source_engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
    period_start = metadata.period_start if metadata is not None else current_date
    for plan in po_plans:
        received_on = plan["received_on"]
        if received_on != current_date:
            continue
        quantity = int(plan["quantity"])
        if scenario in ("supply_disruption", "combined_stress"):
            day_offset = (current_date - period_start).days
            if 45 <= day_offset <= 54 and supplier_rng.random() >= 0.50:
                quantity = 0
            plan["quantity"] = quantity
        if scenario == "delayed_supply" and isinstance(received_on, date):
            pass
        quantity = int(plan["quantity"])
        if quantity <= 0:
            continue
        batch_id = f"replay-po-{plan['order_id']}-{current_date.isoformat()}"
        batch_states[batch_id] = BatchState(
            batch_id=batch_id,
            facility_id=str(plan["facility_id"]),
            medicine_id=str(plan["medicine_id"]),
            supplier_id=str(plan["supplier_id"]),
            purchase_order_id=str(plan["order_id"]),
            batch_code=batch_id,
            received_on=current_date,
            expires_on=current_date + timedelta(days=180),
            quantity_unit=str(plan["quantity_unit"]),
            quantity_received=quantity,
            quantity_on_hand=quantity,
            quantity_reserved=0,
            unit_cost=1.0,
        )

    for order in emergency_orders:
        if order.received_on != current_date:
            continue
        quantity = order.quantity
        if scenario in ("supply_disruption", "combined_stress"):
            if supplier_rng.random() >= 0.50:
                quantity = 0
        if quantity <= 0:
            continue
        batch_states[f"emergency-{order.order_id}-{current_date.isoformat()}"] = BatchState(
            batch_id=f"emergency-{order.order_id}-{current_date.isoformat()}",
            facility_id=order.facility_id,
            medicine_id=order.medicine_id,
            supplier_id=order.supplier_id,
            purchase_order_id=None,
            batch_code=f"EMERG-{order.order_id}",
            received_on=current_date,
            expires_on=order.expires_on,
            quantity_unit=order.quantity_unit,
            quantity_received=quantity,
            quantity_on_hand=quantity,
            quantity_reserved=0,
            unit_cost=1.0,
        )
        metrics.emergency_received += quantity


def _place_emergency_orders(
    batch_states: dict[str, BatchState],
    demand_history: dict[tuple[str, str], list[int]],
    source_engine,
    dataset_id: str,
    current_date: date,
    emergency_orders: list[EmergencyOrder],
    metrics: RunMetrics,
) -> None:
    open_keys = {
        (order.facility_id, order.medicine_id, order.supplier_id)
        for order in emergency_orders
        if order.received_on > current_date
    }
    with Session(source_engine) as session:
        links = session.scalars(
            select(SupplierMedicine).where(
                SupplierMedicine.dataset_id == dataset_id
            )
        ).all()
        facilities = session.scalars(
            select(Facility).where(Facility.dataset_id == dataset_id)
        ).all()
        medicines = session.scalars(
            select(Medicine).where(Medicine.dataset_id == dataset_id)
        ).all()
    medicine_map = {medicine.id: medicine for medicine in medicines}
    pair_ids = {
        (batch.facility_id, batch.medicine_id)
        for batch in batch_states.values()
    }
    for facility_id, medicine_id in pair_ids:
        pair_history = demand_history.get((facility_id, medicine_id), [])
        if len(pair_history) < 28:
            continue
        usable = sum(
            batch.quantity_on_hand - batch.quantity_reserved
            for batch in batch_states.values()
            if batch.facility_id == facility_id
            and batch.medicine_id == medicine_id
            and batch.expires_on >= current_date
        )
        recent7 = sum(pair_history[-7:])
        recent14 = sum(pair_history[-14:])
        recent7_daily = sum(pair_history[-7:]) / 7
        recent14_half = math.ceil(recent14 / 2)
        safety_stock = math.ceil(max(recent7, recent14_half))
        projected_unmet_14 = max(0, recent14 - usable)
        if usable >= safety_stock or projected_unmet_14 <= 0:
            continue
        candidates = [
            link
            for link in links
            if link.medicine_id == medicine_id
        ]
        if not candidates:
            continue
        link = min(candidates, key=lambda item: (item.lead_time_days, item.supplier_id))
        key = (facility_id, medicine_id, link.supplier_id)
        if key in open_keys:
            continue
        quantity = max(
            link.minimum_order_quantity,
            math.ceil(projected_unmet_14),
        )
        received_on = current_date + timedelta(days=7)
        medicine = medicine_map.get(medicine_id)
        if medicine is None:
            continue
        order_id = f"emergency-{facility_id[-8:]}-{medicine_id[-8:]}-{current_date.isoformat()}"
        emergency_orders.append(
            EmergencyOrder(
                order_id=order_id,
                facility_id=facility_id,
                medicine_id=medicine_id,
                supplier_id=link.supplier_id,
                ordered_on=current_date,
                received_on=received_on,
                quantity=quantity,
                quantity_unit=medicine.quantity_unit,
                expires_on=received_on + timedelta(days=180),
            )
        )
        metrics.emergency_ordered += quantity


def _process_transfer_arrivals(
    in_transit: list[TransferInTransit],
    batch_states: dict[str, BatchState],
    current_date: date,
) -> None:
    for transfer in in_transit:
        if transfer.arrival_date != current_date or transfer.arrived_quantity <= 0:
            continue
        batch_states[f"transfer-{transfer.batch_id}-{transfer.dispatch_date.isoformat()}"] = BatchState(
            batch_id=f"transfer-{transfer.batch_id}-{transfer.dispatch_date.isoformat()}",
            facility_id=transfer.receiver_id,
            medicine_id=transfer.medicine_id,
            supplier_id=transfer.supplier_id,
            purchase_order_id=None,
            batch_code=f"TRANSFER-{transfer.dispatch_date.isoformat()}",
            received_on=current_date,
            expires_on=current_date + timedelta(days=180),
            quantity_unit=transfer.quantity_unit,
            quantity_received=transfer.arrived_quantity,
            quantity_on_hand=transfer.arrived_quantity,
            quantity_reserved=0,
            unit_cost=0.0,
        )


def _dispatch_medi_nexus(
    replay_engine,
    source_engine,
    dataset_id: str,
    cutoff: date,
    batch_states: dict[str, BatchState],
    demand_history: dict[tuple[str, str], list[int]],
    scenario: str,
    transfer_rng: random.Random,
    in_transit: list[TransferInTransit],
    metrics: RunMetrics,
    demand_by_pair: dict[tuple[str, str], dict[date, int]],
) -> None:
    _synchronize_clone(
        replay_engine,
        cutoff,
        batch_states,
        demand_by_pair,
    )
    with Session(replay_engine) as optimizer_session:
        response = get_transfer_optimization(
            optimizer_session,
            dataset_id,
        )
    for transfer in response.selected_transfers:
        quantity = int(transfer.allocated_quantity)
        batch = batch_states.get(transfer.source_batch_id)
        if batch is None or quantity <= 0:
            continue
        available = batch.quantity_on_hand - batch.quantity_reserved
        dispatched = min(quantity, available)
        if dispatched <= 0:
            continue
        batch.quantity_on_hand -= dispatched
        status = "success"
        arrived_quantity = dispatched
        extra_delay = 0
        if scenario in ("route_stress", "combined_stress"):
            outcome_draw = transfer_rng.random()
            if outcome_draw < 0.05:
                status = "failed"
                arrived_quantity = 0
                metrics.failed += dispatched
            elif outcome_draw < 0.25:
                status = "partial"
                arrived_quantity = math.floor(dispatched * 0.70)
                metrics.partial += dispatched
            else:
                status = "success"
            if status != "failed" and transfer_rng.random() < 0.25:
                extra_delay = 1
        base_delay = max(1, math.ceil(float(transfer.travel_time_hours) / 24))
        arrival_date = cutoff + timedelta(days=base_delay + extra_delay)
        in_transit.append(
            TransferInTransit(
                dispatch_date=cutoff,
                arrival_date=arrival_date,
                batch_id=transfer.source_batch_id,
                donor_id=transfer.donor_facility_id,
                receiver_id=transfer.receiver_facility_id,
                medicine_id=transfer.medicine_id,
                dispatched_quantity=dispatched,
                arrived_quantity=arrived_quantity,
                status=status,
                quantity_unit=batch.quantity_unit,
                supplier_id=batch.supplier_id,
            )
        )
        metrics.dispatched += dispatched
        metrics.dispatch_outcomes += 1
        if status == "success":
            metrics.success_dispatches += 1


def _run_policy(
    source_engine,
    dataset_id: str,
    scenario: str,
    cutoff_start: date,
    horizon_end: date,
    policy: str,
    derived_seed: int,
    demand_by_pair: dict[tuple[str, str], dict[date, int]],
) -> RunMetrics:
    replay_engine = _create_replay_database(source_engine, dataset_id)
    with Session(source_engine) as session:
        metadata = session.get(DatasetMetadata, dataset_id)
        if metadata is None:
            raise RuntimeError("Synthetic source metadata is missing")
    initial_cutoff = metadata.period_start
    batch_states = _replay_batch_states(
        source_engine,
        dataset_id,
        initial_cutoff,
    )
    po_plans = _copy_source_po_schedules(source_engine, dataset_id, scenario)
    emergency_orders: list[EmergencyOrder] = []
    in_transit: list[TransferInTransit] = []
    metrics = RunMetrics()
    demand_history: dict[tuple[str, str], list[int]] = defaultdict(list)
    previous_stockout_pairs: set[tuple[str, str]] = set()
    supplier_rng = random.Random(derived_seed ^ 0x5A17)
    transfer_rng = random.Random(derived_seed ^ 0x7A51)

    current_date = initial_cutoff
    while current_date <= horizon_end:
        _process_transfer_arrivals(in_transit, batch_states, current_date)
        _apply_supplier_receipts(
            po_plans,
            emergency_orders,
            batch_states,
            current_date,
            source_engine,
            dataset_id,
            scenario,
            supplier_rng,
            metrics,
        )
        _expire(batch_states, current_date, metrics)

        for pair, realized_by_date in demand_by_pair.items():
            requested = realized_by_date.get(current_date)
            if requested is not None:
                demand_history[pair].append(requested)

        if current_date >= cutoff_start:
            _place_emergency_orders(
                batch_states,
                demand_history,
                source_engine,
                dataset_id,
                current_date,
                emergency_orders,
                metrics,
            )

        if policy == "medi_nexus":
            _dispatch_medi_nexus(
                replay_engine,
                source_engine,
                dataset_id,
                current_date,
                batch_states,
                demand_history,
                scenario,
                transfer_rng,
                in_transit,
                metrics,
                demand_by_pair,
            )

        current_stockout_pairs: set[tuple[str, str]] = set()
        pairs = sorted(
            {
                (batch.facility_id, batch.medicine_id)
                for batch in batch_states.values()
            }.union(set(demand_by_pair))
        )
        for facility_id, medicine_id in pairs:
            requested = demand_by_pair.get(
                (facility_id, medicine_id), {}
            ).get(current_date, 0)
            fulfilled, _ = _fulfill(
                batch_states,
                facility_id,
                medicine_id,
                requested,
                current_date,
            )
            is_stockout = fulfilled < requested
            if is_stockout:
                current_stockout_pairs.add((facility_id, medicine_id))
            metrics.record_consumption(
                facility_id,
                medicine_id,
                requested,
                fulfilled,
                is_stockout,
            )
        for pair in current_stockout_pairs:
            if pair not in previous_stockout_pairs:
                metrics.stockout_events += 1
                pm = metrics.pair_metrics.setdefault(pair, PairMetrics())
                pm.stockout_events += 1
        previous_stockout_pairs = current_stockout_pairs
        current_date += timedelta(days=1)

    replay_engine.dispose()
    return metrics


def run_synthetic_impact(
    *,
    seeds: tuple[int, ...] = SEEDS,
    scenarios: tuple[str, ...] = SCENARIOS,
    replications: int = 30,
) -> list[ScenarioSummary]:
    summaries: list[ScenarioSummary] = []
    for seed in seeds:
        for replication in range(replications):
            derived_seed = seed + 1000 * replication
            for scenario in scenarios:
                config = GeneratorConfig(
                    seed=derived_seed,
                    facility_count=10,
                    medicine_count=20,
                    supplier_count=5,
                    historical_days=90,
                )
                import tempfile
                from pathlib import Path
                with tempfile.TemporaryDirectory(prefix="mnx-impact-source-") as temp:
                    source_engine = create_database_engine(
                        "sqlite:///" + str(Path(temp) / "source.db")
                    )
                    create_schema(source_engine)
                    report = generate_dataset(source_engine, config)
                    demand_by_pair = _apply_scenario_demand(
                        source_engine,
                        report.dataset_id,
                        scenario,
                    )
                    baseline = _run_policy(
                        source_engine,
                        report.dataset_id,
                        scenario,
                        config.start_date,
                        config.as_of_date,
                        "baseline",
                        derived_seed,
                        demand_by_pair,
                    )
                    medi_nexus = _run_policy(
                        source_engine,
                        report.dataset_id,
                        scenario,
                        config.start_date,
                        config.as_of_date,
                        "medi_nexus",
                        derived_seed,
                        demand_by_pair,
                    )
                    source_engine.dispose()
                summaries.append(
                    ScenarioSummary(
                        seed=seed,
                        replication=replication,
                        scenario=scenario,
                        baseline=baseline,
                        medi_nexus=medi_nexus,
                    )
                )
    return summaries


def summarize_scenarios(
    summaries: list[ScenarioSummary],
) -> dict[str, dict[str, dict[str, float | int | str]]]:
    grouped: dict[tuple[str, int], list[ScenarioSummary]] = defaultdict(list)
    for summary in summaries:
        grouped[(summary.scenario, summary.seed)].append(summary)
    output: dict[str, dict[str, dict[str, float | int | str]]] = {}
    for (scenario, seed), rows in sorted(grouped.items()):
        metrics = (
            ("stockout_days", "stockout_days"),
            ("unfulfilled", "unfulfilled"),
            ("expired", "expired"),
            ("emergency_ordered", "emergency_ordered"),
            ("emergency_received", "emergency_received"),
            ("dispatched", "dispatched"),
            ("arrived", "arrived"),
            ("failed", "failed"),
            ("partial", "partial"),
        )
        scenario_output: dict[str, dict[str, float | int | str]] = {}
        for baseline_name, field_name in metrics:
            baseline_values = [
                getattr(row.baseline, field_name) for row in rows
            ]
            medi_values = [
                getattr(row.medi_nexus, field_name) for row in rows
            ]
            paired = [
                medi - baseline
                for medi, baseline in zip(medi_values, baseline_values)
            ]
            baseline_mean = statistics.mean(baseline_values)
            medi_mean = statistics.mean(medi_values)
            paired_mean = statistics.mean(paired)
            baseline_abs = abs(baseline_mean)
            percentage = (
                (paired_mean / baseline_abs * 100)
                if baseline_abs > 1e-12
                else None
            )
            scenario_output[field_name] = {
                "baseline_mean": round(baseline_mean, 4),
                "medi_nexus_mean": round(medi_mean, 4),
                "paired_mean_difference": round(paired_mean, 4),
                "baseline_median": round(statistics.median(baseline_values), 4),
                "medi_nexus_median": round(statistics.median(medi_values), 4),
                "paired_standard_deviation": round(
                    statistics.pstdev(paired) if len(paired) > 1 else 0.0,
                    4,
                ),
                "percentage_change": (
                    round(percentage, 4) if percentage is not None else "N/A"
                ),
            }
        scenario_output["fulfillment_rate"] = {
            "baseline_mean": round(
                statistics.mean(
                    row.baseline.fulfilled / row.baseline.requested
                    if row.baseline.requested
                    else 0.0
                    for row in rows
                ),
                6,
            ),
            "medi_nexus_mean": round(
                statistics.mean(
                    row.medi_nexus.fulfilled / row.medi_nexus.requested
                    if row.medi_nexus.requested
                    else 0.0
                    for row in rows
                ),
                6,
            ),
        }
        output.setdefault(scenario, {})[str(seed)] = scenario_output
    return output

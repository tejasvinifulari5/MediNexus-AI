from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from typing import Iterable

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CrisisLabRun,
    DatasetMetadata,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    TransportRoute,
)
from app.schemas.crisis_lab import (
    CrisisLabDifference,
    CrisisLabRunRequest,
    CrisisLabRunResponse,
    CrisisLabSituation,
    CrisisLabStrategyResult,
    CrisisLabTransfer,
)
from app.schemas.supply_intelligence import InventoryPositionRecord
from app.services.inventory_position import get_inventory_positions
from app.services.stockout_intelligence import get_forecasts


@dataclass(frozen=True)
class SnapshotBatch:
    id: str
    facility_id: str
    medicine_id: str
    batch_code: str
    expires_on: date
    quantity_on_hand: int
    quantity_reserved: int


@dataclass(frozen=True)
class SnapshotRoute:
    id: str
    origin_facility_id: str
    destination_facility_id: str
    travel_time_hours: float
    capacity_units: int
    cost_per_unit: float
    is_available: bool


@dataclass(frozen=True)
class SnapshotCandidate:
    donor_facility_id: str
    receiver_facility_id: str
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    batch_id: str
    batch_code: str
    route_id: str
    travel_time_hours: float
    cost_per_unit: float
    route_capacity: int
    expires_on: date
    arrival_date: date
    quantity_available: int
    receiver_shortage: float
    donor_safety_stock: int
    donor_surplus: int
    upper_bound: int
    urgency_level: str
    expiry_risk_rescue: bool


def _demand(position: InventoryPositionRecord) -> float:
    if position.safeguarded_demand_next_14_days is not None:
        return float(position.safeguarded_demand_next_14_days)
    if position.forecast_demand_next_14_days is not None:
        return float(position.forecast_demand_next_14_days)
    return 0.0


def _projected_shortage(
    position: InventoryPositionRecord,
) -> float:
    return max(
        0.0,
        _demand(position)
        - position.unexpired_usable_quantity
        - position.incoming_quantity_within_14_days,
    )


def _recalculate_position_inbound(
    position: InventoryPositionRecord,
    as_of_date: date,
) -> InventoryPositionRecord:
    incoming_7 = 0
    incoming_14 = 0
    overdue = 0
    confirmed = []
    overdue_records = []
    for order in position.confirmed_inbound_orders:
        if order.expected_on < as_of_date:
            overdue += order.quantity
            overdue_records.append(order)
        else:
            confirmed.append(order)
            if order.expected_on <= as_of_date + timedelta(days=7):
                incoming_7 += order.quantity
            if order.expected_on <= as_of_date + timedelta(days=14):
                incoming_14 += order.quantity
    return position.model_copy(
        update={
            "confirmed_incoming_quantity": sum(
                order.quantity for order in confirmed
            ),
            "incoming_quantity_within_7_days": incoming_7,
            "incoming_quantity_within_14_days": incoming_14,
            "overdue_open_order_quantity": overdue,
            "confirmed_inbound_orders": confirmed,
            "overdue_open_orders": overdue_records,
        }
    )


def _load_snapshot(
    session: Session,
    dataset_id: str,
) -> tuple[
    DatasetMetadata,
    list[InventoryPositionRecord],
    dict[str, SnapshotBatch],
    dict[str, SnapshotRoute],
    dict[str, PurchaseOrder],
    dict[str, Facility],
    dict[str, Medicine],
]:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    forecasts = get_forecasts(
        session,
        dataset_id,
        horizon=14,
    ).forecasts
    positions = get_inventory_positions(
        session,
        dataset_id,
        forecasts,
    ).positions
    facilities = {
        item.id: item
        for item in session.scalars(
            select(Facility).where(Facility.dataset_id == dataset_id)
        ).all()
    }
    medicines = {
        item.id: item
        for item in session.scalars(
            select(Medicine).where(Medicine.dataset_id == dataset_id)
        ).all()
    }
    batches = {
        item.id: SnapshotBatch(
            id=item.id,
            facility_id=item.facility_id,
            medicine_id=item.medicine_id,
            batch_code=item.batch_code,
            expires_on=item.expires_on,
            quantity_on_hand=item.quantity_on_hand,
            quantity_reserved=item.quantity_reserved,
        )
        for item in session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == dataset_id
            )
        ).all()
    }
    routes = {
        item.id: SnapshotRoute(
            id=item.id,
            origin_facility_id=item.origin_facility_id,
            destination_facility_id=item.destination_facility_id,
            travel_time_hours=item.travel_time_hours,
            capacity_units=item.capacity_units,
            cost_per_unit=item.cost_per_unit,
            is_available=item.is_available,
        )
        for item in session.scalars(
            select(TransportRoute).where(
                TransportRoute.dataset_id == dataset_id
            )
        ).all()
    }
    orders = {
        item.id: item
        for item in session.scalars(
            select(PurchaseOrder).where(
                PurchaseOrder.dataset_id == dataset_id
            )
        ).all()
    }
    return (
        metadata,
        [item.model_copy(deep=True) for item in positions],
        batches,
        routes,
        orders,
        facilities,
        medicines,
    )


def _validate_disruptions(
    session: Session,
    dataset_id: str,
    request: CrisisLabRunRequest,
) -> None:
    facilities = {
        item
        for item in session.scalars(
            select(Facility.id).where(Facility.dataset_id == dataset_id)
        ).all()
    }
    medicines = {
        item
        for item in session.scalars(
            select(Medicine.id).where(Medicine.dataset_id == dataset_id)
        ).all()
    }
    routes = {
        item
        for item in session.scalars(
            select(TransportRoute.id).where(
                TransportRoute.dataset_id == dataset_id
            )
        ).all()
    }
    batches = {
        item
        for item in session.scalars(
            select(InventoryBatch.id).where(
                InventoryBatch.dataset_id == dataset_id
            )
        ).all()
    }
    purchase_orders = {
        item.id: item
        for item in session.scalars(
            select(PurchaseOrder).where(
                PurchaseOrder.dataset_id == dataset_id
            )
        ).all()
    }
    for item in request.demand_surges:
        if item.medicine_id not in medicines:
            raise LookupError(f"Unknown medicine ID: {item.medicine_id}")
    for item in request.facility_outages:
        if item.facility_id not in facilities:
            raise LookupError(f"Unknown facility ID: {item.facility_id}")
    for item in request.route_outages:
        if item.route_id not in routes:
            raise LookupError(f"Unknown route ID: {item.route_id}")
    for item in request.batch_expiries:
        if item.batch_id not in batches:
            raise LookupError(f"Unknown batch ID: {item.batch_id}")
    for item in request.supplier_delays:
        order = purchase_orders.get(item.purchase_order_id)
        if order is None:
            raise LookupError(
                f"Unknown purchase order ID: {item.purchase_order_id}"
            )
        if order.status != "open":
            raise ValueError(
                f"Purchase order {item.purchase_order_id} is not open"
            )


def _apply_disruptions(
    request: CrisisLabRunRequest,
    as_of_date: date,
    positions: list[InventoryPositionRecord],
    batches: dict[str, SnapshotBatch],
    routes: dict[str, SnapshotRoute],
    orders: dict[str, PurchaseOrder],
) -> tuple[
    list[InventoryPositionRecord],
    dict[str, SnapshotBatch],
    dict[str, SnapshotRoute],
    set[str],
]:
    scenario_positions = [item.model_copy(deep=True) for item in positions]
    scenario_batches = dict(batches)
    scenario_routes = dict(routes)
    outage_facilities = {
        item.facility_id for item in request.facility_outages
    }

    for item in request.demand_surges:
        factor = 1.0 + item.percentage / 100.0
        scenario_positions = [
            position.model_copy(
                update={
                    "forecast_demand_next_7_days": (
                        round(position.forecast_demand_next_7_days * factor, 4)
                        if position.forecast_demand_next_7_days is not None
                        and position.medicine_id == item.medicine_id
                        else position.forecast_demand_next_7_days
                    ),
                    "forecast_demand_next_14_days": (
                        round(position.forecast_demand_next_14_days * factor, 4)
                        if position.forecast_demand_next_14_days is not None
                        and position.medicine_id == item.medicine_id
                        else position.forecast_demand_next_14_days
                    ),
                    "safeguarded_demand_next_7_days": (
                        round(
                            position.safeguarded_demand_next_7_days * factor,
                            4,
                        )
                        if position.safeguarded_demand_next_7_days is not None
                        and position.medicine_id == item.medicine_id
                        else position.safeguarded_demand_next_7_days
                    ),
                    "safeguarded_demand_next_14_days": (
                        round(
                            position.safeguarded_demand_next_14_days * factor,
                            4,
                        )
                        if position.safeguarded_demand_next_14_days is not None
                        and position.medicine_id == item.medicine_id
                        else position.safeguarded_demand_next_14_days
                    ),
                    "safety_stock": (
                        math.ceil(position.safety_stock * factor)
                        if position.medicine_id == item.medicine_id
                        else position.safety_stock
                    ),
                }
            )
            for position in scenario_positions
        ]

    for item in request.supplier_delays:
        order = orders.get(item.purchase_order_id)
        if order is None:
            continue
        scenario_positions = [
            position.model_copy(
                update={
                    "confirmed_inbound_orders": [
                        inbound.model_copy(
                            update={
                                "expected_on": (
                                    inbound.expected_on
                                    + timedelta(days=item.delay_days)
                                )
                            }
                        )
                        if inbound.order_id == item.purchase_order_id
                        else inbound
                        for inbound in position.confirmed_inbound_orders
                    ]
                }
            )
            for position in scenario_positions
        ]

    scenario_positions = [
        _recalculate_position_inbound(position, as_of_date)
        for position in scenario_positions
    ]

    for item in request.batch_expiries:
        batch = scenario_batches[item.batch_id]
        scenario_batches[item.batch_id] = SnapshotBatch(
            id=batch.id,
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            batch_code=batch.batch_code,
            expires_on=as_of_date - timedelta(days=1),
            quantity_on_hand=batch.quantity_on_hand,
            quantity_reserved=batch.quantity_reserved,
        )

    recalculated = []
    for position in scenario_positions:
        usable = sum(
            max(0, batch.quantity_on_hand - batch.quantity_reserved)
            for batch in scenario_batches.values()
            if batch.facility_id == position.facility_id
            and batch.medicine_id == position.medicine_id
            and batch.expires_on >= as_of_date
        )
        expired = sum(
            batch.quantity_on_hand
            for batch in scenario_batches.values()
            if batch.facility_id == position.facility_id
            and batch.medicine_id == position.medicine_id
            and batch.expires_on < as_of_date
        )
        recalculated.append(
            position.model_copy(
                update={
                    "unexpired_usable_quantity": (
                        0
                        if position.facility_id in outage_facilities
                        else usable
                    ),
                    "expired_quantity": expired,
                    "confirmed_incoming_quantity": (
                        0
                        if position.facility_id in outage_facilities
                        else position.confirmed_incoming_quantity
                    ),
                    "incoming_quantity_within_7_days": (
                        0
                        if position.facility_id in outage_facilities
                        else position.incoming_quantity_within_7_days
                    ),
                    "incoming_quantity_within_14_days": (
                        0
                        if position.facility_id in outage_facilities
                        else position.incoming_quantity_within_14_days
                    ),
                }
            )
        )
    scenario_positions = recalculated

    for item in request.route_outages:
        route = scenario_routes[item.route_id]
        scenario_routes[item.route_id] = SnapshotRoute(
            id=route.id,
            origin_facility_id=route.origin_facility_id,
            destination_facility_id=route.destination_facility_id,
            travel_time_hours=route.travel_time_hours,
            capacity_units=route.capacity_units,
            cost_per_unit=route.cost_per_unit,
            is_available=False,
        )
    return (
        scenario_positions,
        scenario_batches,
        scenario_routes,
        outage_facilities,
    )


def _build_candidates(
    positions: list[InventoryPositionRecord],
    batches: dict[str, SnapshotBatch],
    routes: dict[str, SnapshotRoute],
    outage_facilities: set[str],
    as_of_date: date,
) -> list[SnapshotCandidate]:
    positions_by_pair = {
        (position.facility_id, position.medicine_id): position
        for position in positions
    }
    candidates: list[SnapshotCandidate] = []
    for donor_position in positions:
        if donor_position.facility_id in outage_facilities:
            continue
        donor_surplus = max(
            0,
            donor_position.unexpired_usable_quantity
            - donor_position.safety_stock,
        )
        if donor_surplus <= 0:
            continue
        for receiver_key, receiver_position in positions_by_pair.items():
            receiver_id, medicine_id = receiver_key
            if receiver_id in outage_facilities:
                continue
            if receiver_id == donor_position.facility_id:
                continue
            if medicine_id != donor_position.medicine_id:
                continue
            shortage = _projected_shortage(receiver_position)
            if shortage <= 0:
                continue
            route = next(
                (
                    route
                    for route in routes.values()
                    if route.origin_facility_id == donor_position.facility_id
                    and route.destination_facility_id == receiver_id
                    and route.is_available
                ),
                None,
            )
            if route is None:
                continue
            travel_days = int(route.travel_time_hours // 24)
            if route.travel_time_hours % 24:
                travel_days += 1
            arrival = as_of_date + timedelta(days=travel_days)
            eligible_batches = [
                batch
                for batch in batches.values()
                if batch.facility_id == donor_position.facility_id
                and batch.medicine_id == medicine_id
                and batch.expires_on >= arrival
                and batch.quantity_on_hand - batch.quantity_reserved > 0
            ]
            for batch in eligible_batches:
                batch_available = max(
                    0,
                    batch.quantity_on_hand - batch.quantity_reserved,
                )
                upper = min(
                    batch_available,
                    donor_surplus,
                    int(shortage),
                    route.capacity_units,
                )
                if upper <= 0:
                    continue
                demand_7 = receiver_position.safeguarded_demand_next_7_days
                if demand_7 is None:
                    demand_7 = receiver_position.forecast_demand_next_7_days or 0.0
                days_of_stock = (
                    receiver_position.unexpired_usable_quantity
                    / (demand_7 / 7)
                    if demand_7 > 0
                    else None
                )
                if days_of_stock is not None and days_of_stock <= 2:
                    urgency = "critical"
                elif days_of_stock is not None and days_of_stock <= 5:
                    urgency = "high"
                elif days_of_stock is not None and days_of_stock <= 10:
                    urgency = "medium"
                else:
                    urgency = "low"
                candidates.append(
                    SnapshotCandidate(
                        donor_facility_id=donor_position.facility_id,
                        receiver_facility_id=receiver_id,
                        medicine_id=medicine_id,
                        medicine_name=receiver_position.medicine_name,
                        quantity_unit=receiver_position.quantity_unit,
                        batch_id=batch.id,
                        batch_code=batch.batch_code,
                        route_id=route.id,
                        travel_time_hours=route.travel_time_hours,
                        cost_per_unit=route.cost_per_unit,
                        route_capacity=route.capacity_units,
                        expires_on=batch.expires_on,
                        arrival_date=arrival,
                        quantity_available=batch_available,
                        receiver_shortage=shortage,
                        donor_safety_stock=donor_position.safety_stock,
                        upper_bound=upper,
                        donor_surplus=donor_surplus,
                        urgency_level=urgency,
                        expiry_risk_rescue=(
                            batch.expires_on >= as_of_date
                            and (batch.expires_on - as_of_date).days <= 30
                        ),
                    )
                )
    return sorted(
        candidates,
        key=lambda item: (
            item.donor_facility_id,
            item.receiver_facility_id,
            item.medicine_id,
            item.batch_id,
            item.route_id,
        ),
    )


def _greedy_allocations(
    candidates: list[SnapshotCandidate],
    positions: list[InventoryPositionRecord],
) -> dict[tuple[str, str, str, str], int]:
    positions_by_pair = {
        (position.facility_id, position.medicine_id): position
        for position in positions
    }
    batch_remaining = {
        candidate.batch_id: candidate.quantity_available
        for candidate in candidates
    }
    donor_remaining: dict[tuple[str, str], int] = {}
    receiver_remaining: dict[tuple[str, str], float] = {}
    route_remaining: dict[tuple[str, str], int] = {}
    for candidate in candidates:
        donor_key = (candidate.donor_facility_id, candidate.medicine_id)
        donor_position = positions_by_pair[donor_key]
        donor_remaining[donor_key] = max(
            donor_remaining.get(donor_key, 0),
            donor_position.unexpired_usable_quantity
            - donor_position.safety_stock,
        )
        receiver_key = (candidate.receiver_facility_id, candidate.medicine_id)
        receiver_position = positions_by_pair[receiver_key]
        receiver_remaining[receiver_key] = max(
            receiver_remaining.get(receiver_key, 0.0),
            _projected_shortage(receiver_position),
        )
        route_key = (candidate.route_id, candidate.medicine_id)
        route_remaining[route_key] = max(
            route_remaining.get(route_key, 0),
            candidate.route_capacity,
        )

    ordered = sorted(
        candidates,
        key=lambda candidate: (
            -(
                candidate.receiver_shortage
                / max(
                    1.0,
                    _demand(
                        positions_by_pair[
                            (
                                candidate.receiver_facility_id,
                                candidate.medicine_id,
                            )
                        ]
                    ),
                )
            ),
            candidate.expires_on,
            candidate.cost_per_unit,
            candidate.donor_facility_id,
            candidate.receiver_facility_id,
            candidate.batch_id,
        ),
    )
    allocations: dict[tuple[str, str, str, str], int] = {}
    for candidate in ordered:
        donor_key = (candidate.donor_facility_id, candidate.medicine_id)
        receiver_key = (candidate.receiver_facility_id, candidate.medicine_id)
        route_key = (candidate.route_id, candidate.medicine_id)
        quantity = int(
            min(
                batch_remaining.get(candidate.batch_id, 0),
                donor_remaining.get(donor_key, 0),
                int(receiver_remaining.get(receiver_key, 0.0)),
                route_remaining.get(route_key, 0),
            )
        )
        if quantity <= 0:
            continue
        key = (
            candidate.donor_facility_id,
            candidate.receiver_facility_id,
            candidate.medicine_id,
            candidate.batch_id,
        )
        allocations[key] = quantity
        batch_remaining[candidate.batch_id] -= quantity
        donor_remaining[donor_key] -= quantity
        receiver_remaining[receiver_key] -= quantity
        route_remaining[route_key] -= quantity
    return allocations


def _milp_allocations(
    candidates: list[SnapshotCandidate],
) -> tuple[str, str, float | None, dict[tuple[str, str, str, str], int]]:
    if not candidates:
        return (
            "no_eligible_candidates",
            "No eligible transfer candidates were available.",
            None,
            {},
        )
    try:
        count = len(candidates)
        max_cost = max(1e-9, max(candidate.cost_per_unit for candidate in candidates))
        objective = np.zeros(count)
        for index, candidate in enumerate(candidates):
            shortage = max(1.0, candidate.receiver_shortage)
            urgency_bonus = {
                "critical": 3000.0,
                "high": 1500.0,
                "medium": 500.0,
                "low": 0.0,
            }[candidate.urgency_level]
            expiry_bonus = (
                500.0 / shortage
                if candidate.expiry_risk_rescue
                else 0.0
            )
            objective[index] = (
                -10000.0 / shortage
                - urgency_bonus
                - expiry_bonus
                + candidate.cost_per_unit / max_cost
            )

        rows: list[tuple[str, str, str]] = []
        for candidate in candidates:
            rows.extend(
                [
                    ("batch", candidate.batch_id, ""),
                    (
                        "donor",
                        candidate.donor_facility_id,
                        candidate.medicine_id,
                    ),
                    (
                        "receiver",
                        candidate.receiver_facility_id,
                        candidate.medicine_id,
                    ),
                    (
                        "route_medicine",
                        candidate.route_id,
                        candidate.medicine_id,
                    ),
                ]
            )
        unique_rows = list(dict.fromkeys(rows))
        row_index = {
            row: index
            for index, row in enumerate(unique_rows)
        }
        matrix = np.zeros((len(unique_rows), count))
        lower = np.zeros(len(unique_rows))
        upper = np.zeros(len(unique_rows))
        for index, candidate in enumerate(candidates):
            candidate_rows = (
                ("batch", candidate.batch_id, ""),
                (
                    "donor",
                    candidate.donor_facility_id,
                    candidate.medicine_id,
                ),
                (
                    "receiver",
                    candidate.receiver_facility_id,
                    candidate.medicine_id,
                ),
                (
                    "route_medicine",
                    candidate.route_id,
                    candidate.medicine_id,
                ),
            )
            for row in candidate_rows:
                matrix[row_index[row], index] = 1.0
        for row in unique_rows:
            kind, identifier, medicine_id = row
            if kind == "batch":
                batch = next(
                    candidate
                    for candidate in candidates
                    if candidate.batch_id == identifier
                )
                upper[row_index[row]] = batch.quantity_available
            elif kind == "donor":
                upper[row_index[row]] = max(
                    0,
                    next(
                        candidate.donor_surplus
                        for candidate in candidates
                        if candidate.donor_facility_id == identifier
                        and candidate.medicine_id == medicine_id
                    ),
                )
            elif kind == "receiver":
                upper[row_index[row]] = max(
                    candidate.receiver_shortage
                    for candidate in candidates
                    if candidate.receiver_facility_id == identifier
                    and candidate.medicine_id == medicine_id
                )
            else:
                upper[row_index[row]] = max(
                    candidate.route_capacity
                    for candidate in candidates
                    if candidate.route_id == identifier
                    and candidate.medicine_id == medicine_id
                )

        result = milp(
            c=objective,
            integrality=np.ones(count),
            bounds=Bounds(
                np.zeros(count),
                np.array([
                    candidate.upper_bound
                    for candidate in candidates
                ]),
            ),
            constraints=LinearConstraint(matrix, lower, upper),
            options={"disp": False},
        )
        if result.success:
            allocations: dict[
                tuple[str, str, str, str],
                int,
            ] = {}
            for index, candidate in enumerate(candidates):
                quantity = int(round(result.x[index]))
                if quantity <= 0:
                    continue
                key = (
                    candidate.donor_facility_id,
                    candidate.receiver_facility_id,
                    candidate.medicine_id,
                    candidate.batch_id,
                )
                allocations[key] = quantity
            return (
                "optimal",
                "SciPy MILP found an optimal allocation.",
                round(float(result.fun), 6),
                allocations,
            )
        if result.status == 2:
            return (
                "infeasible",
                "SciPy MILP reported that no feasible allocation exists.",
                None,
                {},
            )
        return (
            "solver_failed",
            f"SciPy MILP did not return a solution (status {result.status}).",
            None,
            {},
        )
    except Exception as error:
        return (
            "solver_failure",
            f"SciPy MILP could not run safely: {type(error).__name__}.",
            None,
            {},
        )


def _calculate_scenario_metrics(
    positions: list[InventoryPositionRecord],
    candidates: list[SnapshotCandidate],
    allocations: dict[tuple[str, str, str, str], int],
    outage_facilities: set[str],
    as_of_date: date,
) -> tuple[dict[str, float], float, int, float, int, int, dict[str, int], int]:
    receiver_allocations: dict[tuple[str, str], int] = {}
    donor_allocations: dict[tuple[str, str], int] = {}
    candidates_by_key = {
        (
            candidate.donor_facility_id,
            candidate.receiver_facility_id,
            candidate.medicine_id,
            candidate.batch_id,
        ): candidate
        for candidate in candidates
    }
    unmet_by_medicine: dict[str, float] = {}
    quantity_by_medicine: dict[str, int] = {}
    service_levels: list[float] = []
    transport_cost = 0.0
    expiry_rescued = 0
    for key, quantity in allocations.items():
        if quantity <= 0:
            continue
        donor_id, receiver_id, medicine_id, batch_id = key
        receiver_allocations[(receiver_id, medicine_id)] = (
            receiver_allocations.get((receiver_id, medicine_id), 0)
            + quantity
        )
        donor_allocations[(donor_id, medicine_id)] = (
            donor_allocations.get((donor_id, medicine_id), 0)
            + quantity
        )
        quantity_by_medicine[medicine_id] = (
            quantity_by_medicine.get(medicine_id, 0) + quantity
        )
        candidate = candidates_by_key.get(key)
        if candidate is not None:
            transport_cost += quantity * candidate.cost_per_unit
            if candidate.expiry_risk_rescue:
                expiry_rescued += quantity

    protected = 0
    positions_by_pair = {
        (position.facility_id, position.medicine_id): position
        for position in positions
    }
    for (facility_id, medicine_id), position in positions_by_pair.items():
        demand = _demand(position)
        available = (
            0
            if facility_id in outage_facilities
            else (
                position.unexpired_usable_quantity
                + position.incoming_quantity_within_14_days
            )
        )
        available += receiver_allocations.get((facility_id, medicine_id), 0)
        available -= donor_allocations.get((facility_id, medicine_id), 0)
        unmet = max(0.0, demand - available)
        unmet_by_medicine[medicine_id] = (
            unmet_by_medicine.get(medicine_id, 0.0) + unmet
        )
        initial_unmet = (
            0.0
            if facility_id in outage_facilities
            else _projected_shortage(position)
        )
        if initial_unmet > 0 and unmet <= 1e-9:
            protected += 1
        if demand <= 1e-9:
            service_levels.append(1.0)
        else:
            service_levels.append(
                min(1.0, max(0.0, (demand - unmet) / demand))
            )
    network_service_level = (
        sum(service_levels) / len(service_levels)
        if service_levels
        else 1.0
    )
    total_transferred = sum(quantity_by_medicine.values())
    return (
        unmet_by_medicine,
        round(network_service_level, 6),
        total_transferred,
        round(transport_cost, 4),
        protected,
        expiry_rescued,
        quantity_by_medicine,
        len([allocation for allocation in allocations.values() if allocation > 0]),
    )


def _situation(
    description: str,
    metrics: tuple[
        dict[str, float],
        float,
        int,
        float,
        int,
        int,
        dict[str, int],
        int,
    ],
    eligible_transfers: int,
) -> CrisisLabSituation:
    return CrisisLabSituation(
        description=description,
        projected_unmet_demand_by_medicine=metrics[0],
        network_service_level=metrics[1],
        quantity_transferred=metrics[2],
        transportation_cost=metrics[3],
        facilities_protected_from_projected_stockouts=metrics[4],
        expiry_risk_quantity_rescued=metrics[5],
        eligible_transfers=eligible_transfers,
        selected_transfers=metrics[7],
    )


def _run_id(
    metadata: DatasetMetadata,
    request: CrisisLabRunRequest,
    source_snapshot_hash: str | None = None,
) -> str:
    canonical = json.dumps(
        {
            "dataset_id": metadata.dataset_id,
            "generator_version": metadata.generator_version,
            "random_seed": metadata.random_seed,
            "as_of_date": metadata.as_of_date.isoformat(),
            "historical_days": metadata.historical_days,
            "source_snapshot_hash": source_snapshot_hash,
            "demand_surges": [
                item.model_dump()
                for item in request.demand_surges
            ],
            "supplier_delays": [
                item.model_dump()
                for item in request.supplier_delays
            ],
            "route_outages": [
                item.model_dump()
                for item in request.route_outages
            ],
            "facility_outages": [
                item.model_dump()
                for item in request.facility_outages
            ],
            "batch_expiries": [
                item.model_dump()
                for item in request.batch_expiries
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return "crisis-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def run_crisis_lab(
    session: Session,
    dataset_id: str,
    request: CrisisLabRunRequest,
    *,
    persist: bool = True,
) -> CrisisLabRunResponse:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None or not metadata.is_synthetic:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    _validate_disruptions(session, dataset_id, request)
    from app.services.transfer_approval import compute_optimizer_source_hash

    source_snapshot_hash = compute_optimizer_source_hash(session, dataset_id)
    run_id = _run_id(metadata, request, source_snapshot_hash)
    existing = session.get(CrisisLabRun, run_id)
    if existing is not None:
        return CrisisLabRunResponse.model_validate_json(existing.response_json)

    (
        metadata,
        baseline_positions,
        baseline_batches,
        baseline_routes,
        orders,
        facilities,
        medicines,
    ) = _load_snapshot(session, dataset_id)

    snapshot_positions = [item.model_copy(deep=True) for item in baseline_positions]
    snapshot_batches = dict(baseline_batches)
    snapshot_routes = dict(baseline_routes)
    (
        snapshot_positions,
        snapshot_batches,
        snapshot_routes,
        outage_facilities,
    ) = _apply_disruptions(
        request,
        metadata.as_of_date,
        snapshot_positions,
        snapshot_batches,
        snapshot_routes,
        orders,
    )

    baseline_candidates = _build_candidates(
        baseline_positions,
        baseline_batches,
        baseline_routes,
        set(),
        metadata.as_of_date,
    )
    snapshot_candidates = _build_candidates(
        snapshot_positions,
        snapshot_batches,
        snapshot_routes,
        outage_facilities,
        metadata.as_of_date,
    )

    baseline_metrics = _calculate_scenario_metrics(
        baseline_positions,
        baseline_candidates,
        {},
        set(),
        metadata.as_of_date,
    )
    disrupted_metrics = _calculate_scenario_metrics(
        snapshot_positions,
        snapshot_candidates,
        {},
        outage_facilities,
        metadata.as_of_date,
    )

    greedy_allocations = _greedy_allocations(
        snapshot_candidates,
        snapshot_positions,
    )
    milp_status, milp_message, objective_value, milp_allocations = (
        _milp_allocations(snapshot_candidates)
    )

    candidate_by_key = {
        (
            candidate.donor_facility_id,
            candidate.receiver_facility_id,
            candidate.medicine_id,
            candidate.batch_id,
        ): candidate
        for candidate in snapshot_candidates
    }

    greedy_metrics = _calculate_scenario_metrics(
        snapshot_positions,
        snapshot_candidates,
        greedy_allocations,
        outage_facilities,
        metadata.as_of_date,
    )
    milp_metrics = _calculate_scenario_metrics(
        snapshot_positions,
        snapshot_candidates,
        milp_allocations,
        outage_facilities,
        metadata.as_of_date,
    )

    def transfer_details(
        allocations: dict[tuple[str, str, str, str], int],
    ) -> list[CrisisLabTransfer]:
        details: list[CrisisLabTransfer] = []
        for key, quantity in sorted(allocations.items()):
            candidate = candidate_by_key.get(key)
            if candidate is None or quantity <= 0:
                continue
            details.append(
                CrisisLabTransfer(
                    donor_facility_id=candidate.donor_facility_id,
                    receiver_facility_id=candidate.receiver_facility_id,
                    medicine_id=candidate.medicine_id,
                    quantity_unit=candidate.quantity_unit,
                    source_batch_id=candidate.batch_id,
                    allocated_quantity=quantity,
                    expected_arrival_date=candidate.arrival_date,
                    route_id=candidate.route_id,
                    transportation_cost=round(
                        quantity * candidate.cost_per_unit,
                        4,
                    ),
                )
            )
        return details

    baseline_situation = _situation(
        "Initial persisted network with no CrisisLab disruptions.",
        baseline_metrics,
        len(baseline_candidates),
    )
    disrupted_situation = _situation(
        "Disrupted in-memory snapshot before any inter-facility transfer.",
        disrupted_metrics,
        len(snapshot_candidates),
    )

    def strategy_result(
        strategy: str,
        metrics: tuple[
            dict[str, float],
            float,
            int,
            float,
            int,
            int,
            dict[str, int],
            int,
        ],
        allocations: dict[tuple[str, str, str, str], int],
        solver_status: str,
        solver_message: str,
        explanation: str,
    ) -> CrisisLabStrategyResult:
        situation = _situation(
            f"{strategy} result under the identical disrupted snapshot.",
            metrics,
            len(snapshot_candidates),
        )
        return CrisisLabStrategyResult(
            **situation.model_dump(),
            strategy=strategy,
            medicine_shortage_breakdown={
                medicine_id: round(unmet, 4)
                for medicine_id, unmet in metrics[0].items()
                if unmet > 0
            },
            selected_transfer_details=transfer_details(allocations),
            solver_status=solver_status,
            solver_message=solver_message,
            explanation=explanation,
        )

    strategy_results = [
        strategy_result(
            "do_nothing",
            disrupted_metrics,
            {},
            "not_applicable",
            "No optimization is run for do-nothing.",
            "No inter-facility transfers are allocated.",
        ),
        strategy_result(
            "greedy",
            greedy_metrics,
            greedy_allocations,
            "not_applicable",
            "Greedy redistribution uses the established shortage-priority rule.",
            "Greedy transfer allocation is recalculated after disruptions.",
        ),
        strategy_result(
            "global_milp",
            milp_metrics,
            milp_allocations,
            milp_status,
            milp_message,
            (
                "SciPy MILP allocation is used as an advisory plan."
                if milp_status == "optimal"
                else milp_message
            ),
        ),
    ]

    differences: list[CrisisLabDifference] = []
    disrupted_unmet = sum(disrupted_metrics[0].values())
    baseline_unmet = sum(baseline_metrics[0].values())
    for result in strategy_results:
        result_unmet = sum(
            result.projected_unmet_demand_by_medicine.values()
        )
        differences.append(
            CrisisLabDifference(
                strategy=result.strategy,
                unmet_demand_absolute_change_from_disrupted=round(
                    disrupted_unmet - result_unmet,
                    4,
                ),
                unmet_demand_percentage_change_from_disrupted=(
                    round(
                        (disrupted_unmet - result_unmet)
                        / disrupted_unmet
                        * 100,
                        4,
                    )
                    if disrupted_unmet > 1e-9
                    else None
                ),
                unmet_demand_absolute_change_from_baseline=round(
                    baseline_unmet - result_unmet,
                    4,
                ),
                unmet_demand_percentage_change_from_baseline=(
                    round(
                        (baseline_unmet - result_unmet)
                        / baseline_unmet
                        * 100,
                        4,
                    )
                    if baseline_unmet > 1e-9
                    else None
                ),
                network_service_level_absolute_change_from_disrupted=round(
                    result.network_service_level
                    - disrupted_metrics[1],
                    6,
                ),
            )
        )

    disrupted_pairs = [
        (
            position.facility_id,
            position.medicine_id,
            position.medicine_name,
            max(
                0.0,
                _demand(position)
                - position.unexpired_usable_quantity
                - position.incoming_quantity_within_14_days,
            ),
        )
        for position in snapshot_positions
        if position.facility_id not in outage_facilities
    ]
    disrupted_pairs.sort(key=lambda item: item[3], reverse=True)
    affected: list[str] = []
    for facility_id, medicine_id, medicine_name, unmet in disrupted_pairs[:5]:
        if unmet > 1e-9:
            affected.append(
                f"{facilities[facility_id].name}: "
                f"{medicine_name} has {unmet:.2f} projected unmet units."
            )
    if not affected:
        affected = ["No facility-medicine pair has positive projected unmet demand."]

    timestamp = datetime.now(timezone.utc).isoformat()
    response = CrisisLabRunResponse(
        run_id=run_id,
        dataset_id=dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=metadata.as_of_date,
        simulation_timestamp=timestamp,
        baseline_situation=baseline_situation,
        disrupted_situation=disrupted_situation,
        strategy_results=strategy_results,
        differences=differences,
        affected_facilities_and_medicines=affected,
        solver_status=milp_status,
        assumptions=[
            "The planning horizon is 14 days.",
            "Unmet demand is lost demand and is not backordered.",
            "Confirmed inbound excludes overdue open orders and open orders delayed beyond 14 days.",
            "Facility-outage facilities cannot donate, receive, or serve demand.",
            "Route outages disable both directions only for the selected route.",
            "Batch expiry and facility/route disruptions affect the in-memory snapshot only.",
        ],
        limitations=[
            "The simulation is a deterministic single-period planning estimate.",
            "It does not model daily consumption depletion or replenishment receipts.",
            "No real-world clinical or operational validation is claimed.",
            "Selected transfers are proposals only and do not mutate inventory.",
            "Cold-chain, licensing, and handling constraints are not modeled.",
        ],
    )
    if persist:
        session.add(
            CrisisLabRun(
                id=run_id,
                dataset_id=dataset_id,
                request_json=json.dumps(
                    request.model_dump(mode="json"),
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                response_json=response.model_dump_json(),
                created_at=timestamp,
            )
        )
        session.commit()
    return response


def get_crisis_lab_run(
    session: Session,
    run_id: str,
) -> CrisisLabRunResponse:
    run = session.get(CrisisLabRun, run_id)
    metadata = session.get(DatasetMetadata, run.dataset_id) if run is not None else None
    if run is None or metadata is None or not metadata.is_synthetic:
        raise LookupError(f"Unknown CrisisLab run ID: {run_id}")
    return CrisisLabRunResponse.model_validate_json(run.response_json)

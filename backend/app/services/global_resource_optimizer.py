from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DatasetMetadata,
    Facility,
    InventoryBatch,
    Medicine,
    TransportRoute,
)
from app.services.point_in_time import (
    PointInTimeBatch,
    PointInTimeFacility,
    PointInTimeMedicine,
    PointInTimeRoute,
    PointInTimeSnapshot,
    build_point_in_time_snapshot,
)
from app.schemas.supply_intelligence import (
    InventoryPositionRecord,
    OptimizationNetworkMetrics,
    OptimizationStrategyResult,
    OptimizationTransfer,
    TransferOptimizationResponse,
    UnselectedCandidateExplanation,
)


@dataclass(frozen=True)
class TransferCandidate:
    variable_id: str
    donor_facility_id: str
    donor_facility_name: str
    receiver_facility_id: str
    receiver_facility_name: str
    medicine_id: str
    medicine_name: str
    quantity_unit: str
    batch_id: str
    batch_code: str
    expires_on: date
    quantity_available: int
    allocated_upper_bound: int
    receiver_shortage: float
    donor_safety_stock: int
    donor_projected_remaining: int
    route_id: str
    travel_time_hours: float
    expected_arrival_date: date
    cost_per_unit: float
    transportation_capacity: int
    urgency_level: str
    expiry_risk_rescue: bool


def _projected_pair_mismatch(position: InventoryPositionRecord) -> float:
    demand = position.safeguarded_demand_next_14_days
    if demand is None:
        demand = position.forecast_demand_next_14_days or 0.0
    return max(
        0.0,
        demand
        - position.unexpired_usable_quantity
        - position.incoming_quantity_within_14_days,
    )


def _build_candidates(
    session: Session,
    dataset_id: str,
    positions: list[InventoryPositionRecord],
    as_of_date: date,
    facility_filter: str | None,
    medicine_filter: str | None,
    point_in_time_snapshot: PointInTimeSnapshot | None = None,
) -> tuple[
    list[TransferCandidate],
    dict[str, Facility | PointInTimeFacility],
    dict[str, Medicine | PointInTimeMedicine],
    dict[str, InventoryBatch | PointInTimeBatch],
    dict[tuple[str, str], TransportRoute | PointInTimeRoute],
]:
    facilities = (
        {item.id: item for item in point_in_time_snapshot.facilities}
        if point_in_time_snapshot is not None
        else {
            item.id: item
            for item in session.scalars(
                select(Facility).where(Facility.dataset_id == dataset_id)
            ).all()
        }
    )
    medicines = (
        {item.id: item for item in point_in_time_snapshot.medicines}
        if point_in_time_snapshot is not None
        else {
            item.id: item
            for item in session.scalars(
                select(Medicine).where(Medicine.dataset_id == dataset_id)
            ).all()
        }
    )
    if facility_filter is not None and facility_filter not in facilities:
        raise LookupError(f"Unknown facility ID: {facility_filter}")
    if medicine_filter is not None and medicine_filter not in medicines:
        raise LookupError(f"Unknown medicine ID: {medicine_filter}")

    if point_in_time_snapshot is not None:
        batches = {item.id: item for item in point_in_time_snapshot.batches}
    else:
        batches = {
            item.id: item
            for item in session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == dataset_id
                )
            ).all()
        }
    routes = (
        {
            (item.origin_facility_id, item.destination_facility_id): item
            for item in point_in_time_snapshot.routes
        }
        if point_in_time_snapshot is not None
        else {
            (item.origin_facility_id, item.destination_facility_id): item
            for item in session.scalars(
                select(TransportRoute).where(
                    TransportRoute.dataset_id == dataset_id
                )
            ).all()
        }
    )
    positions_by_pair = {
        (item.facility_id, item.medicine_id): item
        for item in positions
    }
    candidates: list[TransferCandidate] = []
    for position in positions:
        if medicine_filter is not None and position.medicine_id != medicine_filter:
            continue
        if position.unexpired_usable_quantity <= position.safety_stock:
            continue
        donor_surplus = (
            position.unexpired_usable_quantity - position.safety_stock
        )
        for (receiver_id, medicine_id), receiver in positions_by_pair.items():
            if donor_surplus <= 0:
                break
            if receiver_id == position.facility_id or medicine_id != position.medicine_id:
                continue
            if medicine_filter is not None and medicine_id != medicine_filter:
                continue
            if (
                facility_filter is not None
                and position.facility_id != facility_filter
                and receiver_id != facility_filter
            ):
                continue
            route = routes.get((position.facility_id, receiver_id))
            if route is None or not route.is_available:
                continue
            shortage = _projected_pair_mismatch(receiver)
            if shortage <= 0:
                continue
            travel_days = int(route.travel_time_hours // 24)
            if route.travel_time_hours % 24:
                travel_days += 1
            arrival = as_of_date + timedelta(days=travel_days)
            if point_in_time_snapshot is not None:
                eligible_batches = [
                    batch
                    for batch in point_in_time_snapshot.batches
                    if batch.facility_id == position.facility_id
                    and batch.medicine_id == position.medicine_id
                    and batch.expires_on >= arrival
                    and batch.quantity_on_hand - batch.quantity_reserved > 0
                ]
            else:
                eligible_batches = [
                    batch
                    for batch in session.scalars(
                        select(InventoryBatch).where(
                            InventoryBatch.dataset_id == dataset_id,
                            InventoryBatch.facility_id == position.facility_id,
                            InventoryBatch.medicine_id == position.medicine_id,
                            InventoryBatch.expires_on >= arrival,
                        )
                    ).all()
                    if batch.quantity_on_hand - batch.quantity_reserved > 0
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
                demand_7 = receiver.safeguarded_demand_next_7_days
                if demand_7 is None:
                    demand_7 = receiver.forecast_demand_next_7_days or 0.0
                if demand_7 > 0:
                    days_of_stock = receiver.unexpired_usable_quantity / (
                        demand_7 / 7
                    )
                else:
                    days_of_stock = None
                if days_of_stock is not None and days_of_stock <= 2:
                    urgency_level = "critical"
                elif days_of_stock is not None and days_of_stock <= 5:
                    urgency_level = "high"
                elif days_of_stock is not None and days_of_stock <= 10:
                    urgency_level = "medium"
                else:
                    urgency_level = "low"
                variable_id = (
                    f"{position.facility_id}|{receiver_id}|"
                    f"{position.medicine_id}|{batch.id}"
                )
                candidates.append(
                    TransferCandidate(
                        variable_id=variable_id,
                        donor_facility_id=position.facility_id,
                        donor_facility_name=position.facility_name,
                        receiver_facility_id=receiver_id,
                        receiver_facility_name=receiver.facility_name,
                        medicine_id=position.medicine_id,
                        medicine_name=position.medicine_name,
                        quantity_unit=position.quantity_unit,
                        batch_id=batch.id,
                        batch_code=batch.batch_code,
                        expires_on=batch.expires_on,
                        quantity_available=batch_available,
                        allocated_upper_bound=upper,
                        receiver_shortage=shortage,
                        donor_safety_stock=position.safety_stock,
                        donor_projected_remaining=(
                            position.unexpired_usable_quantity
                            - position.safety_stock
                        ),
                        route_id=route.id,
                        travel_time_hours=route.travel_time_hours,
                        expected_arrival_date=arrival,
                        cost_per_unit=route.cost_per_unit,
                        transportation_capacity=route.capacity_units,
                        urgency_level=urgency_level,
                        expiry_risk_rescue=(
                            (batch.expires_on - as_of_date).days <= 30
                            and batch.expires_on >= as_of_date
                        ),
                    )
                )
    unique_candidates: dict[str, TransferCandidate] = {}
    for candidate in candidates:
        unique_candidates[candidate.variable_id] = candidate
    return (
        sorted(unique_candidates.values(), key=lambda item: item.variable_id),
        facilities,
        medicines,
        batches,
        routes,
    )


def _pair_demand(position: InventoryPositionRecord) -> float:
    if position.safeguarded_demand_next_14_days is not None:
        return position.safeguarded_demand_next_14_days
    return position.forecast_demand_next_14_days or 0.0


def _calculate_metrics(
    positions: list[InventoryPositionRecord],
    allocations: dict[tuple[str, str, str, str], int],
    candidates_by_key: dict[
        tuple[str, str, str, str],
        TransferCandidate,
    ]
    | None = None,
) -> tuple[dict[str, float], float, dict[str, int], float, int, int]:
    incoming_to_receiver: dict[tuple[str, str], int] = {}
    receiver_allocations: dict[tuple[str, str], int] = {}
    donor_allocations: dict[tuple[str, str], int] = {}
    quantity_by_medicine: dict[str, int] = {}
    total_cost = 0.0
    expiry_rescued = 0

    for allocation_key, quantity in allocations.items():
        donor_id, receiver_id, medicine_id, batch_id = allocation_key
        if quantity <= 0:
            continue
        receiver_allocations[(receiver_id, medicine_id)] = (
            receiver_allocations.get((receiver_id, medicine_id), 0) + quantity
        )
        donor_allocations[(donor_id, medicine_id)] = (
            donor_allocations.get((donor_id, medicine_id), 0) + quantity
        )
        quantity_by_medicine[medicine_id] = (
            quantity_by_medicine.get(medicine_id, 0) + quantity
        )
        if candidates_by_key is not None:
            candidate = candidates_by_key.get(allocation_key)
            if candidate is not None:
                total_cost += quantity * candidate.cost_per_unit
                if candidate.expiry_risk_rescue:
                    expiry_rescued += quantity

    unmet_by_medicine: dict[str, float] = {}
    service_levels: list[float] = []
    protected = 0

    positions_by_pair = {
        (item.facility_id, item.medicine_id): item
        for item in positions
    }
    for (facility_id, medicine_id), position in positions_by_pair.items():
        demand = _pair_demand(position)
        available = (
            position.unexpired_usable_quantity
            + position.incoming_quantity_within_14_days
        )
        available += receiver_allocations.get((facility_id, medicine_id), 0)
        available -= donor_allocations.get((facility_id, medicine_id), 0)
        unmet = max(0.0, demand - available)
        unmet_by_medicine[medicine_id] = (
            unmet_by_medicine.get(medicine_id, 0.0) + unmet
        )
        initial_unmet = _projected_pair_mismatch(position)
        if initial_unmet > 0 and unmet <= 0:
            protected += 1
        if demand <= 1e-9:
            service_levels.append(1.0)
        else:
            service_levels.append(min(1.0, max(0.0, (demand - unmet) / demand)))

    network_service_level = (
        sum(service_levels) / len(service_levels)
        if service_levels
        else 1.0
    )
    return (
        unmet_by_medicine,
        round(network_service_level, 6),
        quantity_by_medicine,
        round(total_cost, 4),
        protected,
        expiry_rescued,
    )


def _make_transfer_record(
    candidate: TransferCandidate,
    quantity: int,
    batch: InventoryBatch | PointInTimeBatch,
    facilities: dict[str, Facility | PointInTimeFacility],
    medicines: dict[str, Medicine | PointInTimeMedicine],
    donor_stock_remaining: int | None = None,
) -> OptimizationTransfer:
    donor_remaining = (
        donor_stock_remaining
        if donor_stock_remaining is not None
        else (
            candidate.donor_projected_remaining
            + candidate.donor_safety_stock
            - quantity
        )
    )
    return OptimizationTransfer(
        donor_facility_id=candidate.donor_facility_id,
        donor_facility_name=candidate.donor_facility_name,
        receiver_facility_id=candidate.receiver_facility_id,
        receiver_facility_name=candidate.receiver_facility_name,
        medicine_id=candidate.medicine_id,
        medicine_name=candidate.medicine_name,
        quantity_unit=candidate.quantity_unit,
        source_batch_id=candidate.batch_id,
        source_batch_code=candidate.batch_code,
        allocated_quantity=quantity,
        expected_arrival_date=candidate.expected_arrival_date,
        receiver_shortage_addressed=min(
            float(quantity), candidate.receiver_shortage
        ),
        donor_stock_remaining=max(
            candidate.donor_safety_stock,
            donor_remaining,
        ),
        donor_safety_stock_retained=candidate.donor_safety_stock,
        route_id=candidate.route_id,
        travel_time_hours=candidate.travel_time_hours,
        transportation_cost=round(quantity * candidate.cost_per_unit, 4),
        explanation=(
            f"{quantity} {candidate.quantity_unit} from batch "
            f"{candidate.batch_code} addresses part of the receiver's "
            f"{candidate.receiver_shortage:.2f} {candidate.quantity_unit} "
            f"projected shortage while retaining donor safety stock "
            f"{candidate.donor_safety_stock} {candidate.quantity_unit}."
        ),
    )


def _run_greedy(
    candidates: list[TransferCandidate],
    positions: list[InventoryPositionRecord],
    as_of_date: date,
) -> dict[tuple[str, str, str, str], int]:
    batch_remaining: dict[str, int] = {}
    donor_remaining: dict[tuple[str, str], int] = {}
    receiver_remaining: dict[tuple[str, str], float] = {}
    route_remaining: dict[tuple[str, str], int] = {}

    positions_by_pair = {
        (item.facility_id, item.medicine_id): item
        for item in positions
    }
    for candidate in candidates:
        batch_remaining[candidate.batch_id] = max(
            batch_remaining.get(candidate.batch_id, 0),
            candidate.quantity_available,
        )
        donor_key = (candidate.donor_facility_id, candidate.medicine_id)
        donor_position = positions_by_pair[donor_key]
        donor_remaining[donor_key] = max(
            donor_remaining.get(donor_key, 0),
            donor_position.unexpired_usable_quantity
            - donor_position.safety_stock,
        )
        receiver_key = (
            candidate.receiver_facility_id,
            candidate.medicine_id,
        )
        receiver_remaining[receiver_key] = max(
            receiver_remaining.get(receiver_key, 0.0),
            _projected_pair_mismatch(
                positions_by_pair[receiver_key]
            ),
        )
        route_key = (candidate.route_id, candidate.medicine_id)
        route_remaining[route_key] = max(
            route_remaining.get(route_key, 0),
            candidate.transportation_capacity,
        )

    ordered = sorted(
        candidates,
        key=lambda item: (
            -(
                item.receiver_shortage
                / max(
                    1.0,
                    (
                        positions_by_pair[
                            (item.receiver_facility_id, item.medicine_id)
                        ].safeguarded_demand_next_14_days
                        or 1.0
                    ),
                )
            ),
            (item.expires_on - as_of_date).days,
            item.cost_per_unit,
            item.variable_id,
        ),
    )
    allocations: dict[tuple[str, str, str, str], int] = {}
    for candidate in ordered:
        receiver_key = (
            candidate.receiver_facility_id,
            candidate.medicine_id,
        )
        donor_key = (candidate.donor_facility_id, candidate.medicine_id)
        route_key = (candidate.route_id, candidate.medicine_id)
        quantity = int(min(
            batch_remaining.get(candidate.batch_id, 0),
            donor_remaining.get(donor_key, 0),
            int(receiver_remaining.get(receiver_key, 0.0)),
            route_remaining.get(route_key, 0),
        ))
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


def get_transfer_optimization(
    session: Session,
    dataset_id: str,
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    as_of_date: date | None = None,
) -> TransferOptimizationResponse:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")

    snapshot = (
        build_point_in_time_snapshot(session, dataset_id, as_of_date)
        if as_of_date is not None
        else None
    )
    effective_as_of_date = as_of_date or metadata.as_of_date

    from app.services.stockout_intelligence import get_forecasts
    from app.services.inventory_position import get_inventory_positions

    forecasts = get_forecasts(
        session,
        dataset_id,
        facility_id=None,
        medicine_id=medicine_id,
        horizon=14,
        as_of_date=as_of_date,
        point_in_time_snapshot=snapshot,
    ).forecasts
    position_response = get_inventory_positions(
        session,
        dataset_id,
        forecasts,
        facility_id=None,
        medicine_id=medicine_id,
        as_of_date=as_of_date,
        point_in_time_snapshot=snapshot,
    )
    positions = position_response.positions

    candidates, facilities, medicines, batches, routes = _build_candidates(
        session,
        dataset_id,
        positions,
        effective_as_of_date,
        facility_id,
        medicine_id,
        snapshot,
    )

    do_nothing: dict[tuple[str, str, str, str], int] = {}
    greedy_allocations = _run_greedy(
        candidates,
        positions,
        effective_as_of_date,
    )

    do_nothing_metrics = _calculate_metrics(positions, do_nothing)
    candidate_by_key = {
        (
            item.donor_facility_id,
            item.receiver_facility_id,
            item.medicine_id,
            item.batch_id,
        ): item
        for item in candidates
    }
    greedy_metrics = _calculate_metrics(
        positions,
        greedy_allocations,
        candidate_by_key,
    )
    greedy_transfers: list[OptimizationTransfer] = []
    greedy_cost = greedy_metrics[3]
    greedy_expiry = greedy_metrics[5]
    greedy_allocated_by_donor: dict[tuple[str, str], int] = {}
    for key, quantity in greedy_allocations.items():
        candidate = candidate_by_key[key]
        donor_key = (candidate.donor_facility_id, candidate.medicine_id)
        greedy_allocated_by_donor[donor_key] = (
            greedy_allocated_by_donor.get(donor_key, 0) + quantity
        )
    for key, quantity in greedy_allocations.items():
        candidate = candidate_by_key[key]
        donor_key = (candidate.donor_facility_id, candidate.medicine_id)
        position = next(
            item
            for item in positions
            if item.facility_id == candidate.donor_facility_id
            and item.medicine_id == candidate.medicine_id
        )
        donor_remaining = (
            position.unexpired_usable_quantity
            - greedy_allocated_by_donor[donor_key]
        )
        greedy_transfers.append(
            _make_transfer_record(
                candidate,
                quantity,
                batches[candidate.batch_id],
                facilities,
                medicines,
                donor_stock_remaining=max(
                    candidate.donor_safety_stock,
                    donor_remaining,
                ),
            )
        )

    optimizer_allocations: dict[tuple[str, str, str, str], int] = {}
    solver_status = "no_eligible_candidates"
    solver_message = "No eligible transfer candidates were available."
    objective_value: float | None = None
    if candidates:
        try:
            import numpy as np
            from scipy.optimize import Bounds, LinearConstraint, milp

            count = len(candidates)
            maximum_cost = max(
                1e-9,
                max(candidate.cost_per_unit for candidate in candidates),
            )
            c = np.zeros(count)
            constraints: dict[str, list[float]] = {}
            constraint_keys: list[tuple[str, str, str]] = []
            row_entries: list[tuple[int, int, float]] = []

            for index, candidate in enumerate(candidates):
                shortage = max(1.0, candidate.receiver_shortage)
                expiry_factor = (
                    1.0
                    if candidate.expiry_risk_rescue
                    else 0.0
                )
                normalized_benefit = 10000.0 / shortage
                urgency_bonus = {
                    "critical": 3000.0,
                    "high": 1500.0,
                    "medium": 500.0,
                    "low": 0.0,
                }[candidate.urgency_level]
                expiry_bonus = 500.0 * expiry_factor / shortage
                cost_penalty = 1.0 * candidate.cost_per_unit / maximum_cost
                c[index] = (
                    -normalized_benefit
                    - urgency_bonus
                    - expiry_bonus
                    + cost_penalty
                )

                batch_row = ("batch", candidate.batch_id, "")
                donor_row = (
                    "donor",
                    candidate.donor_facility_id,
                    candidate.medicine_id,
                )
                receiver_row = (
                    "receiver",
                    candidate.receiver_facility_id,
                    candidate.medicine_id,
                )
                route_row = (
                    "route_medicine",
                    candidate.route_id,
                    candidate.medicine_id,
                )
                for row in (batch_row, donor_row, receiver_row, route_row):
                    constraint_keys.append(row)
                    row_entries.append((len(constraint_keys) - 1, index, 1.0))

            unique_rows = list(dict.fromkeys(constraint_keys))
            row_index = {row: index for index, row in enumerate(unique_rows)}
            matrix = np.zeros((len(unique_rows), count))
            for row in unique_rows:
                pass
            for index, candidate in enumerate(candidates):
                rows = (
                    ("batch", candidate.batch_id, ""),
                    ("donor", candidate.donor_facility_id, candidate.medicine_id),
                    ("receiver", candidate.receiver_facility_id, candidate.medicine_id),
                    (
                        "route_medicine",
                        candidate.route_id,
                        candidate.medicine_id,
                    ),
                )
                for row in rows:
                    matrix[row_index[row], index] = 1.0

            lower = np.zeros(len(unique_rows))
            upper = np.zeros(len(unique_rows))
            for row in unique_rows:
                kind, identifier, medicine_id = row
                if kind == "batch":
                    batch = batches[identifier]
                    upper[row_index[row]] = max(
                        0,
                        batch.quantity_on_hand - batch.quantity_reserved,
                    )
                elif kind == "donor":
                    position = next(
                        item
                        for item in positions
                        if item.facility_id == identifier
                        and item.medicine_id == medicine_id
                    )
                    upper[row_index[row]] = max(
                        0,
                        position.unexpired_usable_quantity
                        - position.safety_stock,
                    )
                elif kind == "receiver":
                    position = next(
                        item
                        for item in positions
                        if item.facility_id == identifier
                        and item.medicine_id == medicine_id
                    )
                    upper[row_index[row]] = _projected_pair_mismatch(position)
                elif kind == "route_medicine":
                    route = next(
                        item for item in routes.values()
                        if item.id == identifier
                    )
                    upper[row_index[row]] = route.capacity_units

            result = milp(
                c=c,
                integrality=np.ones(count),
                bounds=Bounds(
                    np.zeros(count),
                    np.array([
                        candidate.allocated_upper_bound
                        for candidate in candidates
                    ]),
                ),
                constraints=LinearConstraint(matrix, lower, upper),
                options={"disp": False},
            )
            if result.success:
                solver_status = "optimal"
                solver_message = "SciPy MILP found an optimal allocation."
                objective_value = round(float(result.fun), 6)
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
                    optimizer_allocations[key] = quantity
            elif result.status == 2:
                solver_status = "infeasible"
                solver_message = "SciPy MILP reported that no feasible allocation exists."
            else:
                solver_status = "solver_failed"
                solver_message = (
                    f"SciPy MILP did not return a solution "
                    f"(status {result.status})."
                )
        except Exception as error:
            solver_status = "solver_failure"
            solver_message = f"SciPy MILP could not run safely: {type(error).__name__}."

    optimizer_metrics = _calculate_metrics(
        positions,
        optimizer_allocations,
        candidate_by_key,
    )
    optimizer_transfers: list[OptimizationTransfer] = []
    optimizer_cost = optimizer_metrics[3]
    optimizer_expiry = optimizer_metrics[5]
    optimizer_allocated_by_donor: dict[tuple[str, str], int] = {}
    for key, quantity in optimizer_allocations.items():
        candidate = candidate_by_key[key]
        donor_key = (candidate.donor_facility_id, candidate.medicine_id)
        optimizer_allocated_by_donor[donor_key] = (
            optimizer_allocated_by_donor.get(donor_key, 0) + quantity
        )
    for key, quantity in optimizer_allocations.items():
        candidate = candidate_by_key[key]
        donor_key = (candidate.donor_facility_id, candidate.medicine_id)
        position = next(
            item
            for item in positions
            if item.facility_id == candidate.donor_facility_id
            and item.medicine_id == candidate.medicine_id
        )
        donor_remaining = (
            position.unexpired_usable_quantity
            - optimizer_allocated_by_donor[donor_key]
        )
        optimizer_transfers.append(
            _make_transfer_record(
                candidate,
                quantity,
                batches[candidate.batch_id],
                facilities,
                medicines,
                donor_stock_remaining=max(
                    candidate.donor_safety_stock,
                    donor_remaining,
                ),
            )
        )

    if solver_status == "optimal":
        optimizer_metrics = (
            optimizer_metrics[0],
            optimizer_metrics[1],
            optimizer_metrics[2],
            round(optimizer_cost, 4),
            optimizer_metrics[4],
            optimizer_expiry,
        )

    baseline_comparison = [
        OptimizationStrategyResult(
            strategy="do_nothing",
            projected_unmet_demand_by_medicine=do_nothing_metrics[0],
            network_service_level=do_nothing_metrics[1],
            transportation_cost=0.0,
            quantity_transferred=0,
            quantity_transferred_by_medicine={},
            facilities_protected_from_projected_stockouts=do_nothing_metrics[4],
            expiry_risk_quantity_rescued=0,
            selected_transfers=[],
            explanation="No transfer is allocated; projected unmet demand remains from current usable stock and confirmed inbound.",
        ),
        OptimizationStrategyResult(
            strategy="greedy",
            projected_unmet_demand_by_medicine=greedy_metrics[0],
            network_service_level=greedy_metrics[1],
            transportation_cost=round(greedy_cost, 4),
            quantity_transferred=sum(greedy_allocations.values()),
            quantity_transferred_by_medicine=greedy_metrics[2],
            facilities_protected_from_projected_stockouts=greedy_metrics[4],
            expiry_risk_quantity_rescued=greedy_expiry,
            selected_transfers=greedy_transfers,
            explanation="Greedy priority ranks the largest receiver shortage ratio first, then earlier expiry, then lower cost.",
        ),
        OptimizationStrategyResult(
            strategy="global_milp",
            projected_unmet_demand_by_medicine=optimizer_metrics[0],
            network_service_level=optimizer_metrics[1],
            transportation_cost=round(optimizer_cost, 4),
            quantity_transferred=sum(optimizer_allocations.values()),
            quantity_transferred_by_medicine=optimizer_metrics[2],
            facilities_protected_from_projected_stockouts=optimizer_metrics[4],
            expiry_risk_quantity_rescued=optimizer_expiry,
            selected_transfers=optimizer_transfers,
            explanation=(
                "The global MILP allocates competing batch, receiver, donor, and route resources."
                if solver_status == "optimal"
                else solver_message
            ),
        ),
    ]

    selected_keys = set(optimizer_allocations)
    unselected: list[UnselectedCandidateExplanation] = []
    for candidate in candidates:
        key = (
            candidate.donor_facility_id,
            candidate.receiver_facility_id,
            candidate.medicine_id,
            candidate.batch_id,
        )
        if key in selected_keys:
            continue
        unselected.append(
            UnselectedCandidateExplanation(
                donor_facility_id=candidate.donor_facility_id,
                receiver_facility_id=candidate.receiver_facility_id,
                medicine_id=candidate.medicine_id,
                source_batch_id=candidate.batch_id,
                route_id=candidate.route_id,
                reason=(
                    "Not selected: the MILP allocated constrained donor, batch, "
                    "receiver, or route resources to a candidate with a higher "
                    "documented objective value."
                    if solver_status == "optimal"
                    else f"Not selected because optimization status is {solver_status}: {solver_message}"
                ),
            )
        )

    return TransferOptimizationResponse(
        dataset_id=dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=effective_as_of_date,
        solver_status=solver_status,
        solver_message=solver_message,
        objective_value=objective_value,
        selected_transfers=optimizer_transfers,
        unselected_candidate_explanations=unselected,
        baseline_comparison=baseline_comparison,
        network_metrics=OptimizationNetworkMetrics(
            projected_unmet_demand_by_medicine=optimizer_metrics[0],
            network_service_level=optimizer_metrics[1],
            transportation_cost=round(optimizer_cost, 4),
            quantity_transferred_by_medicine=optimizer_metrics[2],
            facilities_protected_from_projected_stockouts=optimizer_metrics[4],
            expiry_risk_quantity_rescued=optimizer_expiry,
        ),
        assumptions=[
            "The planning horizon is 14 days.",
            "Confirmed inbound includes only open non-overdue orders within 14 days.",
            "A batch is eligible only if it remains valid through its estimated arrival date.",
            "Route capacity is an integer planning-period capacity in the route's declared unit.",
            "The MILP objective reduces projected unmet demand before expiry rescue and transport cost.",
        ],
        limitations=[
            "The allocation is advisory and does not mutate inventory or create transfer orders.",
            "Medicine quantities are reported separately because differing quantity units cannot be pooled.",
            "Network service level is the unweighted mean of facility-medicine pair service levels.",
            "Travel, cost, route, handling, cold-chain, and shared allocation assumptions are synthetic.",
            "The model is a one-period allocation and does not re-optimize future demand or subsequent expiry.",
        ],
    )

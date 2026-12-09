from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DatasetMetadata,
    Facility,
    InventoryBatch,
    Medicine,
    TransportRoute,
)
from app.schemas.supply_intelligence import (
    InventoryPositionRecord,
    TransferEdgeRecord,
    TransferEligibilityResponse,
)


def get_transfer_eligibility(
    session: Session,
    dataset_id: str,
    positions: list[InventoryPositionRecord],
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
) -> TransferEligibilityResponse:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")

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
    if facility_id is not None and facility_id not in facilities:
        raise LookupError(f"Unknown facility ID: {facility_id}")
    if medicine_id is not None and medicine_id not in medicines:
        raise LookupError(f"Unknown medicine ID: {medicine_id}")

    routes = {
        (route.origin_facility_id, route.destination_facility_id): route
        for route in session.scalars(
            select(TransportRoute).where(TransportRoute.dataset_id == dataset_id)
        ).all()
    }
    batches_by_pair: dict[tuple[str, str], list[InventoryBatch]] = defaultdict(list)
    for batch in session.scalars(
        select(InventoryBatch).where(InventoryBatch.dataset_id == dataset_id)
    ).all():
        batches_by_pair[(batch.facility_id, batch.medicine_id)].append(batch)

    positions_by_pair = {
        (position.facility_id, position.medicine_id): position
        for position in positions
    }
    edges: list[TransferEdgeRecord] = []
    rejection_counts: Counter[str] = Counter()

    selected_facilities = [
        item for item in facilities.values()
        if facility_id is None or item.id == facility_id
    ]
    selected_medicines = [
        item for item in medicines.values()
        if medicine_id is None or item.id == medicine_id
    ]
    for medicine in selected_medicines:
        for donor in selected_facilities:
            donor_position = positions_by_pair.get((donor.id, medicine.id))
            if donor_position is None:
                continue
            for receiver in selected_facilities:
                if donor.id == receiver.id:
                    continue
                receiver_position = positions_by_pair.get((receiver.id, medicine.id))
                if receiver_position is None:
                    continue

                reasons: list[str] = []
                route = routes.get((donor.id, receiver.id))
                route_available = bool(route and route.is_available)
                if not route_available:
                    reasons.append("no_available_route")
                travel_hours = route.travel_time_hours if route else None
                travel_days = (
                    int(travel_hours // 24) + (1 if travel_hours % 24 else 0)
                    if travel_hours is not None
                    else None
                )
                arrival = (
                    metadata.as_of_date + timedelta(days=travel_days)
                    if travel_days is not None
                    else None
                )

                forecast_7 = receiver_position.safeguarded_demand_next_7_days
                inbound_7 = receiver_position.incoming_quantity_within_7_days
                shortage = (
                    max(
                        0.0,
                        (forecast_7 or 0.0)
                        + receiver_position.safety_stock
                        - receiver_position.unexpired_usable_quantity
                        - inbound_7,
                    )
                    if receiver_position.safeguarded_demand_next_7_days is not None
                    else 0.0
                )
                if shortage <= 0:
                    reasons.append("receiver_has_no_demonstrated_shortage")

                donor_surplus = max(
                    0,
                    donor_position.unexpired_usable_quantity
                    - donor_position.safety_stock,
                )
                if donor_surplus <= 0:
                    reasons.append("donor_below_safety_stock")

                capacity = route.capacity_units if route else None
                eligible_batches: list[InventoryBatch] = []
                if arrival is not None:
                    eligible_batches = [
                        batch
                        for batch in batches_by_pair[(donor.id, medicine.id)]
                        if batch.expires_on >= arrival
                        and batch.quantity_on_hand - batch.quantity_reserved > 0
                    ]
                if not eligible_batches:
                    reasons.append("no_valid_donor_batches_for_arrival")

                batch_capacity = sum(
                    batch.quantity_on_hand - batch.quantity_reserved
                    for batch in eligible_batches
                )
                limits = [donor_surplus, int(shortage), batch_capacity]
                if capacity is not None:
                    limits.append(capacity)
                maximum = max(0, min(limits))
                if capacity is not None and capacity <= 0:
                    reasons.append("route_capacity_exceeded")

                eligible = not reasons and maximum > 0
                if eligible is False and maximum == 0 and not reasons:
                    reasons.append("quantity_limit_not_met")
                for reason in reasons:
                    rejection_counts[reason] += 1

                edges.append(
                    TransferEdgeRecord(
                        donor_facility_id=donor.id,
                        donor_facility_name=donor.name,
                        receiver_facility_id=receiver.id,
                        receiver_facility_name=receiver.name,
                        medicine_id=medicine.id,
                        medicine_name=medicine.name,
                        quantity_unit=medicine.quantity_unit,
                        eligible_donor_batch_ids=[
                            batch.id for batch in sorted(
                                eligible_batches,
                                key=lambda item: (item.expires_on, item.id),
                            )
                        ],
                        maximum_transferable_quantity=maximum,
                        receiver_shortage=round(shortage, 4),
                        donor_safety_stock=donor_position.safety_stock,
                        donor_usable_stock=donor_position.unexpired_usable_quantity,
                        route_id=route.id if route else None,
                        route_available=route_available,
                        route_travel_time_hours=travel_hours,
                        route_capacity=capacity,
                        estimated_arrival_date=arrival,
                        batch_expiry_eligible=bool(eligible_batches),
                        eligible=eligible,
                        rejection_reasons=reasons,
                    )
                )

    eligible_count = sum(1 for edge in edges if edge.eligible)
    return TransferEligibilityResponse(
        dataset_id=dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=metadata.as_of_date,
        eligible_edge_count=eligible_count,
        rejected_edge_count=len(edges) - eligible_count,
        rejection_counts=dict(rejection_counts),
        edges=edges,
    )

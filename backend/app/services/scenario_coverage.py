from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from math import ceil, floor

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DailyConsumption,
    DatasetMetadata,
    Facility,
    InventoryBatch,
    InventoryMovement,
    Medicine,
    PurchaseOrder,
    SupplierMedicine,
    TransportRoute,
)
from app.schemas.forecasting import ForecastRecord, StockoutRiskRecord
from app.services.stockout_intelligence import get_forecasts, get_stockout_risks


@dataclass(frozen=True)
class TransferCandidate:
    medicine_name: str
    quantity_unit: str
    donor_name: str
    receiver_name: str
    quantity: int
    donor_usable_stock: int
    donor_safety_stock: int
    receiver_shortage: float
    receiver_inbound_due_within_14_days: int
    route_id: str
    travel_time_hours: float
    route_capacity: int
    arrival_date: date


@dataclass(frozen=True)
class ExpiryExample:
    batch: InventoryBatch
    medicine: Medicine
    facility: Facility
    forecast_demand_before_expiry: float
    estimated_remaining_at_expiry: float


@dataclass(frozen=True)
class ProcurementExample:
    medicine: Medicine
    network_usable_stock: int
    forecast_demand_14_days: float
    inbound_due_within_14_days: int
    estimated_gap: float
    supplier_lead_time_days: int
    supplier_minimum_order_quantity: int
    overdue_open_order_quantity: int


@dataclass(frozen=True)
class ScenarioCoverage:
    dataset_id: str
    as_of_date: date
    facility_count: int
    medicine_count: int
    zero_stock_pairs: int
    positive_stock_pairs: int
    risk_counts: dict[str, int]
    healthy_example: StockoutRiskRecord
    upcoming_stockout_example: StockoutRiskRecord
    upcoming_stockout_open_orders: tuple[PurchaseOrder, ...]
    transfer_candidate_count: int
    transfer_examples: tuple[TransferCandidate, ...]
    zero_forecast_warning_pairs: int
    near_expiry_batch_count: int
    expiry_example: ExpiryExample
    expired_batch_count: int
    expiry_writeoff_quantity: int
    purchase_order_count: int
    received_order_count: int
    open_order_count: int
    delayed_order_count: int
    short_delivered_order_count: int
    procurement_gap_medicine_count: int
    procurement_example: ProcurementExample


def analyze_scenario_coverage(
    session: Session, dataset_id: str
) -> ScenarioCoverage:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    facilities = session.scalars(
        select(Facility)
        .where(Facility.dataset_id == dataset_id)
        .order_by(Facility.id)
    ).all()
    medicines = session.scalars(
        select(Medicine)
        .where(Medicine.dataset_id == dataset_id)
        .order_by(Medicine.id)
    ).all()
    batches = session.scalars(
        select(InventoryBatch).where(InventoryBatch.dataset_id == dataset_id)
    ).all()
    histories = session.scalars(
        select(DailyConsumption)
        .where(DailyConsumption.dataset_id == dataset_id)
        .order_by(
            DailyConsumption.facility_id,
            DailyConsumption.medicine_id,
            DailyConsumption.consumption_date,
        )
    ).all()
    routes = session.scalars(
        select(TransportRoute).where(TransportRoute.dataset_id == dataset_id)
    ).all()
    orders = session.scalars(
        select(PurchaseOrder).where(PurchaseOrder.dataset_id == dataset_id)
    ).all()
    supplier_links = session.scalars(
        select(SupplierMedicine).where(SupplierMedicine.dataset_id == dataset_id)
    ).all()
    movements = session.scalars(
        select(InventoryMovement).where(
            InventoryMovement.dataset_id == dataset_id,
            InventoryMovement.movement_type == "expiry",
        )
    ).all()

    forecasts: dict[tuple[str, str], ForecastRecord] = {
        (record.facility_id, record.medicine_id): record
        for record in get_forecasts(session, dataset_id, horizon=14).forecasts
    }
    risks: dict[tuple[str, str], StockoutRiskRecord] = {
        (record.facility_id, record.medicine_id): record
        for record in get_stockout_risks(session, dataset_id).risks
    }
    batches_by_pair: dict[tuple[str, str], list[InventoryBatch]] = {}
    histories_by_pair: dict[tuple[str, str], list[DailyConsumption]] = {}
    for batch in batches:
        batches_by_pair.setdefault((batch.facility_id, batch.medicine_id), []).append(batch)
    for row in histories:
        histories_by_pair.setdefault((row.facility_id, row.medicine_id), []).append(row)

    usable_by_pair: dict[tuple[str, str], int] = {}
    zero_forecast_warning_pairs = 0
    candidates: list[TransferCandidate] = []
    routes_by_direction = {
        (route.origin_facility_id, route.destination_facility_id): route
        for route in routes
    }
    inbound_cutoff = metadata.as_of_date + timedelta(days=14)
    inbound_by_pair: dict[tuple[str, str], int] = {}
    for order in orders:
        if (
            order.status == "open"
            and metadata.as_of_date < order.expected_on <= inbound_cutoff
        ):
            key = (order.facility_id, order.medicine_id)
            inbound_by_pair[key] = inbound_by_pair.get(key, 0) + order.quantity_ordered

    for facility in facilities:
        for medicine in medicines:
            key = (facility.id, medicine.id)
            eligible_batches = [
                batch
                for batch in batches_by_pair.get(key, [])
                if batch.expires_on >= metadata.as_of_date
            ]
            usable_by_pair[key] = max(
                0,
                sum(batch.quantity_on_hand for batch in eligible_batches)
                - sum(batch.quantity_reserved for batch in eligible_batches),
            )

    for facility in facilities:
        for medicine in medicines:
            key = (facility.id, medicine.id)
            eligible_batches = [
                batch
                for batch in batches_by_pair.get(key, [])
                if batch.expires_on >= metadata.as_of_date
            ]
            usable = usable_by_pair[key]
            forecast = forecasts[key]
            history = histories_by_pair[key]
            recent_7 = sum(row.quantity_requested for row in history[-7:])
            recent_14 = sum(row.quantity_requested for row in history[-14:])
            forecast_7 = forecast.predicted_demand_next_7_days or 0.0
            if forecast_7 <= 0 and recent_14 > 0:
                zero_forecast_warning_pairs += 1
            safety_stock = ceil(
                max(
                    forecast_7,
                    float(recent_7),
                    ceil(recent_14 / 2),
                )
            )
            donor_surplus = max(0, usable - safety_stock)
            if donor_surplus <= 0:
                continue

            for receiver in facilities:
                if receiver.id == facility.id:
                    continue
                receiver_key = (receiver.id, medicine.id)
                receiver_forecast = forecasts[receiver_key]
                projected_demand = receiver_forecast.predicted_demand_next_14_days
                if projected_demand is None:
                    continue
                receiver_inbound = inbound_by_pair.get(receiver_key, 0)
                receiver_shortage = max(
                    0.0,
                    projected_demand
                    - usable_by_pair[receiver_key]
                    - receiver_inbound,
                )
                if receiver_shortage <= 0:
                    continue
                route = routes_by_direction.get((facility.id, receiver.id))
                if route is None or not route.is_available:
                    continue
                arrival_date = metadata.as_of_date + timedelta(
                    days=ceil(route.travel_time_hours / 24)
                )
                valid_batch_stock = sum(
                    max(0, batch.quantity_on_hand - batch.quantity_reserved)
                    for batch in eligible_batches
                    if batch.expires_on >= arrival_date
                )
                transfer_quantity = floor(
                    min(
                        donor_surplus,
                        receiver_shortage,
                        route.capacity_units,
                        valid_batch_stock,
                    )
                )
                if transfer_quantity <= 0:
                    continue
                candidates.append(
                    TransferCandidate(
                        medicine_name=medicine.name,
                        quantity_unit=medicine.quantity_unit,
                        donor_name=facility.name,
                        receiver_name=receiver.name,
                        quantity=transfer_quantity,
                        donor_usable_stock=usable,
                        donor_safety_stock=safety_stock,
                        receiver_shortage=receiver_shortage,
                        receiver_inbound_due_within_14_days=receiver_inbound,
                        route_id=route.id,
                        travel_time_hours=route.travel_time_hours,
                        route_capacity=route.capacity_units,
                        arrival_date=arrival_date,
                    )
                )

    candidates.sort(
        key=lambda item: (
            -item.quantity,
            item.medicine_name,
            item.donor_name,
            item.receiver_name,
        )
    )
    transfer_examples: list[TransferCandidate] = []
    seen_medicines: set[str] = set()
    for candidate in candidates:
        if candidate.medicine_name not in seen_medicines:
            transfer_examples.append(candidate)
            seen_medicines.add(candidate.medicine_name)
        if len(transfer_examples) == 3:
            break

    risk_records = list(risks.values())
    healthy_examples = [
        record
        for record in risk_records
        if record.usable_stock > 0
        and record.average_predicted_daily_demand > 0
        and record.estimated_days_of_stock is not None
        and record.estimated_days_of_stock >= 14
    ]
    if not healthy_examples:
        raise ValueError("Generated dataset has no facility with 14 days of usable stock")
    healthy_example = max(
        healthy_examples, key=lambda record: record.estimated_days_of_stock or 0
    )

    upcoming_examples = [
        record
        for record in risk_records
        if record.usable_stock > 0
        and record.estimated_stockout_date is not None
        and record.estimated_stockout_date > metadata.as_of_date
    ]
    if not upcoming_examples:
        raise ValueError("Generated dataset has no forecast-based upcoming stockout")
    upcoming_stockout_example = min(
        upcoming_examples, key=lambda record: record.estimated_stockout_date or date.max
    )
    upcoming_stockout_open_orders = tuple(
        sorted(
            (
                order
                for order in orders
                if order.status == "open"
                and order.facility_id == upcoming_stockout_example.facility_id
                and order.medicine_id == upcoming_stockout_example.medicine_id
            ),
            key=lambda order: (order.expected_on, order.id),
        )
    )

    expiry_movements_by_batch: dict[str, int] = {}
    for movement in movements:
        expiry_movements_by_batch[movement.batch_id] = (
            expiry_movements_by_batch.get(movement.batch_id, 0) + movement.quantity
        )
    near_expiry_candidates: list[ExpiryExample] = []
    expired_batch_count = 0
    for batch in batches:
        if batch.expires_on < metadata.as_of_date:
            expired_batch_count += 1
            continue
        days_until_expiry = (batch.expires_on - metadata.as_of_date).days
        if not 1 <= days_until_expiry <= 30 or batch.quantity_on_hand <= 0:
            continue
        key = (batch.facility_id, batch.medicine_id)
        forecast = forecasts[key]
        available_quantity = max(0, batch.quantity_on_hand - batch.quantity_reserved)
        points = forecast.predicted_daily_demand
        explicit_days = min(days_until_expiry, len(points))
        demand_before_expiry = sum(
            point.predicted_demand for point in points[:explicit_days]
        )
        if days_until_expiry > len(points):
            daily_mean = (
                sum(point.predicted_demand for point in points) / len(points)
                if points
                else 0.0
            )
            demand_before_expiry += (days_until_expiry - len(points)) * daily_mean
        near_expiry_candidates.append(
            ExpiryExample(
                batch=batch,
                medicine=next(item for item in medicines if item.id == batch.medicine_id),
                facility=next(item for item in facilities if item.id == batch.facility_id),
                forecast_demand_before_expiry=demand_before_expiry,
                estimated_remaining_at_expiry=max(
                    0.0, available_quantity - demand_before_expiry
                ),
            )
        )
    at_risk_expiry_candidates = [
        example
        for example in near_expiry_candidates
        if example.estimated_remaining_at_expiry > 0
    ]
    if not at_risk_expiry_candidates:
        raise ValueError("Generated dataset has no positive near-expiry batch at risk")
    expiry_example = max(
        at_risk_expiry_candidates,
        key=lambda example: example.estimated_remaining_at_expiry,
    )
    expiry_writeoff_quantity = sum(movement.quantity for movement in movements)

    received_by_order: dict[str, int] = {}
    for batch in batches:
        if batch.purchase_order_id:
            received_by_order[batch.purchase_order_id] = (
                received_by_order.get(batch.purchase_order_id, 0)
                + batch.quantity_received
            )
    delayed_orders = [
        order
        for order in orders
        if (
            order.received_on is not None and order.received_on > order.expected_on
        )
        or (
            order.status == "open" and order.expected_on < metadata.as_of_date
        )
    ]
    short_delivered_orders = [
        order
        for order in orders
        if order.status == "received"
        and received_by_order.get(order.id, 0) < order.quantity_ordered
    ]
    inbound_by_medicine: dict[str, int] = {}
    overdue_open_by_medicine: dict[str, int] = {}
    inbound_cutoff = metadata.as_of_date + timedelta(days=14)
    for order in orders:
        if order.status != "open":
            continue
        outstanding = max(
            0, order.quantity_ordered - received_by_order.get(order.id, 0)
        )
        if metadata.as_of_date < order.expected_on <= inbound_cutoff:
            inbound_by_medicine[order.medicine_id] = (
                inbound_by_medicine.get(order.medicine_id, 0) + outstanding
            )
        elif order.expected_on < metadata.as_of_date:
            overdue_open_by_medicine[order.medicine_id] = (
                overdue_open_by_medicine.get(order.medicine_id, 0) + outstanding
            )

    procurement_examples: list[ProcurementExample] = []
    for medicine in medicines:
        network_stock = sum(
            usable_by_pair[(facility.id, medicine.id)] for facility in facilities
        )
        projected_demand = sum(
            forecasts[(facility.id, medicine.id)].predicted_demand_next_14_days or 0.0
            for facility in facilities
        )
        due_inbound = inbound_by_medicine.get(medicine.id, 0)
        gap = projected_demand - network_stock - due_inbound
        if gap <= 0:
            continue
        medicine_links = [
            link for link in supplier_links if link.medicine_id == medicine.id
        ]
        fastest_supplier = min(
            medicine_links, key=lambda link: (link.lead_time_days, link.supplier_id)
        )
        procurement_examples.append(
            ProcurementExample(
                medicine=medicine,
                network_usable_stock=network_stock,
                forecast_demand_14_days=projected_demand,
                inbound_due_within_14_days=due_inbound,
                estimated_gap=gap,
                supplier_lead_time_days=fastest_supplier.lead_time_days,
                supplier_minimum_order_quantity=fastest_supplier.minimum_order_quantity,
                overdue_open_order_quantity=overdue_open_by_medicine.get(
                    medicine.id, 0
                ),
            )
        )
    if not procurement_examples:
        raise ValueError("Generated dataset has no medicine with a 14-day network procurement gap")
    procurement_example = max(
        procurement_examples, key=lambda example: example.estimated_gap
    )

    risk_counts: dict[str, int] = {}
    for record in risk_records:
        risk_level = record.risk_level.value
        risk_counts[risk_level] = risk_counts.get(risk_level, 0) + 1
    zero_stock_pairs = sum(value == 0 for value in usable_by_pair.values())

    return ScenarioCoverage(
        dataset_id=dataset_id,
        as_of_date=metadata.as_of_date,
        facility_count=len(facilities),
        medicine_count=len(medicines),
        zero_stock_pairs=zero_stock_pairs,
        positive_stock_pairs=len(usable_by_pair) - zero_stock_pairs,
        risk_counts=risk_counts,
        healthy_example=healthy_example,
        upcoming_stockout_example=upcoming_stockout_example,
        upcoming_stockout_open_orders=upcoming_stockout_open_orders,
        transfer_candidate_count=len(candidates),
        transfer_examples=tuple(transfer_examples),
        zero_forecast_warning_pairs=zero_forecast_warning_pairs,
        near_expiry_batch_count=len(near_expiry_candidates),
        expiry_example=expiry_example,
        expired_batch_count=expired_batch_count,
        expiry_writeoff_quantity=expiry_writeoff_quantity,
        purchase_order_count=len(orders),
        received_order_count=sum(order.status == "received" for order in orders),
        open_order_count=sum(order.status == "open" for order in orders),
        delayed_order_count=len(delayed_orders),
        short_delivered_order_count=len(short_delivered_orders),
        procurement_gap_medicine_count=len(procurement_examples),
        procurement_example=procurement_example,
    )


def render_scenario_coverage_report(coverage: ScenarioCoverage) -> str:
    healthy = coverage.healthy_example
    healthy_days_of_stock = healthy.estimated_days_of_stock
    if healthy_days_of_stock is None:
        raise ValueError("Healthy inventory example is missing estimated days of stock")
    upcoming = coverage.upcoming_stockout_example
    upcoming_orders = "; ".join(
        f"{order.quantity_ordered} {upcoming.quantity_unit} expected "
        f"{order.expected_on.isoformat()} (open)"
        for order in coverage.upcoming_stockout_open_orders
    ) or "none"
    expiry = coverage.expiry_example
    procurement = coverage.procurement_example
    risk_summary = ", ".join(
        f"{level}: {count}" for level, count in sorted(coverage.risk_counts.items())
    )
    transfer_rows = "\n".join(
        "| {medicine_name} | {donor_name} | {receiver_name} | {quantity} {quantity_unit} | "
        "{donor_usable_stock} usable; {donor_safety_stock} retained | "
        "{receiver_shortage:.2f} {quantity_unit} after {receiver_inbound_due_within_14_days} inbound | {route_id} | "
        "{travel_time_hours:.2f} h | {route_capacity} | {arrival_date} |".format(
            **candidate.__dict__
        )
        for candidate in coverage.transfer_examples
    )
    return f"""# Synthetic Scenario Coverage Report

## Dataset and scope

- Dataset ID: `{coverage.dataset_id}`
- As-of date: {coverage.as_of_date.isoformat()}
- Facilities / medicines: {coverage.facility_count} / {coverage.medicine_count}
- All source records are synthetic. Examples below are calculated from the persisted dataset and the stockout/forecast services.

## Coverage summary

| Measure | Actual result |
|---|---:|
| Facility–medicine combinations with zero usable stock | {coverage.zero_stock_pairs} |
| Combinations with positive usable stock | {coverage.positive_stock_pairs} |
| Stockout-risk records | {risk_summary} |
| Standalone transfer candidate edges passing inventory, safety, batch-date, route, and capacity checks | {coverage.transfer_candidate_count} |
| Zero 7-day forecast pairs with positive requested demand in the last 14 days (conservatively flagged) | {coverage.zero_forecast_warning_pairs} |
| Positive-stock batches expiring within 30 days | {coverage.near_expiry_batch_count} |
| Expired batches at the as-of date | {coverage.expired_batch_count} |
| Actual expiry write-off movement quantity | {coverage.expiry_writeoff_quantity} |
| Purchase orders: total / received / open | {coverage.purchase_order_count} / {coverage.received_order_count} / {coverage.open_order_count} |
| Delayed or overdue-open orders | {coverage.delayed_order_count} |
| Received orders with a short delivery | {coverage.short_delivered_order_count} |
| Medicines with a forecast-based network procurement gap | {coverage.procurement_gap_medicine_count} |

Transfer candidates are **standalone edges**, not a jointly allocated plan. A donor’s stock can appear in more than one edge; an optimizer must enforce shared donor and route capacity across selected transfers.

## Deterministic demand and safety assumptions

- Receiver shortage is `max(0, forecast demand over 14 days - current usable inventory - non-overdue open orders due within 14 days)`.
- Donor safety stock is the maximum of the selected forecast’s next-7-day demand, requested demand in the latest 7 days, and half the latest 14-day requested demand (a rounded 7-day recent-demand proxy).
- A zero 7-day forecast with positive recent requested demand is flagged; the safety buffer still uses observed demand and a zero forecast alone cannot create a transferable surplus.
- Candidate quantity is the integer minimum of donor stock above safety, receiver shortage, available route capacity, and unreserved donor batch quantity valid on arrival.
- Arrival date is the dataset as-of date plus the ceiling of route travel hours divided by 24. This is a deterministic demonstration rule, not dispatch planning.
- Procurement compares network usable inventory plus open, non-overdue orders expected within 14 days against the sum of facility 14-day forecasts. Overdue open orders are not treated as reliable in-horizon supply.
- Expiry exposure is an estimate: unreserved batch stock less the forecasted demand at that facility through the expiry date, floored at zero. It is not a guaranteed wastage quantity.

## 1. Upcoming stockout

| Facility | Medicine | Usable stock | Forecast demand (14 days) | Estimated stockout | Risk |
|---|---|---:|---:|---|---|
| {upcoming.facility_name} | {upcoming.medicine_name} | {upcoming.usable_stock:g} {upcoming.quantity_unit} | {upcoming.predicted_demand_next_14_days or 0:.2f} {upcoming.quantity_unit} | {upcoming.estimated_stockout_date} | {upcoming.risk_level.value} |

The stockout service excludes incoming orders. Open orders for this pair: {upcoming_orders}. These expected dates are not modeled in its stockout date.

## 2. Healthy inventory

The example below has at least 14 estimated days of stock using the selected forecast.

| Facility | Medicine | Usable stock | Forecast average/day | Estimated days of stock |
|---|---|---:|---:|---:|
| {healthy.facility_name} | {healthy.medicine_name} | {healthy.usable_stock:g} {healthy.quantity_unit} | {healthy.average_predicted_daily_demand:.2f} {healthy.quantity_unit}/day | {healthy_days_of_stock:.2f} |

## 3–4. Transferable donor surplus and same-medicine receiver shortage

The first rows below are distinct-medicine examples among the {coverage.transfer_candidate_count} eligible standalone edges.

| Medicine | Donor | Receiver | Candidate quantity | Donor stock / safety retained | Receiver 14-day shortage after inbound | Available route | Transit | Capacity | Arrival |
|---|---|---|---:|---|---:|---|---:|---:|---|
{transfer_rows}

These are synthetic proposals for evaluation only. No inventory is changed and no transfer is approved.

## 5. Approaching-expiry batch

| Facility | Medicine | Batch | On hand | Reserved | Unreserved stock | Expires | Forecast demand before expiry | Estimated remainder at expiry |
|---|---|---|---:|---:|---:|---|---:|---:|
| {expiry.facility.name} | {expiry.medicine.name} | `{expiry.batch.batch_code}` | {expiry.batch.quantity_on_hand} {expiry.medicine.quantity_unit} | {expiry.batch.quantity_reserved} | {max(0, expiry.batch.quantity_on_hand - expiry.batch.quantity_reserved)} {expiry.medicine.quantity_unit} | {expiry.batch.expires_on} | {expiry.forecast_demand_before_expiry:.2f} {expiry.medicine.quantity_unit} | {expiry.estimated_remaining_at_expiry:.2f} {expiry.medicine.quantity_unit} |

Expired batches are written off through `expiry` inventory movements; their ending on-hand balance is zero. The report counts actual expiry movement quantities rather than treating original batch receipts as wastage.

## 6. Network procurement gap

| Medicine | Network usable stock | Forecast demand (14 days) | Non-overdue open inbound due in horizon | Estimated gap | Fastest supplier lead time | Minimum order quantity | Overdue open quantity not counted |
|---|---:|---:|---:|---:|---:|---:|---:|
| {procurement.medicine.name} | {procurement.network_usable_stock} {procurement.medicine.quantity_unit} | {procurement.forecast_demand_14_days:.2f} {procurement.medicine.quantity_unit} | {procurement.inbound_due_within_14_days} {procurement.medicine.quantity_unit} | {procurement.estimated_gap:.2f} {procurement.medicine.quantity_unit} | {procurement.supplier_lead_time_days} days | {procurement.supplier_minimum_order_quantity} {procurement.medicine.quantity_unit} | {procurement.overdue_open_order_quantity} {procurement.medicine.quantity_unit} |

This is a demonstrated network gap, not an implemented procurement recommendation. No purchase quantity is automatically calculated or ordered.

## Limitations

- The risk thresholds, selected forecasts, demand proxy for safety stock, and 14-day planning horizon are illustrative, not clinically validated.
- Routes, supplier performance, and data are synthetic. Route travel time does not establish geographic proximity or real operational availability.
- The candidate list does not solve allocation conflicts between transfers.
- Open orders do not carry a revised estimated arrival date after a delay; overdue quantities are conservatively excluded from in-horizon supply.
"""

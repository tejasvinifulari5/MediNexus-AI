from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import math
from collections.abc import Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DailyConsumption,
    DatasetMetadata,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    Supplier,
)
from app.schemas.forecasting import DataSufficiency, ForecastRecord
from app.schemas.supply_intelligence import (
    InboundOrderRecord,
    InventoryPositionCollectionResponse,
    InventoryPositionRecord,
)
from app.services.point_in_time import (
    PointInTimeBatch,
    PointInTimeOrder,
    PointInTimeSnapshot,
    build_point_in_time_snapshot,
)


_EPSILON = 1e-9


def build_inventory_position(
    facility: Facility,
    medicine: Medicine,
    batches: Sequence[InventoryBatch | PointInTimeBatch],
    orders: Sequence[PurchaseOrder | PointInTimeOrder],
    consumption: Sequence[DailyConsumption],
    forecast: ForecastRecord,
    as_of_date: date,
    supplier_names: Mapping[str, str],
) -> InventoryPositionRecord:
    physical_on_hand = sum(batch.quantity_on_hand for batch in batches)
    reserved = sum(batch.quantity_reserved for batch in batches)
    expired_batches = [
        batch for batch in batches if batch.expires_on < as_of_date
    ]
    unexpired_batches = [
        batch for batch in batches if batch.expires_on >= as_of_date
    ]
    expired_quantity = sum(batch.quantity_on_hand for batch in expired_batches)
    usable = sum(
        max(0, batch.quantity_on_hand - batch.quantity_reserved)
        for batch in unexpired_batches
    )

    received_by_order: dict[str, int] = defaultdict(int)
    for batch in batches:
        if batch.purchase_order_id is not None:
            received_by_order[batch.purchase_order_id] += batch.quantity_received

    confirmed_orders: list[InboundOrderRecord] = []
    overdue_orders: list[InboundOrderRecord] = []
    incoming_7 = 0
    incoming_14 = 0
    inbound_cutoff_7 = as_of_date + timedelta(days=7)
    inbound_cutoff_14 = as_of_date + timedelta(days=14)
    for order in orders:
        if (
            order.facility_id != facility.id
            or order.medicine_id != medicine.id
            or order.status != "open"
        ):
            continue
        outstanding = max(
            0, order.quantity_ordered - received_by_order[order.id]
        )
        if outstanding == 0:
            continue
        supplier_name = supplier_names.get(order.supplier_id)
        if supplier_name is None:
            raise ValueError(
                f"Purchase order {order.id} references an unknown supplier"
            )
        order_record = InboundOrderRecord(
            order_id=order.id,
            supplier_id=order.supplier_id,
            supplier_name=supplier_name,
            quantity=outstanding,
            expected_on=order.expected_on,
        )
        if order.expected_on < as_of_date:
            overdue_orders.append(order_record)
            continue
        confirmed_orders.append(order_record)
        if order.expected_on <= inbound_cutoff_7:
            incoming_7 += outstanding
        if order.expected_on <= inbound_cutoff_14:
            incoming_14 += outstanding

    recent_rows = list(consumption[-14:])
    recent_7_rows = recent_rows[-7:]
    recent_14_total = sum(row.quantity_requested for row in recent_rows)
    recent_7_total = sum(row.quantity_requested for row in recent_7_rows)
    recent_average = (
        recent_14_total / len(recent_rows) if recent_rows else 0.0
    )
    sufficient = forecast.data_sufficiency_status == DataSufficiency.SUFFICIENT
    raw_daily_demand = [
        point.predicted_demand for point in forecast.predicted_daily_demand
    ]
    safeguard_applied = (
        sufficient
        and bool(raw_daily_demand)
        and all(value <= _EPSILON for value in raw_daily_demand)
        and recent_average > _EPSILON
    )
    if safeguard_applied:
        safeguarded_7 = recent_average * 7
        safeguarded_14 = recent_average * 14
    elif sufficient:
        safeguarded_7 = sum(raw_daily_demand[:7])
        safeguarded_14 = sum(raw_daily_demand[:14])
    else:
        safeguarded_7 = None
        safeguarded_14 = None

    forecast_7 = forecast.predicted_demand_next_7_days
    safety_stock = math.ceil(
        max(
            forecast_7 or 0.0,
            float(recent_7_total),
            math.ceil(recent_14_total / 2),
        )
    )
    projected_available = (
        usable + incoming_14 - safeguarded_14
        if safeguarded_14 is not None
        else None
    )

    return InventoryPositionRecord(
        facility_id=facility.id,
        facility_name=facility.name,
        medicine_id=medicine.id,
        medicine_name=medicine.name,
        quantity_unit=medicine.quantity_unit,
        physical_on_hand_quantity=physical_on_hand,
        reserved_quantity=reserved,
        expired_quantity=expired_quantity,
        unexpired_usable_quantity=usable,
        confirmed_incoming_quantity=sum(
            order.quantity for order in confirmed_orders
        ),
        incoming_quantity_within_7_days=incoming_7,
        incoming_quantity_within_14_days=incoming_14,
        overdue_open_order_quantity=sum(
            order.quantity for order in overdue_orders
        ),
        confirmed_inbound_orders=confirmed_orders,
        overdue_open_orders=overdue_orders,
        average_recent_daily_demand=round(recent_average, 4),
        forecast_demand_next_7_days=forecast_7,
        forecast_demand_next_14_days=forecast.predicted_demand_next_14_days,
        safeguarded_demand_next_7_days=(
            round(safeguarded_7, 4) if safeguarded_7 is not None else None
        ),
        safeguarded_demand_next_14_days=(
            round(safeguarded_14, 4) if safeguarded_14 is not None else None
        ),
        recent_demand_safeguard_applied=safeguard_applied,
        safety_stock=safety_stock,
        projected_available_inventory_14_days=(
            round(projected_available, 4)
            if projected_available is not None
            else None
        ),
        is_synthetic=facility.is_synthetic and medicine.is_synthetic,
    )


def get_inventory_positions(
    session: Session,
    dataset_id: str,
    forecasts: Sequence[ForecastRecord],
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
    as_of_date: date | None = None,
    point_in_time_snapshot: PointInTimeSnapshot | None = None,
) -> InventoryPositionCollectionResponse:
    if point_in_time_snapshot is not None:
        if (
            as_of_date is None
            or point_in_time_snapshot.dataset_id != dataset_id
            or point_in_time_snapshot.cutoff_date != as_of_date
        ):
            raise ValueError(
                "A point-in-time snapshot must match the requested dataset and cutoff"
            )
        snapshot = point_in_time_snapshot
    elif as_of_date is not None:
        snapshot = build_point_in_time_snapshot(session, dataset_id, as_of_date)
    else:
        snapshot = None

    metadata = snapshot.metadata if snapshot is not None else session.get(
        DatasetMetadata, dataset_id
    )
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    if facility_id is not None and snapshot is None:
        facility = session.get(Facility, facility_id)
        if facility is None or facility.dataset_id != dataset_id:
            raise LookupError(f"Unknown facility ID: {facility_id}")
    if medicine_id is not None and snapshot is None:
        medicine = session.get(Medicine, medicine_id)
        if medicine is None or medicine.dataset_id != dataset_id:
            raise LookupError(f"Unknown medicine ID: {medicine_id}")
    if snapshot is not None:
        if facility_id is not None and all(
            item.id != facility_id for item in snapshot.facilities
        ):
            raise LookupError(f"Unknown facility ID: {facility_id}")
        if medicine_id is not None and all(
            item.id != medicine_id for item in snapshot.medicines
        ):
            raise LookupError(f"Unknown medicine ID: {medicine_id}")

    if snapshot is not None:
        facilities = [
            item
            for item in snapshot.facilities
            if facility_id is None or item.id == facility_id
        ]
        medicines = [
            item
            for item in snapshot.medicines
            if medicine_id is None or item.id == medicine_id
        ]
    else:
        facilities_query = select(Facility).where(Facility.dataset_id == dataset_id)
        medicines_query = select(Medicine).where(Medicine.dataset_id == dataset_id)
        if facility_id is not None:
            facilities_query = facilities_query.where(Facility.id == facility_id)
        if medicine_id is not None:
            medicines_query = medicines_query.where(Medicine.id == medicine_id)
        facilities = session.scalars(facilities_query.order_by(Facility.id)).all()
        medicines = session.scalars(medicines_query.order_by(Medicine.id)).all()
    facility_ids = [facility.id for facility in facilities]
    medicine_ids = [medicine.id for medicine in medicines]
    forecast_by_pair = {
        (record.facility_id, record.medicine_id): record for record in forecasts
    }

    batches_by_pair: dict[
        tuple[str, str], list[InventoryBatch | PointInTimeBatch]
    ] = defaultdict(list)
    if snapshot is not None:
        batch_rows = (
            batch
            for batch in snapshot.batches
            if batch.facility_id in facility_ids
            and batch.medicine_id in medicine_ids
        )
    else:
        batch_rows = iter(
            session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == dataset_id,
                    InventoryBatch.facility_id.in_(facility_ids),
                    InventoryBatch.medicine_id.in_(medicine_ids),
                )
            )
        )
    for batch in batch_rows:
        batches_by_pair[(batch.facility_id, batch.medicine_id)].append(batch)

    orders_by_pair: dict[
        tuple[str, str], list[PurchaseOrder | PointInTimeOrder]
    ] = defaultdict(list)
    if snapshot is not None:
        order_rows = (
            order
            for order in snapshot.orders
            if order.facility_id in facility_ids
            and order.medicine_id in medicine_ids
        )
    else:
        order_rows = iter(
            session.scalars(
                select(PurchaseOrder).where(
                    PurchaseOrder.dataset_id == dataset_id,
                    PurchaseOrder.facility_id.in_(facility_ids),
                    PurchaseOrder.medicine_id.in_(medicine_ids),
                )
            )
        )
    for order in order_rows:
        orders_by_pair[(order.facility_id, order.medicine_id)].append(order)

    consumption_by_pair: dict[tuple[str, str], list[DailyConsumption]] = defaultdict(list)
    if snapshot is not None:
        consumption_rows = (
            row
            for row in snapshot.demand_rows
            if row.facility_id in facility_ids and row.medicine_id in medicine_ids
        )
    else:
        consumption_rows = iter(
            session.scalars(
                select(DailyConsumption)
                .where(
                    DailyConsumption.dataset_id == dataset_id,
                    DailyConsumption.facility_id.in_(facility_ids),
                    DailyConsumption.medicine_id.in_(medicine_ids),
                )
                .order_by(
                    DailyConsumption.facility_id,
                    DailyConsumption.medicine_id,
                    DailyConsumption.consumption_date,
                )
            )
        )
    for row in consumption_rows:
        consumption_by_pair[(row.facility_id, row.medicine_id)].append(row)

    supplier_rows = (
        snapshot.suppliers
        if snapshot is not None
        else session.scalars(
            select(Supplier).where(Supplier.dataset_id == dataset_id)
        )
    )
    supplier_names = {supplier.id: supplier.name for supplier in supplier_rows}
    positions: list[InventoryPositionRecord] = []
    for facility in facilities:
        for medicine in medicines:
            key = (facility.id, medicine.id)
            forecast = forecast_by_pair.get(key)
            if forecast is None:
                raise ValueError(
                    f"Forecast data is missing for {facility.id}/{medicine.id}"
                )
            positions.append(
                build_inventory_position(
                    facility,
                    medicine,
                    batches_by_pair[key],
                    orders_by_pair[key],
                    consumption_by_pair[key],
                    forecast,
                    snapshot.cutoff_date if snapshot is not None else metadata.as_of_date,
                    supplier_names,
                )
            )

    return InventoryPositionCollectionResponse(
        dataset_id=metadata.dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=snapshot.cutoff_date if snapshot is not None else metadata.as_of_date,
        positions=positions,
    )

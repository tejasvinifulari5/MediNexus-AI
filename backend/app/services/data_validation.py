from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import math

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import GENERATOR_VERSION
from app.models import (
    DailyConsumption,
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


class DatasetValidationError(ValueError):
    """Raised when persisted dataset records violate required invariants."""


def _validate_dataset_without_autoflush(session: Session, dataset_id: str) -> None:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise DatasetValidationError(f"Dataset {dataset_id!r} does not exist")
    if not metadata.is_synthetic:
        raise DatasetValidationError("Dataset metadata must be marked synthetic")

    foreign_key_errors = session.execute(text("PRAGMA foreign_key_check")).all()
    if foreign_key_errors:
        raise DatasetValidationError(f"Foreign-key violations found: {foreign_key_errors[:5]}")

    expected_counts = (
        (Facility, metadata.facility_count, "facilities"),
        (Medicine, metadata.medicine_count, "medicines"),
        (Supplier, metadata.supplier_count, "suppliers"),
    )
    for model, expected, label in expected_counts:
        actual = session.scalar(
            select(func.count()).select_from(model).where(model.dataset_id == dataset_id)
        )
        if actual != expected:
            raise DatasetValidationError(
                f"Expected {expected} {label}, found {actual}"
            )
    if metadata.period_start + timedelta(days=metadata.historical_days - 1) != metadata.as_of_date:
        raise DatasetValidationError("Historical period does not end on the dataset as-of date")

    scoped_models = (
        Facility,
        Medicine,
        Supplier,
        SupplierMedicine,
        InventoryBatch,
        DailyConsumption,
        TransportRoute,
        PurchaseOrder,
        InventoryMovement,
    )
    for model in scoped_models:
        records = session.scalars(
            select(model).where(model.dataset_id == dataset_id)
        ).all()
        if any(not record.is_synthetic for record in records):
            raise DatasetValidationError(
                f"{model.__tablename__} contains a record without synthetic provenance"
            )

    medicines = {
        medicine.id: medicine
        for medicine in session.scalars(
            select(Medicine).where(Medicine.dataset_id == dataset_id)
        )
    }
    facilities = session.scalars(
        select(Facility).where(Facility.dataset_id == dataset_id)
    ).all()
    supplier_medicine_rows = session.scalars(
        select(SupplierMedicine).where(SupplierMedicine.dataset_id == dataset_id)
    ).all()
    supplier_medicines = {
        (row.supplier_id, row.medicine_id): row for row in supplier_medicine_rows
    }
    covered_medicines = {medicine_id for _, medicine_id in supplier_medicines}
    if covered_medicines != set(medicines):
        raise DatasetValidationError("One or more medicines have no supplier coverage")

    orders = session.scalars(
        select(PurchaseOrder).where(PurchaseOrder.dataset_id == dataset_id)
    ).all()
    orders_by_id = {order.id: order for order in orders}
    batch_rows = session.scalars(
        select(InventoryBatch).where(InventoryBatch.dataset_id == dataset_id)
    ).all()
    batches_by_id = {batch.id: batch for batch in batch_rows}
    for batch in batch_rows:
        if batch.quantity_received <= 0 or batch.quantity_on_hand < 0:
            raise DatasetValidationError(f"Invalid quantities on batch {batch.id}")
        if not 0 <= batch.quantity_reserved <= batch.quantity_on_hand:
            raise DatasetValidationError(f"Invalid reservation on batch {batch.id}")
        if batch.expires_on < batch.received_on:
            raise DatasetValidationError(f"Invalid dates on batch {batch.id}")
        if batch.received_on > metadata.as_of_date:
            raise DatasetValidationError(f"Batch {batch.id} was received after the as-of date")
        if not math.isfinite(batch.unit_cost) or batch.unit_cost < 0:
            raise DatasetValidationError(f"Invalid unit cost on batch {batch.id}")
        if batch.quantity_unit != medicines[batch.medicine_id].quantity_unit:
            raise DatasetValidationError(f"Unit mismatch on batch {batch.id}")
        if (batch.supplier_id, batch.medicine_id) not in supplier_medicines:
            raise DatasetValidationError(f"Missing supplier coverage for batch {batch.id}")
        if batch.purchase_order_id is not None:
            order = orders_by_id.get(batch.purchase_order_id)
            if order is None:
                raise DatasetValidationError(
                    f"Batch {batch.id} references an unknown purchase order"
                )
            if (
                order.facility_id != batch.facility_id
                or order.medicine_id != batch.medicine_id
                or order.supplier_id != batch.supplier_id
            ):
                raise DatasetValidationError(
                    f"Batch {batch.id} does not match its purchase order"
                )
            if (
                order.status != "received"
                or order.received_on is None
                or batch.received_on > order.received_on
            ):
                raise DatasetValidationError(
                    f"Batch {batch.id} is not backed by a received purchase order"
                )

    consumption_rows = session.scalars(
        select(DailyConsumption).where(DailyConsumption.dataset_id == dataset_id)
    ).all()
    consumption_by_pair: dict[tuple[str, str], list[DailyConsumption]] = defaultdict(list)
    for row in consumption_rows:
        if row.quantity_fulfilled > row.quantity_requested:
            raise DatasetValidationError(
                f"Fulfilled demand exceeds requested demand on {row.consumption_date}"
            )
        if row.quantity_unit != medicines[row.medicine_id].quantity_unit:
            raise DatasetValidationError(
                f"Unit mismatch in consumption for {row.facility_id}/{row.medicine_id}"
            )
        consumption_by_pair[(row.facility_id, row.medicine_id)].append(row)

    expected_dates = [
        metadata.period_start + timedelta(days=offset)
        for offset in range(metadata.historical_days)
    ]
    expected_pairs = {
        (facility.id, medicine_id)
        for facility in facilities
        for medicine_id in medicines
    }
    if set(consumption_by_pair) != expected_pairs:
        raise DatasetValidationError("Consumption does not cover every facility-medicine pair")
    for pair, rows in consumption_by_pair.items():
        dates = sorted(row.consumption_date for row in rows)
        if dates != expected_dates:
            raise DatasetValidationError(
                f"Consumption dates are incomplete or duplicated for {pair}"
            )

    movement_rows = session.scalars(
        select(InventoryMovement).where(InventoryMovement.dataset_id == dataset_id)
    ).all()
    movements_by_batch: dict[str, list[InventoryMovement]] = defaultdict(list)
    issued_totals: dict[tuple[str, str, object], int] = defaultdict(int)
    receipts_by_order: dict[str, int] = defaultdict(int)
    receipt_dates_by_order: dict[str, list[date]] = defaultdict(list)
    for movement in movement_rows:
        if movement.quantity <= 0:
            raise DatasetValidationError(f"Invalid movement quantity on {movement.id}")
        if movement.movement_date > metadata.as_of_date:
            raise DatasetValidationError(f"Movement {movement.id} is after the as-of date")
        if movement.quantity_unit != medicines[movement.medicine_id].quantity_unit:
            raise DatasetValidationError(f"Unit mismatch on movement {movement.id}")
        movements_by_batch[movement.batch_id].append(movement)
        if movement.movement_type in ("opening", "receipt"):
            batch = batches_by_id.get(movement.batch_id)
            if batch is not None and batch.purchase_order_id is not None:
                receipts_by_order[batch.purchase_order_id] += movement.quantity
                receipt_dates_by_order[batch.purchase_order_id].append(
                    movement.movement_date
                )
        if movement.movement_type == "issue":
            issued_totals[
                (movement.facility_id, movement.medicine_id, movement.movement_date)
            ] += movement.quantity

    for batch in batch_rows:
        batch_movements = sorted(
            movements_by_batch[batch.id],
            key=lambda movement: (movement.movement_date, movement.id),
        )
        receipt_movements = [
            movement
            for movement in batch_movements
            if movement.movement_type in ("opening", "receipt")
        ]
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
            raise DatasetValidationError(
                f"Receipt movements do not match batch {batch.id}"
            )
        if metadata.generator_version == GENERATOR_VERSION:
            expected_movement_type = (
                "receipt" if batch.purchase_order_id is not None else "opening"
            )
            if receipt_movements[0].movement_type != expected_movement_type:
                raise DatasetValidationError(
                    f"Receipt movement type does not match batch {batch.id}"
                )

        balance = 0
        for movement in batch_movements:
            if movement.movement_date < batch.received_on:
                raise DatasetValidationError(
                    f"Movement {movement.id} occurs before batch receipt"
                )
            if movement.movement_type in ("opening", "receipt"):
                balance += movement.quantity
                continue
            if movement.movement_type == "issue" and movement.movement_date > batch.expires_on:
                raise DatasetValidationError(
                    f"Issue movement {movement.id} occurs after batch expiry"
                )
            if movement.movement_type == "expiry" and movement.movement_date <= batch.expires_on:
                raise DatasetValidationError(
                    f"Expiry movement {movement.id} occurs before the expiry day ended"
                )
            if movement.quantity > balance:
                raise DatasetValidationError(
                    f"Inventory movement exceeds batch balance for {batch.id}"
                )
            balance -= movement.quantity

        if balance != batch.quantity_on_hand:
            raise DatasetValidationError(
                f"Inventory movement balance does not match batch {batch.id}"
            )
        if batch.expires_on < metadata.as_of_date and balance:
            raise DatasetValidationError(f"Expired batch {batch.id} has remaining stock")
    for row in consumption_rows:
        issued = issued_totals[
            (row.facility_id, row.medicine_id, row.consumption_date)
        ]
        if issued != row.quantity_fulfilled:
            raise DatasetValidationError(
                f"Issue movements do not reconcile with fulfillment on {row.consumption_date}"
            )

    routes = session.scalars(
        select(TransportRoute).where(TransportRoute.dataset_id == dataset_id)
    ).all()
    for route in routes:
        if route.origin_facility_id == route.destination_facility_id:
            raise DatasetValidationError(f"Route {route.id} has identical endpoints")
        if (
            route.capacity_units < 0
            or not math.isfinite(route.travel_time_hours)
            or route.travel_time_hours < 0
            or not math.isfinite(route.cost_per_unit)
            or route.cost_per_unit < 0
            or not route.capacity_unit
        ):
            raise DatasetValidationError(f"Route {route.id} has an invalid constraint")

    for order in orders:
        if order.quantity_unit != medicines[order.medicine_id].quantity_unit:
            raise DatasetValidationError(f"Unit mismatch on purchase order {order.id}")
        if order.expected_on < order.ordered_on:
            raise DatasetValidationError(f"Invalid dates on purchase order {order.id}")
        if order.ordered_on > metadata.as_of_date:
            raise DatasetValidationError(
                f"Purchase order {order.id} was ordered after the as-of date"
            )
        supplier_link = supplier_medicines[(order.supplier_id, order.medicine_id)]
        if order.expected_on != order.ordered_on + timedelta(
            days=supplier_link.lead_time_days
        ):
            raise DatasetValidationError(
                f"Purchase order {order.id} does not match supplier lead time"
            )
        if order.status == "received" and order.received_on is None:
            raise DatasetValidationError(f"Received purchase order {order.id} lacks received_on")
        if order.status != "received" and order.received_on is not None:
            raise DatasetValidationError(
                f"Unreceived purchase order {order.id} has received_on"
            )
        received_quantity = receipts_by_order[order.id]
        if received_quantity > order.quantity_ordered:
            raise DatasetValidationError(
                f"Receipts exceed ordered quantity for purchase order {order.id}"
            )
        if order.status == "received":
            receipt_dates = receipt_dates_by_order[order.id]
            if not receipt_dates or max(receipt_dates) != order.received_on:
                raise DatasetValidationError(
                    f"Purchase order {order.id} receipt date does not match its batches"
                )
        elif received_quantity:
            raise DatasetValidationError(
                f"Unreceived purchase order {order.id} has receipt movements"
            )
        if order.received_on is not None and order.received_on > metadata.as_of_date:
            raise DatasetValidationError(
                f"Purchase order {order.id} was received after the as-of date"
            )

    coverage = session.get(DatasetReservationHistory, dataset_id)
    reservation_event_count = session.scalar(
        select(func.count())
        .select_from(InventoryReservationEvent)
        .where(InventoryReservationEvent.dataset_id == dataset_id)
    ) or 0
    if coverage is not None or reservation_event_count:
        from app.services.reservation_history import (
            ReservationHistoryError,
            ReservationHistoryUnavailable,
            validate_reservation_history,
        )

        try:
            validate_reservation_history(session, dataset_id)
        except (ReservationHistoryError, ReservationHistoryUnavailable) as error:
            raise DatasetValidationError(str(error)) from error


def validate_dataset(session: Session, dataset_id: str) -> None:
    with session.no_autoflush:
        _validate_dataset_without_autoflush(session, dataset_id)

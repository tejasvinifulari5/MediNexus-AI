from __future__ import annotations

import math
from datetime import timedelta
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DatasetMetadata,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    Supplier,
    SupplierMedicine,
)
from app.schemas.supply_intelligence import (
    InventoryPositionRecord,
    ProcurementRecommendationRecord,
    ProcurementRecommendationsResponse,
    SupplierOptionRecord,
)


def _ceil_to_multiple(quantity: float, minimum: int) -> int:
    if minimum <= 0:
        return int(math.ceil(quantity))
    return int(math.ceil(max(0.0, quantity) / minimum) * minimum)


def get_procurement_recommendations(
    session: Session,
    dataset_id: str,
    positions: list[InventoryPositionRecord],
    *,
    medicine_id: str | None = None,
) -> ProcurementRecommendationsResponse:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    if medicine_id is not None:
        medicine = session.get(Medicine, medicine_id)
        if medicine is None or medicine.dataset_id != dataset_id:
            raise LookupError(f"Unknown medicine ID: {medicine_id}")

    medicine_query = select(Medicine).where(Medicine.dataset_id == dataset_id)
    if medicine_id is not None:
        medicine_query = medicine_query.where(Medicine.id == medicine_id)
    medicines = session.scalars(medicine_query.order_by(Medicine.id)).all()
    suppliers = {
        item.id: item
        for item in session.scalars(
            select(Supplier).where(Supplier.dataset_id == dataset_id)
        ).all()
    }
    supplier_links = {
        (item.supplier_id, item.medicine_id): item
        for item in session.scalars(
            select(SupplierMedicine).where(SupplierMedicine.dataset_id == dataset_id)
        ).all()
    }
    batches_by_medicine: dict[str, list[InventoryBatch]] = defaultdict(list)
    for batch in session.scalars(
        select(InventoryBatch).where(InventoryBatch.dataset_id == dataset_id)
    ).all():
        batches_by_medicine[batch.medicine_id].append(batch)
    orders_by_medicine: dict[str, list[PurchaseOrder]] = defaultdict(list)
    for order in session.scalars(
        select(PurchaseOrder).where(PurchaseOrder.dataset_id == dataset_id)
    ).all():
        orders_by_medicine[order.medicine_id].append(order)

    recommendations: list[ProcurementRecommendationRecord] = []
    for medicine in medicines:
        network_usable = sum(
            max(0, batch.quantity_on_hand - batch.quantity_reserved)
            for batch in batches_by_medicine[medicine.id]
            if batch.expires_on >= metadata.as_of_date
        )
        usable_by_supplier_links = [
            link
            for (supplier_id, medicine_id), link in supplier_links.items()
            if medicine_id == medicine.id
        ]
        if not usable_by_supplier_links:
            planning_lead_time = 0
        else:
            planning_lead_time = min(
                link.lead_time_days for link in usable_by_supplier_links
            )

        confirmed_inbound = 0
        overdue = 0
        received_by_order: dict[str, int] = defaultdict(int)
        for batch in batches_by_medicine[medicine.id]:
            if batch.purchase_order_id is not None:
                received_by_order[batch.purchase_order_id] += batch.quantity_received
        for order in orders_by_medicine[medicine.id]:
            if order.status != "open":
                continue
            outstanding = max(
                0, order.quantity_ordered - received_by_order[order.id]
            )
            if outstanding <= 0:
                continue
            if order.expected_on < metadata.as_of_date:
                overdue += outstanding
            elif order.expected_on <= metadata.as_of_date + timedelta(
                days=planning_lead_time
            ):
                confirmed_inbound += outstanding

        supplier_options: list[SupplierOptionRecord] = []
        for (supplier_id, medicine_id), link in supplier_links.items():
            if medicine_id != medicine.id:
                continue
            supplier = suppliers.get(supplier_id)
            if supplier is None:
                continue
            expected_delivery = metadata.as_of_date + timedelta(
                days=link.lead_time_days
            )
            supplier_options.append(
                SupplierOptionRecord(
                    supplier_id=supplier_id,
                    supplier_name=supplier.name,
                    lead_time_days=link.lead_time_days,
                    minimum_order_quantity=link.minimum_order_quantity,
                    expected_delivery_date=expected_delivery,
                    recommended=False,
                )
            )
        relevant_positions = [
            position
            for position in positions
            if position.medicine_id == medicine.id
        ]
        lead_demand = sum(
            (
                (position.safeguarded_demand_next_7_days or 0.0)
                * planning_lead_time
                / 7
            )
            for position in relevant_positions
        )
        network_safety_stock = sum(
            position.safety_stock for position in relevant_positions
        )
        gap = max(
            0.0,
            lead_demand
            + network_safety_stock
            - network_usable
            - confirmed_inbound,
        )
        suitable = sorted(supplier_options, key=lambda item: (
            item.lead_time_days,
            item.minimum_order_quantity,
            item.supplier_name,
        ))
        chosen = suitable[0] if suitable else None
        if chosen is not None:
            suggested = _ceil_to_multiple(gap, chosen.minimum_order_quantity)
        else:
            suggested = int(math.ceil(gap))

        if chosen is not None:
            chosen = chosen.model_copy(update={"recommended": True})
            suitable = [
                chosen if item.supplier_id == chosen.supplier_id else item
                for item in suitable
            ]

        if gap <= 0:
            explanation = (
                f"Network usable stock of {network_usable} {medicine.quantity_unit} "
                f"and confirmed inbound of {confirmed_inbound} {medicine.quantity_unit} "
                "cover the available planning demand estimate; no procurement gap is detected."
            )
        else:
            explanation = (
                f"Estimated procurement gap is {gap:.2f} {medicine.quantity_unit} after "
                f"{network_usable} network usable units and {confirmed_inbound} confirmed "
                f"inbound units; {overdue} open overdue units are excluded. "
                + (
                    f"Suggested quantity is {suggested} units using "
                    f"{chosen.supplier_name} with a {chosen.lead_time_days}-day lead time "
                    f"and minimum order quantity {chosen.minimum_order_quantity}."
                    if chosen is not None
                    else "No suitable supplier is configured."
                )
            )
        recommendations.append(
            ProcurementRecommendationRecord(
                medicine_id=medicine.id,
                medicine_name=medicine.name,
                quantity_unit=medicine.quantity_unit,
                current_usable_network_stock=network_usable,
                safety_stock=network_safety_stock,
                forecast_network_demand_during_lead_time=round(lead_demand, 4),
                planning_lead_time_days=planning_lead_time,
                confirmed_inbound_within_lead_time=confirmed_inbound,
                overdue_open_order_quantity=overdue,
                estimated_procurement_gap=round(gap, 4),
                suggested_order_quantity=suggested,
                recommended_supplier_id=chosen.supplier_id if chosen else None,
                recommended_supplier_name=chosen.supplier_name if chosen else None,
                expected_delivery_date=chosen.expected_delivery_date if chosen else None,
                suitable_suppliers=suitable,
                explanation=explanation,
            )
        )

    return ProcurementRecommendationsResponse(
        dataset_id=dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=metadata.as_of_date,
        recommendations=recommendations,
    )

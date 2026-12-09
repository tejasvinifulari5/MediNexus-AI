from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DailyConsumption, DatasetMetadata, Facility, InventoryBatch, Medicine
from app.schemas.forecasting import ForecastRecord
from app.schemas.supply_intelligence import (
    ExpiryBatchRecord,
    ExpiryFacilitySummary,
    ExpiryIntelligenceResponse,
    ExpiryMedicineSummary,
    ExpiryStatus,
)


def get_expiry_intelligence(
    session: Session,
    dataset_id: str,
    forecasts: list[ForecastRecord],
    *,
    facility_id: str | None = None,
    medicine_id: str | None = None,
) -> ExpiryIntelligenceResponse:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    if facility_id is not None:
        facility = session.get(Facility, facility_id)
        if facility is None or facility.dataset_id != dataset_id:
            raise LookupError(f"Unknown facility ID: {facility_id}")
    if medicine_id is not None:
        medicine = session.get(Medicine, medicine_id)
        if medicine is None or medicine.dataset_id != dataset_id:
            raise LookupError(f"Unknown medicine ID: {medicine_id}")

    facility_query = select(Facility).where(Facility.dataset_id == dataset_id)
    medicine_query = select(Medicine).where(Medicine.dataset_id == dataset_id)
    if facility_id is not None:
        facility_query = facility_query.where(Facility.id == facility_id)
    if medicine_id is not None:
        medicine_query = medicine_query.where(Medicine.id == medicine_id)
    facilities = {
        item.id: item
        for item in session.scalars(facility_query.order_by(Facility.id)).all()
    }
    medicines = {
        item.id: item
        for item in session.scalars(medicine_query.order_by(Medicine.id)).all()
    }

    batch_query = select(InventoryBatch).where(
        InventoryBatch.dataset_id == dataset_id,
        InventoryBatch.facility_id.in_(facilities),
        InventoryBatch.medicine_id.in_(medicines),
    )
    forecasts_by_pair = {
        (item.facility_id, item.medicine_id): item for item in forecasts
    }
    batch_records: list[ExpiryBatchRecord] = []
    facility_totals: dict[str, dict[str, float | int]] = {
        key: defaultdict(float) for key in facilities
    }
    medicine_totals: dict[str, dict[str, float | int]] = {
        key: defaultdict(float) for key in medicines
    }

    for batch in session.scalars(batch_query.order_by(
        InventoryBatch.facility_id,
        InventoryBatch.medicine_id,
        InventoryBatch.expires_on,
        InventoryBatch.id,
    )).all():
        days = (batch.expires_on - metadata.as_of_date).days
        unreserved = max(0, batch.quantity_on_hand - batch.quantity_reserved)
        if days < 0:
            status = ExpiryStatus.EXPIRED
        elif days <= 7:
            status = ExpiryStatus.WITHIN_7_DAYS
        elif days <= 30:
            status = ExpiryStatus.WITHIN_30_DAYS
        elif days <= 60:
            status = ExpiryStatus.WITHIN_60_DAYS
        else:
            status = ExpiryStatus.HEALTHY

        forecast = forecasts_by_pair.get((batch.facility_id, batch.medicine_id))
        average_demand = (
            forecast.historical_average_daily_demand
            if forecast is not None
            else 0.0
        )
        if status == ExpiryStatus.EXPIRED:
            estimated_wastage = float(unreserved)
        elif status == ExpiryStatus.HEALTHY:
            estimated_wastage = 0.0
        else:
            usable_days = max(0, days)
            expected_consumption = average_demand * usable_days
            estimated_wastage = max(0.0, unreserved - expected_consumption)

        record = ExpiryBatchRecord(
            batch_id=batch.id,
            batch_code=batch.batch_code,
            facility_id=batch.facility_id,
            facility_name=facilities[batch.facility_id].name,
            medicine_id=batch.medicine_id,
            medicine_name=medicines[batch.medicine_id].name,
            quantity_unit=batch.quantity_unit,
            expires_on=batch.expires_on,
            days_until_expiry=days,
            status=status,
            quantity_on_hand=batch.quantity_on_hand,
            quantity_reserved=batch.quantity_reserved,
            unreserved_quantity=unreserved,
            quantity_at_risk=unreserved if status != ExpiryStatus.HEALTHY else 0,
            estimated_wastage_quantity=round(estimated_wastage, 4),
            is_synthetic=batch.is_synthetic,
        )
        batch_records.append(record)

        ft = facility_totals[batch.facility_id]
        mt = medicine_totals[batch.medicine_id]
        for totals in (ft, mt):
            totals["batch_count"] = int(totals["batch_count"]) + 1
            if status == ExpiryStatus.EXPIRED:
                totals["expired_batch_count"] = int(totals["expired_batch_count"]) + 1
                totals["expired_quantity"] = int(totals["expired_quantity"]) + unreserved
            elif status in (
                ExpiryStatus.WITHIN_7_DAYS,
                ExpiryStatus.WITHIN_30_DAYS,
                ExpiryStatus.WITHIN_60_DAYS,
            ):
                if status == ExpiryStatus.WITHIN_7_DAYS:
                    totals["at_risk_quantity_within_7_days"] = int(totals["at_risk_quantity_within_7_days"]) + unreserved
                    totals["estimated_wastage_within_7_days"] = float(totals["estimated_wastage_within_7_days"]) + estimated_wastage
                if days <= 30:
                    totals["at_risk_quantity_within_30_days"] = int(totals["at_risk_quantity_within_30_days"]) + unreserved
                    totals["estimated_wastage_within_30_days"] = float(totals["estimated_wastage_within_30_days"]) + estimated_wastage
                if days <= 60:
                    totals["at_risk_quantity_within_60_days"] = int(totals["at_risk_quantity_within_60_days"]) + unreserved
                    totals["estimated_wastage_within_60_days"] = float(totals["estimated_wastage_within_60_days"]) + estimated_wastage
            else:
                totals["healthy_batch_count"] = int(totals["healthy_batch_count"]) + 1

    facility_summaries = [
        ExpiryFacilitySummary(
            facility_id=facility_id,
            facility_name=facility.name,
            batch_count=int(facility_totals[facility_id]["batch_count"]),
            expired_batch_count=int(facility_totals[facility_id]["expired_batch_count"]),
            expired_quantity=int(facility_totals[facility_id]["expired_quantity"]),
            at_risk_quantity_within_7_days=int(facility_totals[facility_id]["at_risk_quantity_within_7_days"]),
            at_risk_quantity_within_30_days=int(facility_totals[facility_id]["at_risk_quantity_within_30_days"]),
            at_risk_quantity_within_60_days=int(facility_totals[facility_id]["at_risk_quantity_within_60_days"]),
            estimated_wastage_within_7_days=round(float(facility_totals[facility_id]["estimated_wastage_within_7_days"]), 4),
            estimated_wastage_within_30_days=round(float(facility_totals[facility_id]["estimated_wastage_within_30_days"]), 4),
            estimated_wastage_within_60_days=round(float(facility_totals[facility_id]["estimated_wastage_within_60_days"]), 4),
            healthy_batch_count=int(facility_totals[facility_id]["healthy_batch_count"]),
        )
        for facility_id, facility in facilities.items()
    ]
    medicine_summaries = [
        ExpiryMedicineSummary(
            medicine_id=medicine_id,
            medicine_name=medicine.name,
            quantity_unit=medicine.quantity_unit,
            batch_count=int(medicine_totals[medicine_id]["batch_count"]),
            expired_batch_count=int(medicine_totals[medicine_id]["expired_batch_count"]),
            expired_quantity=int(medicine_totals[medicine_id]["expired_quantity"]),
            at_risk_quantity_within_7_days=int(medicine_totals[medicine_id]["at_risk_quantity_within_7_days"]),
            at_risk_quantity_within_30_days=int(medicine_totals[medicine_id]["at_risk_quantity_within_30_days"]),
            at_risk_quantity_within_60_days=int(medicine_totals[medicine_id]["at_risk_quantity_within_60_days"]),
            estimated_wastage_within_7_days=round(float(medicine_totals[medicine_id]["estimated_wastage_within_7_days"]), 4),
            estimated_wastage_within_30_days=round(float(medicine_totals[medicine_id]["estimated_wastage_within_30_days"]), 4),
            estimated_wastage_within_60_days=round(float(medicine_totals[medicine_id]["estimated_wastage_within_60_days"]), 4),
            healthy_batch_count=int(medicine_totals[medicine_id]["healthy_batch_count"]),
        )
        for medicine_id, medicine in medicines.items()
    ]

    return ExpiryIntelligenceResponse(
        dataset_id=dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=metadata.as_of_date,
        batches=batch_records,
        facility_summaries=facility_summaries,
        medicine_summaries=medicine_summaries,
    )

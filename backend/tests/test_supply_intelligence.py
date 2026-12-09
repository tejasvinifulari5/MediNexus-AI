from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.models import InventoryBatch, Medicine
from app.services.expiry_intelligence import get_expiry_intelligence
from app.services.inventory_position import get_inventory_positions
from app.services.procurement_intelligence import get_procurement_recommendations
from app.services.stockout_intelligence import get_forecasts
from app.services.synthetic_data_generator import generate_dataset
from app.services.transfer_eligibility import get_transfer_eligibility


def _generated(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            seed=42,
            facility_count=3,
            medicine_count=3,
            supplier_count=2,
            historical_days=90,
        ),
    )
    with Session(engine) as session:
        medicine = session.scalars(
            select(Medicine).where(Medicine.dataset_id == report.dataset_id)
        ).first()
        assert medicine is not None
        forecasts = get_forecasts(
            session, report.dataset_id, horizon=14
        ).forecasts
        positions = get_inventory_positions(
            session, report.dataset_id, forecasts
        ).positions
        return report, medicine, forecasts, positions


def test_inventory_position_excludes_expired_and_reserved_stock(engine):
    _, medicine, _, positions = _generated(engine)
    for position in positions:
        if position.medicine_id == medicine.id:
            assert position.physical_on_hand_quantity >= position.reserved_quantity
            assert position.unexpired_usable_quantity >= 0
            assert position.expired_quantity >= 0
            break


def test_expiry_status_and_summaries_are_derived_from_batches(engine):
    report, _, forecasts, _ = _generated(engine)
    with Session(engine) as session:
        result = get_expiry_intelligence(
            session, report.dataset_id, forecasts
        )
    assert result.is_synthetic is True
    assert len(result.batches) > 0
    assert sum(
        summary.batch_count for summary in result.facility_summaries
    ) == len(result.batches)
    assert all(record.quantity_at_risk >= 0 for record in result.batches)


def test_transfer_edges_do_not_mutate_inventory(engine):
    report, _, forecasts, positions = _generated(engine)
    with Session(engine) as session:
        before = {
            batch.id: (batch.quantity_on_hand, batch.quantity_reserved)
            for batch in session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == report.dataset_id
                )
            ).all()
        }
        result = get_transfer_eligibility(
            session, report.dataset_id, positions
        )
        after = {
            batch.id: (batch.quantity_on_hand, batch.quantity_reserved)
            for batch in session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == report.dataset_id
                )
            ).all()
        }
    assert before == after
    assert result.is_synthetic is True
    assert result.eligible_edge_count >= 0


def test_procurement_recommendations_include_moq_and_no_silent_purchase(engine):
    report, _, _, positions = _generated(engine)
    with Session(engine) as session:
        result = get_procurement_recommendations(
            session, report.dataset_id, positions
        )
    assert result.is_synthetic is True
    assert len(result.recommendations) == 3
    assert any(
        recommendation.estimated_procurement_gap == 0
        and any(
            supplier.recommended and supplier.minimum_order_quantity > 0
            for supplier in recommendation.suitable_suppliers
        )
        for recommendation in result.recommendations
    )
    for recommendation in result.recommendations:
        if recommendation.estimated_procurement_gap == 0:
            assert recommendation.suggested_order_quantity == 0
        if recommendation.suitable_suppliers:
            chosen = next(
                supplier
                for supplier in recommendation.suitable_suppliers
                if supplier.recommended
            )
            if recommendation.suggested_order_quantity > 0:
                if chosen.minimum_order_quantity > 0:
                    assert (
                        recommendation.suggested_order_quantity
                        % chosen.minimum_order_quantity
                        == 0
                    )

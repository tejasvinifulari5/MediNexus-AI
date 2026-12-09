from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.models import InventoryBatch, PurchaseOrder
from app.services.global_resource_optimizer import (
    _calculate_metrics,
    _run_greedy,
    TransferCandidate,
    get_transfer_optimization,
)
from app.schemas.supply_intelligence import InboundOrderRecord, InventoryPositionRecord
from app.services.synthetic_data_generator import generate_dataset


def _generate(engine):
    return generate_dataset(
        engine,
        GeneratorConfig(
            seed=42,
            facility_count=3,
            medicine_count=3,
            supplier_count=2,
            historical_days=90,
        ),
    )


def test_optimizer_is_deterministic_and_does_not_mutate_batches(engine):
    report = _generate(engine)
    with Session(engine) as session:
        before = {
            batch.id: (batch.quantity_on_hand, batch.quantity_reserved)
            for batch in session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == report.dataset_id
                )
            ).all()
        }
        before_orders = {
            order.id: (
                order.quantity_ordered,
                order.status,
                order.received_on,
            )
            for order in session.scalars(
                select(PurchaseOrder).where(
                    PurchaseOrder.dataset_id == report.dataset_id
                )
            ).all()
        }
        first = get_transfer_optimization(session, report.dataset_id)
        second = get_transfer_optimization(session, report.dataset_id)
        after = {
            batch.id: (batch.quantity_on_hand, batch.quantity_reserved)
            for batch in session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == report.dataset_id
                )
            ).all()
        }
        after_orders = {
            order.id: (
                order.quantity_ordered,
                order.status,
                order.received_on,
            )
            for order in session.scalars(
                select(PurchaseOrder).where(
                    PurchaseOrder.dataset_id == report.dataset_id
                )
            ).all()
        }
    assert before == after
    assert before_orders == after_orders
    assert first.solver_status == second.solver_status
    assert [
        (
            item.donor_facility_id,
            item.receiver_facility_id,
            item.medicine_id,
            item.source_batch_id,
            item.allocated_quantity,
        )
        for item in first.selected_transfers
    ] == [
        (
            item.donor_facility_id,
            item.receiver_facility_id,
            item.medicine_id,
            item.source_batch_id,
            item.allocated_quantity,
        )
        for item in second.selected_transfers
    ]


def test_optimizer_returns_global_and_greedy_comparisons(engine):
    report = _generate(engine)
    with Session(engine) as session:
        response = get_transfer_optimization(session, report.dataset_id)
    strategies = {
        item.strategy: item
        for item in response.baseline_comparison
    }
    assert set(strategies) == {"do_nothing", "greedy", "global_milp"}
    assert strategies["do_nothing"].quantity_transferred == 0
    assert strategies["do_nothing"].transportation_cost == 0
    assert response.network_metrics.quantity_transferred_by_medicine.keys()


def test_optimizer_solver_failure_is_explicit(engine, monkeypatch):
    report = _generate(engine)
    import scipy.optimize

    def fail_solver(**_: object):
        raise RuntimeError("forced solver failure")

    monkeypatch.setattr(scipy.optimize, "milp", fail_solver)
    with Session(engine) as session:
        response = get_transfer_optimization(session, report.dataset_id)
    assert response.solver_status == "solver_failure"
    assert "could not run safely" in response.solver_message
    assert response.selected_transfers == []


def test_optimizer_infeasible_status_is_preserved(engine, monkeypatch):
    report = _generate(engine)
    import scipy.optimize

    monkeypatch.setattr(
        scipy.optimize,
        "milp",
        lambda **_: SimpleNamespace(
            success=False,
            status=2,
            fun=None,
            x=None,
        ),
    )
    with Session(engine) as session:
        response = get_transfer_optimization(session, report.dataset_id)
    assert response.solver_status == "infeasible"
    assert "no feasible allocation" in response.solver_message
    assert response.selected_transfers == []


def test_hand_calculated_network_unmet_reduction():
    position = InventoryPositionRecord(
        facility_id="F1",
        facility_name="Facility 1",
        medicine_id="M1",
        medicine_name="Medicine 1",
        quantity_unit="tablets",
        physical_on_hand_quantity=20,
        reserved_quantity=0,
        expired_quantity=0,
        unexpired_usable_quantity=20,
        confirmed_incoming_quantity=0,
        incoming_quantity_within_7_days=0,
        incoming_quantity_within_14_days=0,
        overdue_open_order_quantity=0,
        confirmed_inbound_orders=[],
        overdue_open_orders=[],
        average_recent_daily_demand=2,
        forecast_demand_next_7_days=14,
        forecast_demand_next_14_days=28,
        safeguarded_demand_next_7_days=14,
        safeguarded_demand_next_14_days=28,
        recent_demand_safeguard_applied=False,
        safety_stock=5,
        projected_available_inventory_14_days=20,
        is_synthetic=True,
    )
    no_transfer = _calculate_metrics([position], {})
    assert no_transfer[0]["M1"] == 8
    assert abs(no_transfer[1] - (20 / 28)) < 1e-6

    transfer = _calculate_metrics(
        [position],
        {("F0", "F1", "M1", "B1"): 5},
    )
    assert transfer[0]["M1"] == 3


def _position(
    facility_id: str,
    medicine_id: str,
    usable: int,
    demand_14: float,
    safety_stock: int,
) -> InventoryPositionRecord:
    return InventoryPositionRecord(
        facility_id=facility_id,
        facility_name=f"Facility {facility_id}",
        medicine_id=medicine_id,
        medicine_name=f"Medicine {medicine_id}",
        quantity_unit="tablets",
        physical_on_hand_quantity=usable,
        reserved_quantity=0,
        expired_quantity=0,
        unexpired_usable_quantity=usable,
        confirmed_incoming_quantity=0,
        incoming_quantity_within_7_days=0,
        incoming_quantity_within_14_days=0,
        overdue_open_order_quantity=0,
        confirmed_inbound_orders=[],
        overdue_open_orders=[],
        average_recent_daily_demand=demand_14 / 14,
        forecast_demand_next_7_days=demand_14 / 2,
        forecast_demand_next_14_days=demand_14,
        safeguarded_demand_next_7_days=demand_14 / 2,
        safeguarded_demand_next_14_days=demand_14,
        recent_demand_safeguard_applied=False,
        safety_stock=safety_stock,
        projected_available_inventory_14_days=usable,
        is_synthetic=True,
    )


def test_greedy_shares_one_batch_across_multiple_receivers():
    as_of = date(2026, 12, 1)
    positions = [
        _position("D1", "M1", 12, 14, 5),
        _position("R1", "M1", 2, 14, 2),
        _position("R2", "M1", 1, 14, 2),
    ]
    candidates = [
        TransferCandidate(
            variable_id="D1|R1|M1|B1",
            donor_facility_id="D1",
            donor_facility_name="Facility D1",
            receiver_facility_id="R1",
            receiver_facility_name="Facility R1",
            medicine_id="M1",
            medicine_name="Medicine M1",
            quantity_unit="tablets",
            batch_id="B1",
            batch_code="B1",
            expires_on=as_of + timedelta(days=20),
            quantity_available=5,
            allocated_upper_bound=5,
            receiver_shortage=12,
            donor_safety_stock=5,
            donor_projected_remaining=7,
            route_id="ROUTE1",
            travel_time_hours=24,
            expected_arrival_date=as_of + timedelta(days=1),
            cost_per_unit=1,
            transportation_capacity=10,
            urgency_level="high",
            expiry_risk_rescue=True,
        ),
        TransferCandidate(
            variable_id="D1|R2|M1|B1",
            donor_facility_id="D1",
            donor_facility_name="Facility D1",
            receiver_facility_id="R2",
            receiver_facility_name="Facility R2",
            medicine_id="M1",
            medicine_name="Medicine M1",
            quantity_unit="tablets",
            batch_id="B1",
            batch_code="B1",
            expires_on=as_of + timedelta(days=20),
            quantity_available=5,
            allocated_upper_bound=5,
            receiver_shortage=13,
            donor_safety_stock=5,
            donor_projected_remaining=7,
            route_id="ROUTE1",
            travel_time_hours=24,
            expected_arrival_date=as_of + timedelta(days=1),
            cost_per_unit=1,
            transportation_capacity=10,
            urgency_level="high",
            expiry_risk_rescue=True,
        ),
    ]
    allocations = _run_greedy(candidates, positions, as_of)
    assert sum(allocations.values()) == 5
    assert sum(allocations.values()) <= 5
    assert sum(quantity for key, quantity in allocations.items() if key[0] == "D1") <= 7


def test_expiry_rescue_counts_allocated_near_expiry_quantity_once():
    as_of = date(2026, 12, 1)
    positions = [_position("D1", "M1", 12, 14, 5)]
    candidate = TransferCandidate(
        variable_id="D1|R1|M1|B1",
        donor_facility_id="D1",
        donor_facility_name="Facility D1",
        receiver_facility_id="R1",
        receiver_facility_name="Facility R1",
        medicine_id="M1",
        medicine_name="Medicine M1",
        quantity_unit="tablets",
        batch_id="B1",
        batch_code="B1",
        expires_on=as_of + timedelta(days=20),
        quantity_available=8,
        allocated_upper_bound=8,
        receiver_shortage=10,
        donor_safety_stock=5,
        donor_projected_remaining=7,
        route_id="ROUTE1",
        travel_time_hours=24,
        expected_arrival_date=as_of + timedelta(days=1),
        cost_per_unit=2,
        transportation_capacity=20,
        urgency_level="medium",
        expiry_risk_rescue=True,
    )
    allocations = {("D1", "R1", "M1", "B1"): 4}
    metrics = _calculate_metrics(
        positions,
        allocations,
        {("D1", "R1", "M1", "B1"): candidate},
    )
    assert metrics[3] == 8
    assert metrics[5] == 4

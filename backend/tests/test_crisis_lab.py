from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.models import (
    CrisisLabRun,
    DatasetMetadata,
    Facility,
    DailyConsumption,
    InventoryBatch,
    PurchaseOrder,
    TransportRoute,
)
from app.schemas.crisis_lab import (
    BatchExpiry,
    CrisisLabRunRequest,
    DemandSurge,
    FacilityOutage,
    RouteOutage,
    SupplierDelay,
)
from app.services.crisis_lab import (
    SnapshotBatch,
    SnapshotRoute,
    _run_id,
    _apply_disruptions,
    _calculate_scenario_metrics,
    _greedy_allocations,
    _build_candidates,
    get_crisis_lab_run,
    run_crisis_lab,
)
from app.services.synthetic_data_generator import generate_dataset
from app.services.stockout_intelligence import get_forecasts
from app.services.inventory_position import get_inventory_positions
from app.schemas.supply_intelligence import InventoryPositionRecord


def _report(engine):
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


def test_demand_surge_changes_snapshot_demand_not_database(engine):
    report = _report(engine)
    with Session(engine) as session:
        _, positions, batches, routes, orders, _, _ = __import__(
            "app.services.crisis_lab",
            fromlist=["_load_snapshot"],
        )._load_snapshot(session, report.dataset_id)
        before = {
            batch.id: (batch.quantity_on_hand, batch.quantity_reserved)
            for batch in session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == report.dataset_id
                )
            ).all()
        }
        first = _apply_disruptions(
            CrisisLabRunRequest(
                dataset_id=report.dataset_id,
                demand_surges=[
                    DemandSurge(
                        medicine_id=positions[0].medicine_id,
                        percentage=25,
                    )
                ],
            ),
            next(iter(positions)).projected_available_inventory_14_days
            and date(2026, 12, 1),
            positions,
            batches,
            routes,
            orders,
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
    original = next(
        position
        for position in positions
        if position.medicine_id == positions[0].medicine_id
    )
    changed = next(
        position
        for position in first[0]
        if position.medicine_id == positions[0].medicine_id
    )
    assert changed.safeguarded_demand_next_14_days is not None
    assert changed.safeguarded_demand_next_14_days >= (
        original.safeguarded_demand_next_14_days or 0
    )


def test_route_outage_and_facility_outage_remove_candidates(engine):
    report = _report(engine)
    from app.services.crisis_lab import _load_snapshot
    with Session(engine) as session:
        metadata, positions, batches, routes, orders, _, _ = _load_snapshot(
            session,
            report.dataset_id,
        )
        facility = next(iter({position.facility_id for position in positions}))
        route = next(iter(routes.values()))
        scenario_positions, scenario_batches, scenario_routes, outages = (
            _apply_disruptions(
                CrisisLabRunRequest(
                    facility_outages=[FacilityOutage(facility_id=facility)],
                    route_outages=[RouteOutage(route_id=route.id)],
                ),
                metadata.as_of_date,
                positions,
                batches,
                routes,
                orders,
            )
        )
        candidates = _build_candidates(
            scenario_positions,
            scenario_batches,
            scenario_routes,
            outages,
            metadata.as_of_date,
        )
    assert facility in outages
    assert not any(
        candidate.donor_facility_id == facility
        or candidate.receiver_facility_id == facility
        for candidate in candidates
    )
    assert not any(
        candidate.route_id == route.id
        for candidate in candidates
    )


def test_batch_expiry_excludes_expired_batch(engine):
    report = _report(engine)
    from app.services.crisis_lab import _load_snapshot
    with Session(engine) as session:
        metadata, positions, batches, routes, orders, _, _ = _load_snapshot(
            session,
            report.dataset_id,
        )
        batch = next(iter(batches.values()))
        scenario_positions, scenario_batches, _, outages = _apply_disruptions(
            CrisisLabRunRequest(
                batch_expiries=[BatchExpiry(batch_id=batch.id)],
            ),
            metadata.as_of_date,
            positions,
            batches,
            routes,
            orders,
        )
        candidates = _build_candidates(
            scenario_positions,
            scenario_batches,
            routes,
            outages,
            metadata.as_of_date,
        )
    assert not any(candidate.batch_id == batch.id for candidate in candidates)


def test_supplier_delay_moves_open_order_in_memory_only(engine):
    report = _report(engine)
    from app.services.crisis_lab import _load_snapshot
    with Session(engine) as session:
        metadata, positions, batches, routes, orders, _, _ = _load_snapshot(
            session,
            report.dataset_id,
        )
        open_order = next(
            (
                order
                for order in orders.values()
                if order.status == "open"
                and order.expected_on >= metadata.as_of_date
            ),
            None,
        )
        if open_order is None:
            assert True
            return
        before = (
            open_order.status,
            open_order.expected_on,
            open_order.quantity_ordered,
        )
        scenario_positions, _, _, _ = _apply_disruptions(
            CrisisLabRunRequest(
                supplier_delays=[
                    SupplierDelay(
                        purchase_order_id=open_order.id,
                        delay_days=30,
                    )
                ],
            ),
            metadata.as_of_date,
            positions,
            batches,
            routes,
            orders,
        )
        after = (
            open_order.status,
            open_order.expected_on,
            open_order.quantity_ordered,
        )
        matching = [
            position
            for position in scenario_positions
            if any(
                inbound.order_id == open_order.id
                for inbound in position.confirmed_inbound_orders
            )
        ]
    assert before == after
    assert matching


def test_identical_request_returns_identical_run(engine):
    report = _report(engine)
    with Session(engine) as session:
        medicine_id = session.scalars(
            select(InventoryBatch.medicine_id)
            .where(InventoryBatch.dataset_id == report.dataset_id)
            .distinct()
            .limit(1)
        ).first()
        request = CrisisLabRunRequest(
            dataset_id=report.dataset_id,
            demand_surges=[
                DemandSurge(
                    medicine_id=medicine_id,
                    percentage=20,
                )
            ],
        )
        first = run_crisis_lab(session, report.dataset_id, request)
        second = run_crisis_lab(session, report.dataset_id, request)
    assert first.run_id == second.run_id
    assert first.strategy_results == second.strategy_results


def test_crisis_lab_service_rejects_non_synthetic_dataset_and_run(engine):
    report = _report(engine)
    run_id = "crisis-non-synthetic-service-test"
    with Session(engine) as session:
        session.add(
            CrisisLabRun(
                id=run_id,
                dataset_id=report.dataset_id,
                request_json="{}",
                response_json="{}",
                created_at="2026-12-08T00:00:00+00:00",
            )
        )
        session.commit()

    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
        connection.exec_driver_sql(
            "UPDATE dataset_metadata SET is_synthetic = 0 WHERE dataset_id = ?",
            (report.dataset_id,),
        )

    with Session(engine) as session:
        with pytest.raises(LookupError, match="Unknown dataset ID"):
            run_crisis_lab(
                session,
                report.dataset_id,
                CrisisLabRunRequest(dataset_id=report.dataset_id),
            )
        with pytest.raises(LookupError, match="Unknown CrisisLab run ID"):
            get_crisis_lab_run(session, run_id)


def test_crisis_run_identity_includes_source_snapshot(engine):
    report = _report(engine)
    from app.services.crisis_lab import _load_snapshot
    with Session(engine) as session:
        metadata, positions, *_ = _load_snapshot(session, report.dataset_id)
        request = CrisisLabRunRequest(
            dataset_id=report.dataset_id,
            demand_surges=[
                DemandSurge(medicine_id=positions[0].medicine_id, percentage=20)
            ],
        )
        from app.services.transfer_approval import compute_optimizer_source_hash

        before = compute_optimizer_source_hash(session, report.dataset_id)
        batch = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id
            )
        ).first()
        assert batch is not None
        batch.quantity_on_hand += 1
        session.flush()
        after = compute_optimizer_source_hash(session, report.dataset_id)
        assert before is not None and after is not None and before != after
    assert _run_id(metadata, request, before) != _run_id(metadata, request, after)


def test_crisislab_strategy_metrics_and_no_mutation(engine):
    report = _report(engine)
    with Session(engine) as session:
        medicine_id = session.scalars(
            select(InventoryBatch.medicine_id)
            .where(InventoryBatch.dataset_id == report.dataset_id)
            .distinct()
            .limit(1)
        ).first()
        before_batches = {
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
        before_routes = {
            route.id: (
                route.is_available,
                route.capacity_units,
                route.travel_time_hours,
            )
            for route in session.scalars(
                select(TransportRoute).where(
                    TransportRoute.dataset_id == report.dataset_id
                )
            ).all()
        }
        before_consumption = {
            (
                row.facility_id,
                row.medicine_id,
                row.consumption_date,
            ): (
                row.quantity_requested,
                row.quantity_fulfilled,
            )
            for row in session.scalars(
                select(DailyConsumption).where(
                    DailyConsumption.dataset_id == report.dataset_id
                )
            ).all()
        }
        response = run_crisis_lab(
            session,
            report.dataset_id,
            CrisisLabRunRequest(
                dataset_id=report.dataset_id,
                demand_surges=[
                    DemandSurge(
                        medicine_id=medicine_id,
                        percentage=20,
                    )
                ],
            ),
        )
        after_batches = {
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
        after_routes = {
            route.id: (
                route.is_available,
                route.capacity_units,
                route.travel_time_hours,
            )
            for route in session.scalars(
                select(TransportRoute).where(
                    TransportRoute.dataset_id == report.dataset_id
                )
            ).all()
        }
        after_consumption = {
            (
                row.facility_id,
                row.medicine_id,
                row.consumption_date,
            ): (
                row.quantity_requested,
                row.quantity_fulfilled,
            )
            for row in session.scalars(
                select(DailyConsumption).where(
                    DailyConsumption.dataset_id == report.dataset_id
                )
            ).all()
        }
    assert before_batches == after_batches
    assert before_orders == after_orders
    assert before_routes == after_routes
    assert before_consumption == after_consumption
    assert {item.strategy for item in response.strategy_results} == {
        "do_nothing",
        "greedy",
        "global_milp",
    }


def test_hand_calculated_scenario_unmet_and_service_level():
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
        confirmed_incoming_quantity=5,
        incoming_quantity_within_7_days=5,
        incoming_quantity_within_14_days=5,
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
        projected_available_inventory_14_days=25,
        is_synthetic=True,
    )
    metrics = _calculate_scenario_metrics(
        [position],
        [],
        {},
        set(),
        date(2026, 12, 1),
    )
    assert metrics[0]["M1"] == 3
    assert abs(metrics[1] - (25 / 28)) < 1e-6


def test_run_fingerprint_includes_dataset_version_and_all_disruptions(engine):
    report = _report(engine)
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        medicine_id = session.scalars(
            select(InventoryBatch.medicine_id)
            .where(InventoryBatch.dataset_id == report.dataset_id)
            .distinct()
            .limit(1)
        ).first()
        route = session.scalars(
            select(TransportRoute).where(
                TransportRoute.dataset_id == report.dataset_id
            )
        ).first()
        batch = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id
            )
        ).first()
        order = session.scalars(
            select(PurchaseOrder).where(
                PurchaseOrder.dataset_id == report.dataset_id,
                PurchaseOrder.status == "open",
            )
        ).first()
        facility = session.scalars(
            select(Facility).where(
                Facility.dataset_id == report.dataset_id
            )
        ).first()

    assert metadata is not None
    base = CrisisLabRunRequest(
        dataset_id=report.dataset_id,
        demand_surges=[
            DemandSurge(medicine_id=medicine_id, percentage=25)
        ],
    )
    base_id = _run_id(metadata, base)

    surge_changed = CrisisLabRunRequest(
        dataset_id=report.dataset_id,
        demand_surges=[
            DemandSurge(medicine_id=medicine_id, percentage=26)
        ],
    )
    assert _run_id(metadata, surge_changed) != base_id

    route_request = CrisisLabRunRequest(
        dataset_id=report.dataset_id,
        route_outages=[RouteOutage(route_id=route.id)],
    )
    assert _run_id(metadata, route_request) != base_id

    supplier_request = CrisisLabRunRequest(
        dataset_id=report.dataset_id,
        supplier_delays=[
            SupplierDelay(
                purchase_order_id=order.id,
                delay_days=8,
            )
        ],
    )
    assert _run_id(metadata, supplier_request) != base_id

    facility_request = CrisisLabRunRequest(
        dataset_id=report.dataset_id,
        facility_outages=[FacilityOutage(facility_id=facility.id)],
    )
    assert _run_id(metadata, facility_request) != base_id

    expiry_request = CrisisLabRunRequest(
        dataset_id=report.dataset_id,
        batch_expiries=[BatchExpiry(batch_id=batch.id)],
    )
    assert _run_id(metadata, expiry_request) != base_id


def test_facility_outage_blocks_donation_and_receipt(engine):
    report = _report(engine)
    from app.services.crisis_lab import _load_snapshot
    with Session(engine) as session:
        metadata, positions, batches, routes, orders, _, _ = _load_snapshot(
            session,
            report.dataset_id,
        )
        facility_id = next(iter({position.facility_id for position in positions}))
        scenario_positions, scenario_batches, scenario_routes, outages = (
            _apply_disruptions(
                CrisisLabRunRequest(
                    facility_outages=[
                        FacilityOutage(facility_id=facility_id)
                    ]
                ),
                metadata.as_of_date,
                positions,
                batches,
                routes,
                orders,
            )
        )
        candidates = _build_candidates(
            scenario_positions,
            scenario_batches,
            scenario_routes,
            outages,
            metadata.as_of_date,
        )
    assert all(
        candidate.donor_facility_id != facility_id
        and candidate.receiver_facility_id != facility_id
        for candidate in candidates
    )


def test_failed_milp_is_not_reported_as_successful(engine, monkeypatch):
    report = _report(engine)
    import app.services.crisis_lab as crisis_lab

    monkeypatch.setattr(
        crisis_lab,
        "_milp_allocations",
        lambda candidates: (
            "solver_failure",
            "SciPy MILP could not run safely: RuntimeError.",
            None,
            {},
        ),
    )
    with Session(engine) as session:
        before_batches = {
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
        response = run_crisis_lab(
            session,
            report.dataset_id,
            CrisisLabRunRequest(dataset_id=report.dataset_id),
        )
        after_batches = {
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
    milp = next(
        item
        for item in response.strategy_results
        if item.strategy == "global_milp"
    )
    assert milp.solver_status == "solver_failure"
    assert milp.selected_transfer_details == []
    assert milp.selected_transfers == 0
    assert before_batches == after_batches
    assert before_orders == after_orders


def test_valid_zero_transfer_milp_is_distinct_from_solver_failure(engine, monkeypatch):
    report = _report(engine)
    import app.services.crisis_lab as crisis_lab

    monkeypatch.setattr(
        crisis_lab,
        "_milp_allocations",
        lambda candidates: (
            "optimal",
            "SciPy MILP found an optimal allocation.",
            0.0,
            {},
        ),
    )
    with Session(engine) as session:
        response = run_crisis_lab(
            session,
            report.dataset_id,
            CrisisLabRunRequest(dataset_id=report.dataset_id),
        )
    milp = next(
        item
        for item in response.strategy_results
        if item.strategy == "global_milp"
    )
    assert milp.solver_status == "optimal"
    assert milp.selected_transfer_details == []
    assert milp.selected_transfers == 0
    assert "failure" not in milp.solver_message.lower()

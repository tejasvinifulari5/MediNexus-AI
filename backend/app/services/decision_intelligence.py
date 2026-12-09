from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import DatasetMetadata, PurchaseOrder
from app.schemas.crisis_lab import CrisisLabRunRequest, SupplierDelay
from app.schemas.decision_intelligence import (
    DecisionAction,
    DecisionAssistantResponse,
    DecisionEvidence,
    DecisionImpact,
    DecisionQuestionRequest,
    DecisionToolExecution,
    DecisionToolName,
)
from app.schemas.forecasting import ForecastRecord, RiskLevel
from app.schemas.supply_intelligence import (
    ExpiryStatus,
    InventoryPositionRecord,
)
from app.services.crisis_lab import run_crisis_lab
from app.services.expiry_intelligence import get_expiry_intelligence
from app.services.global_resource_optimizer import get_transfer_optimization
from app.services.inventory_position import get_inventory_positions
from app.services.procurement_intelligence import get_procurement_recommendations
from app.services.stockout_intelligence import get_forecasts, get_stockout_risks
from app.services.transfer_eligibility import get_transfer_eligibility

logger = logging.getLogger(__name__)

_EVIDENCE_LIMIT = 6
_RISK_ORDER = {
    RiskLevel.CRITICAL: 0,
    RiskLevel.HIGH: 1,
    RiskLevel.MEDIUM: 2,
    RiskLevel.LOW: 3,
    RiskLevel.INSUFFICIENT_DATA: 4,
}
_SUCCESSFUL_SOLVER_STATUSES = {"optimal", "no_eligible_candidates"}


@dataclass(frozen=True)
class DecisionPlan:
    intent: str
    tools: tuple[DecisionToolName, ...]
    supplier_delay_days: int = 7


@dataclass(frozen=True)
class ToolOutput:
    summary: str
    result: dict[str, Any]
    evidence: tuple[DecisionEvidence, ...]


class DecisionToolContext:
    def __init__(
        self,
        session: Session,
        dataset_id: str,
        supplier_delay_days: int = 7,
    ) -> None:
        self.session = session
        self.dataset_id = dataset_id
        self.supplier_delay_days = supplier_delay_days
        self._forecasts: list[ForecastRecord] | None = None
        self._positions: list[InventoryPositionRecord] | None = None

    @property
    def forecasts(self) -> list[ForecastRecord]:
        if self._forecasts is None:
            self._forecasts = get_forecasts(
                self.session,
                self.dataset_id,
                horizon=14,
            ).forecasts
        return self._forecasts

    @property
    def positions(self) -> list[InventoryPositionRecord]:
        if self._positions is None:
            self._positions = get_inventory_positions(
                self.session,
                self.dataset_id,
                self.forecasts,
            ).positions
        return self._positions


ToolExecutor = Callable[[DecisionToolContext], ToolOutput]


def _evidence(
    tool_name: DecisionToolName,
    evidence_id: str,
    title: str,
    source_ref: str,
    details: dict[str, Any],
) -> DecisionEvidence:
    return DecisionEvidence(
        evidence_id=evidence_id,
        tool_name=tool_name,
        title=title,
        source_ref=source_ref,
        details=details,
    )


def _base_result(
    dataset_id: str,
    is_synthetic: bool,
    as_of_date: date,
) -> dict[str, Any]:
    return {
        "dataset_id": dataset_id,
        "is_synthetic": is_synthetic,
        "as_of_date": as_of_date.isoformat(),
    }


def _inventory_tool(context: DecisionToolContext) -> ToolOutput:
    response = get_inventory_positions(
        context.session,
        context.dataset_id,
        context.forecasts,
    )
    positions = sorted(
        response.positions,
        key=lambda item: (item.facility_name, item.medicine_name, item.facility_id, item.medicine_id),
    )
    selected = positions[:_EVIDENCE_LIMIT]
    evidence = tuple(
        _evidence(
            DecisionToolName.GET_INVENTORY,
            f"inventory:{item.facility_id}:{item.medicine_id}",
            f"{item.facility_name} — {item.medicine_name}",
            f"{item.facility_id}/{item.medicine_id}",
            {
                "quantity_unit": item.quantity_unit,
                "physical_on_hand_quantity": item.physical_on_hand_quantity,
                "reserved_quantity": item.reserved_quantity,
                "unexpired_usable_quantity": item.unexpired_usable_quantity,
                "confirmed_incoming_quantity": item.confirmed_incoming_quantity,
                "safety_stock": item.safety_stock,
                "projected_available_inventory_14_days": item.projected_available_inventory_14_days,
                "forecast_demand_next_14_days": item.forecast_demand_next_14_days,
            },
        )
        for item in selected
    )
    refs = [item.evidence_id for item in evidence]
    result = {
        **_base_result(response.dataset_id, response.is_synthetic, response.as_of_date),
        "position_count": len(positions),
        "evidence_refs": refs,
        "evidence_truncated": len(positions) > len(selected),
    }
    return ToolOutput(
        summary=(
            f"Inventory-position service returned {len(positions)} facility–medicine "
            "positions; quantities are shown per medicine unit."
        ),
        result=result,
        evidence=evidence,
    )


def _stockout_tool(context: DecisionToolContext) -> ToolOutput:
    response = get_stockout_risks(context.session, context.dataset_id)
    ranked = sorted(
        response.risks,
        key=lambda item: (
            _RISK_ORDER[item.risk_level],
            item.estimated_days_of_stock
            if item.estimated_days_of_stock is not None
            else float("inf"),
            item.facility_name,
            item.medicine_name,
        ),
    )
    selected = ranked[:_EVIDENCE_LIMIT]
    evidence = tuple(
        _evidence(
            DecisionToolName.GET_STOCKOUT_RISKS,
            f"stockout:{item.facility_id}:{item.medicine_id}",
            f"{item.facility_name} — {item.medicine_name}: {item.risk_level.value}",
            f"{item.facility_id}/{item.medicine_id}",
            {
                "risk_level": item.risk_level.value,
                "projected_risk_level_after_confirmed_inbound": (
                    item.projected_risk_level_after_confirmed_inbound.value
                ),
                "quantity_unit": item.quantity_unit,
                "usable_stock": item.usable_stock,
                "estimated_days_of_stock": item.estimated_days_of_stock,
                "estimated_stockout_date": (
                    item.estimated_stockout_date.isoformat()
                    if item.estimated_stockout_date
                    else None
                ),
                "predicted_demand_next_7_days": item.predicted_demand_next_7_days,
                "predicted_demand_next_14_days": item.predicted_demand_next_14_days,
                "confirmed_inbound_quantity": item.confirmed_inbound_quantity,
                "projected_stockout_date_after_confirmed_inbound": (
                    item.projected_stockout_date_after_confirmed_inbound.isoformat()
                    if item.projected_stockout_date_after_confirmed_inbound
                    else None
                ),
                "risk_explanation": item.risk_explanation,
                "contributing_factors": item.contributing_factors.model_dump(mode="json"),
            },
        )
        for item in selected
    )
    counts = Counter(item.risk_level.value for item in response.risks)
    result = {
        **_base_result(response.dataset_id, response.is_synthetic, response.as_of_date),
        "record_count": len(response.risks),
        "risk_counts": {level.value: counts.get(level.value, 0) for level in RiskLevel},
        "evidence_refs": [item.evidence_id for item in evidence],
        "evidence_truncated": len(response.risks) > len(selected),
    }
    return ToolOutput(
        summary=f"Stockout-risk service returned {len(response.risks)} risk records.",
        result=result,
        evidence=evidence,
    )


def _expiry_tool(context: DecisionToolContext) -> ToolOutput:
    response = get_expiry_intelligence(
        context.session,
        context.dataset_id,
        context.forecasts,
    )
    ranked = sorted(
        response.batches,
        key=lambda item: (
            item.days_until_expiry,
            item.facility_name,
            item.medicine_name,
            item.batch_code,
        ),
    )
    selected = ranked[:_EVIDENCE_LIMIT]
    evidence = tuple(
        _evidence(
            DecisionToolName.GET_EXPIRY_ALERTS,
            f"expiry:{item.batch_id}",
            f"{item.facility_name} — {item.medicine_name}, batch {item.batch_code}",
            item.batch_id,
            {
                "status": item.status.value,
                "quantity_unit": item.quantity_unit,
                "expires_on": item.expires_on.isoformat(),
                "days_until_expiry": item.days_until_expiry,
                "quantity_on_hand": item.quantity_on_hand,
                "quantity_reserved": item.quantity_reserved,
                "unreserved_quantity": item.unreserved_quantity,
                "quantity_at_risk": item.quantity_at_risk,
                "estimated_wastage_quantity": item.estimated_wastage_quantity,
            },
        )
        for item in selected
    )
    counts = Counter(item.status.value for item in response.batches)
    result = {
        **_base_result(response.dataset_id, response.is_synthetic, response.as_of_date),
        "batch_count": len(response.batches),
        "expired_batch_count": counts.get(ExpiryStatus.EXPIRED.value, 0),
        "expiring_within_7_days": counts.get(ExpiryStatus.WITHIN_7_DAYS.value, 0),
        "expiring_within_30_days": (
            counts.get(ExpiryStatus.WITHIN_7_DAYS.value, 0)
            + counts.get(ExpiryStatus.WITHIN_30_DAYS.value, 0)
        ),
        "expiring_within_60_days": (
            counts.get(ExpiryStatus.WITHIN_7_DAYS.value, 0)
            + counts.get(ExpiryStatus.WITHIN_30_DAYS.value, 0)
            + counts.get(ExpiryStatus.WITHIN_60_DAYS.value, 0)
        ),
        "evidence_refs": [item.evidence_id for item in evidence],
        "evidence_truncated": len(response.batches) > len(selected),
    }
    return ToolOutput(
        summary=(
            f"Expiry service returned {result['expired_batch_count']} expired batches "
            f"and {result['expiring_within_7_days']} batches expiring within 7 days."
        ),
        result=result,
        evidence=evidence,
    )


def _procurement_tool(context: DecisionToolContext) -> ToolOutput:
    response = get_procurement_recommendations(
        context.session,
        context.dataset_id,
        context.positions,
    )
    ranked = sorted(
        response.recommendations,
        key=lambda item: (
            item.estimated_procurement_gap <= 0,
            -item.estimated_procurement_gap,
            item.medicine_name,
        ),
    )
    selected = ranked[:_EVIDENCE_LIMIT]
    evidence = tuple(
        _evidence(
            DecisionToolName.GET_PROCUREMENT_RECOMMENDATIONS,
            f"procurement:{item.medicine_id}",
            f"{item.medicine_name}: procurement evidence",
            item.medicine_id,
            {
                "quantity_unit": item.quantity_unit,
                "current_usable_network_stock": item.current_usable_network_stock,
                "safety_stock": item.safety_stock,
                "forecast_network_demand_during_lead_time": (
                    item.forecast_network_demand_during_lead_time
                ),
                "planning_lead_time_days": item.planning_lead_time_days,
                "confirmed_inbound_within_lead_time": (
                    item.confirmed_inbound_within_lead_time
                ),
                "estimated_procurement_gap": item.estimated_procurement_gap,
                "suggested_order_quantity": item.suggested_order_quantity,
                "recommended_supplier_name": item.recommended_supplier_name,
                "expected_delivery_date": (
                    item.expected_delivery_date.isoformat()
                    if item.expected_delivery_date
                    else None
                ),
                "explanation": item.explanation,
                "suitable_suppliers": [
                    supplier.model_dump(mode="json")
                    for supplier in item.suitable_suppliers
                ],
            },
        )
        for item in selected
    )
    positive_gaps = [
        item
        for item in response.recommendations
        if item.estimated_procurement_gap > 0
    ]
    with_inbound = [
        item
        for item in response.recommendations
        if item.confirmed_inbound_within_lead_time > 0
    ]
    result = {
        **_base_result(response.dataset_id, response.is_synthetic, response.as_of_date),
        "recommendation_count": len(response.recommendations),
        "positive_gap_count": len(positive_gaps),
        "medicines_with_confirmed_inbound": len(with_inbound),
        "evidence_refs": [item.evidence_id for item in evidence],
        "evidence_truncated": len(response.recommendations) > len(selected),
    }
    return ToolOutput(
        summary=(
            f"Procurement service returned {len(positive_gaps)} medicine-level gaps "
            f"and confirmed inbound for {len(with_inbound)} medicines."
        ),
        result=result,
        evidence=evidence,
    )


def _transfer_tool(context: DecisionToolContext) -> ToolOutput:
    response = get_transfer_eligibility(
        context.session,
        context.dataset_id,
        context.positions,
    )
    ranked = sorted(
        (edge for edge in response.edges if edge.eligible),
        key=lambda item: (
            -item.receiver_shortage,
            -item.maximum_transferable_quantity,
            item.donor_facility_name,
            item.receiver_facility_name,
        ),
    )
    selected = ranked[:_EVIDENCE_LIMIT]
    evidence = tuple(
        _evidence(
            DecisionToolName.FIND_ELIGIBLE_TRANSFERS,
            (
                f"transfer-eligibility:{item.donor_facility_id}:"
                f"{item.receiver_facility_id}:{item.medicine_id}"
            ),
            f"{item.donor_facility_name} → {item.receiver_facility_name}: {item.medicine_name}",
            (
                f"{item.donor_facility_id}/{item.receiver_facility_id}/"
                f"{item.medicine_id}"
            ),
            {
                "quantity_unit": item.quantity_unit,
                "eligible": item.eligible,
                "eligible_donor_batch_ids": item.eligible_donor_batch_ids,
                "maximum_transferable_quantity": item.maximum_transferable_quantity,
                "receiver_shortage": item.receiver_shortage,
                "donor_safety_stock": item.donor_safety_stock,
                "route_id": item.route_id,
                "route_available": item.route_available,
                "route_travel_time_hours": item.route_travel_time_hours,
                "route_capacity": item.route_capacity,
                "estimated_arrival_date": (
                    item.estimated_arrival_date.isoformat()
                    if item.estimated_arrival_date
                    else None
                ),
                "batch_expiry_eligible": item.batch_expiry_eligible,
                "rejection_reasons": item.rejection_reasons,
            },
        )
        for item in selected
    )
    result = {
        **_base_result(response.dataset_id, response.is_synthetic, response.as_of_date),
        "eligible_edge_count": response.eligible_edge_count,
        "rejected_edge_count": response.rejected_edge_count,
        "rejection_counts": response.rejection_counts,
        "evidence_refs": [item.evidence_id for item in evidence],
        "evidence_truncated": response.eligible_edge_count > len(selected),
    }
    return ToolOutput(
        summary=(
            f"Transfer-eligibility service returned {response.eligible_edge_count} "
            f"eligible opportunities and {response.rejected_edge_count} rejected pairs."
        ),
        result=result,
        evidence=evidence,
    )


def _optimization_tool(context: DecisionToolContext) -> ToolOutput:
    response = get_transfer_optimization(context.session, context.dataset_id)
    selected = response.selected_transfers[:_EVIDENCE_LIMIT]
    evidence: list[DecisionEvidence] = [
        _evidence(
            DecisionToolName.RUN_GLOBAL_OPTIMIZER,
            "optimizer:network-metrics",
            "Global optimizer network metrics",
            response.dataset_id,
            {
                "solver_status": response.solver_status,
                "solver_message": response.solver_message,
                "network_service_level": response.network_metrics.network_service_level,
                "transportation_cost": response.network_metrics.transportation_cost,
                "projected_unmet_demand_by_medicine": (
                    response.network_metrics.projected_unmet_demand_by_medicine
                ),
                "quantity_transferred_by_medicine": (
                    response.network_metrics.quantity_transferred_by_medicine
                ),
            },
        )
    ]
    evidence.extend(
        _evidence(
            DecisionToolName.RUN_GLOBAL_OPTIMIZER,
            (
                f"optimizer-transfer:{item.donor_facility_id}:"
                f"{item.receiver_facility_id}:{item.medicine_id}:{item.source_batch_id}"
            ),
            (
                f"{item.donor_facility_name} → {item.receiver_facility_name}: "
                f"{item.medicine_name}"
            ),
            item.source_batch_id,
            {
                "quantity_unit": item.quantity_unit,
                "allocated_quantity": item.allocated_quantity,
                "source_batch_code": item.source_batch_code,
                "expected_arrival_date": item.expected_arrival_date.isoformat(),
                "donor_stock_remaining": item.donor_stock_remaining,
                "donor_safety_stock_retained": item.donor_safety_stock_retained,
                "route_id": item.route_id,
                "travel_time_hours": item.travel_time_hours,
                "transportation_cost": item.transportation_cost,
                "explanation": item.explanation,
            },
        )
        for item in selected
    )
    baseline = [
        {
            "strategy": item.strategy,
            "network_service_level": item.network_service_level,
            "transportation_cost": item.transportation_cost,
            "facilities_protected_from_projected_stockouts": (
                item.facilities_protected_from_projected_stockouts
            ),
            "selected_transfer_count": len(item.selected_transfers),
            "explanation": item.explanation,
        }
        for item in response.baseline_comparison
    ]
    result = {
        **_base_result(response.dataset_id, response.is_synthetic, response.as_of_date),
        "solver_status": response.solver_status,
        "solver_message": response.solver_message,
        "selected_transfer_count": len(response.selected_transfers),
        "baseline_comparison": baseline,
        "network_metrics": response.network_metrics.model_dump(mode="json"),
        "evidence_refs": [item.evidence_id for item in evidence],
        "assumptions": response.assumptions,
        "limitations": response.limitations,
    }
    return ToolOutput(
        summary=(
            f"Global optimizer status: {response.solver_status}; "
            f"{len(response.selected_transfers)} transfer proposal(s) selected."
        ),
        result=result,
        evidence=tuple(evidence),
    )


def _crisis_situation_evidence(
    run_id: str,
    label: str,
    situation: Any,
    solver_status: str | None = None,
) -> DecisionEvidence:
    details: dict[str, Any] = {
        "network_service_level": situation.network_service_level,
        "transportation_cost": situation.transportation_cost,
        "selected_transfer_count": situation.selected_transfers,
        "eligible_transfer_count": situation.eligible_transfers,
        "description": situation.description,
    }
    if solver_status is not None:
        details["solver_status"] = solver_status
    return _evidence(
        DecisionToolName.RUN_CRISIS_SIMULATION,
        f"crisis:{run_id}:{label}",
        f"CrisisLab {label}",
        run_id,
        details,
    )


def _crisis_tool(context: DecisionToolContext) -> ToolOutput:
    open_orders = context.session.scalars(
        select(PurchaseOrder)
        .where(
            PurchaseOrder.dataset_id == context.dataset_id,
            PurchaseOrder.status == "open",
        )
        .order_by(PurchaseOrder.id)
    ).all()
    scenario = {
        "type": "supplier_delivery_delay",
        "delay_days": context.supplier_delay_days,
        "open_purchase_orders_delayed": len(open_orders),
        "affected_orders_are_all_open_orders": True,
        "applied": bool(open_orders),
    }
    if not open_orders:
        evidence = _evidence(
            DecisionToolName.RUN_CRISIS_SIMULATION,
            "crisis:no-open-orders",
            "No open purchase orders for the supplier-delay scenario",
            context.dataset_id,
            scenario,
        )
        return ToolOutput(
            summary=(
                "No open purchase orders were available, so no supplier-delay "
                "simulation was run."
            ),
            result={"scenario": scenario},
            evidence=(evidence,),
        )

    request = CrisisLabRunRequest(
        dataset_id=context.dataset_id,
        supplier_delays=[
            SupplierDelay(
                purchase_order_id=order.id,
                delay_days=context.supplier_delay_days,
            )
            for order in open_orders
        ],
    )
    response = run_crisis_lab(
        context.session,
        context.dataset_id,
        request,
        persist=False,
    )
    evidence: list[DecisionEvidence] = [
        _crisis_situation_evidence(
            response.run_id,
            "baseline",
            response.baseline_situation,
        ),
        _crisis_situation_evidence(
            response.run_id,
            "disrupted",
            response.disrupted_situation,
        ),
    ]
    strategy_results: list[dict[str, Any]] = []
    for strategy in response.strategy_results:
        strategy_results.append(
            {
                "strategy": strategy.strategy,
                "network_service_level": strategy.network_service_level,
                "transportation_cost": strategy.transportation_cost,
                "selected_transfer_count": strategy.selected_transfers,
                "eligible_transfer_count": strategy.eligible_transfers,
                "solver_status": strategy.solver_status,
                "explanation": strategy.explanation,
            }
        )
        evidence.append(
            _crisis_situation_evidence(
                response.run_id,
                f"strategy:{strategy.strategy}",
                strategy,
                strategy.solver_status,
            )
        )
        evidence.extend(
            _evidence(
                DecisionToolName.RUN_CRISIS_SIMULATION,
                (
                    f"crisis-transfer:{response.run_id}:{strategy.strategy}:"
                    f"{index}:{transfer.source_batch_id}"
                ),
                (
                    f"{strategy.strategy} proposal: {transfer.donor_facility_id} → "
                    f"{transfer.receiver_facility_id}"
                ),
                transfer.source_batch_id,
                transfer.model_dump(mode="json"),
            )
            for index, transfer in enumerate(strategy.selected_transfer_details[:_EVIDENCE_LIMIT])
        )
    result = {
        **_base_result(response.dataset_id, response.is_synthetic, response.as_of_date),
        "run_id": response.run_id,
        "scenario": scenario,
        "solver_status": response.solver_status,
        "baseline_situation": {
            "network_service_level": response.baseline_situation.network_service_level,
            "transportation_cost": response.baseline_situation.transportation_cost,
            "selected_transfer_count": response.baseline_situation.selected_transfers,
        },
        "disrupted_situation": {
            "network_service_level": response.disrupted_situation.network_service_level,
            "transportation_cost": response.disrupted_situation.transportation_cost,
            "selected_transfer_count": response.disrupted_situation.selected_transfers,
        },
        "strategy_results": strategy_results,
        "assumptions": response.assumptions,
        "limitations": response.limitations,
        "evidence_refs": [item.evidence_id for item in evidence],
    }
    return ToolOutput(
        summary=(
            f"CrisisLab ran a {context.supplier_delay_days}-day delay across "
            f"{len(open_orders)} open purchase orders (run {response.run_id})."
        ),
        result=result,
        evidence=tuple(evidence),
    )


TOOL_REGISTRY: dict[DecisionToolName, ToolExecutor] = {
    DecisionToolName.GET_INVENTORY: _inventory_tool,
    DecisionToolName.GET_STOCKOUT_RISKS: _stockout_tool,
    DecisionToolName.GET_EXPIRY_ALERTS: _expiry_tool,
    DecisionToolName.GET_PROCUREMENT_RECOMMENDATIONS: _procurement_tool,
    DecisionToolName.FIND_ELIGIBLE_TRANSFERS: _transfer_tool,
    DecisionToolName.RUN_GLOBAL_OPTIMIZER: _optimization_tool,
    DecisionToolName.RUN_CRISIS_SIMULATION: _crisis_tool,
}


def execute_registered_tool(
    tool_name: DecisionToolName | str,
    context: DecisionToolContext,
) -> tuple[DecisionToolExecution, tuple[DecisionEvidence, ...]]:
    metadata = context.session.get(DatasetMetadata, context.dataset_id)
    if metadata is None or not metadata.is_synthetic:
        raise LookupError(f"Unknown dataset ID: {context.dataset_id}")
    try:
        registered_name = DecisionToolName(tool_name)
    except ValueError:
        raise ValueError(f"Unregistered decision tool: {tool_name}") from None
    executor = TOOL_REGISTRY.get(registered_name)
    if executor is None:
        raise ValueError(f"Unregistered decision tool: {tool_name}")
    try:
        output = executor(context)
    except (LookupError, ValueError, SQLAlchemyError, RuntimeError) as error:
        if isinstance(error, SQLAlchemyError):
            context.session.rollback()
        logger.exception("Decision tool %s failed", registered_name.value)
        return (
            DecisionToolExecution(
                tool_name=registered_name,
                status="failed",
                summary="The registered analysis could not be completed.",
                error=f"{type(error).__name__}: {error}",
            ),
            (),
        )
    return (
        DecisionToolExecution(
            tool_name=registered_name,
            status="succeeded",
            summary=output.summary,
            result=output.result,
        ),
        output.evidence,
    )


def _select_plan(question: str) -> DecisionPlan | None:
    normalized = " ".join(question.casefold().split())
    delay_requested = any(
        term in normalized
        for term in ("delay", "delayed", "late", "disruption")
    )
    delivery_mentioned = any(
        term in normalized
        for term in ("supplier", "delivery", "deliveries", "purchase order")
    )
    if delay_requested and delivery_mentioned:
        match = re.search(r"\b(\d{1,3})\s*(?:-\s*)?days?\b", normalized)
        delay_days = int(match.group(1)) if match else 7
        if not 1 <= delay_days <= 365:
            raise ValueError("Supplier delay scenarios support 1 to 365 days.")
        return DecisionPlan(
            intent="crisis",
            tools=(DecisionToolName.RUN_CRISIS_SIMULATION,),
            supplier_delay_days=delay_days,
        )
    if any(term in normalized for term in ("redistribut", "transfer", "surplus stock", "optimizer")):
        return DecisionPlan(
            intent="transfers",
            tools=(
                DecisionToolName.FIND_ELIGIBLE_TRANSFERS,
                DecisionToolName.RUN_GLOBAL_OPTIMIZER,
            ),
        )
    if any(term in normalized for term in ("expir", "batch", "wastage", "waste")):
        return DecisionPlan(
            intent="expiry",
            tools=(DecisionToolName.GET_EXPIRY_ALERTS,),
        )
    if any(term in normalized for term in ("procurement", "purchase", "supplier order")):
        return DecisionPlan(
            intent="procurement",
            tools=(DecisionToolName.GET_PROCUREMENT_RECOMMENDATIONS,),
        )
    if any(term in normalized for term in ("stockout", "stock-out", "shortage", "running out")):
        return DecisionPlan(
            intent="stockout",
            tools=(DecisionToolName.GET_STOCKOUT_RISKS,),
        )
    if any(term in normalized for term in ("inventory", "network", "supply situation", "overview")):
        return DecisionPlan(
            intent="overview",
            tools=(
                DecisionToolName.GET_INVENTORY,
                DecisionToolName.GET_STOCKOUT_RISKS,
                DecisionToolName.GET_EXPIRY_ALERTS,
                DecisionToolName.GET_PROCUREMENT_RECOMMENDATIONS,
            ),
        )
    return None


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _tool_run(
    runs: list[DecisionToolExecution],
    tool_name: DecisionToolName,
) -> DecisionToolExecution | None:
    return next((run for run in runs if run.tool_name == tool_name), None)


def _impact_from_service_levels(
    tool_name: DecisionToolName,
    comparison: str,
    baseline: float,
    evaluated: float,
    evidence_ref: str,
) -> DecisionImpact:
    return DecisionImpact(
        source_tool=tool_name,
        comparison=comparison,
        metric="Network service level",
        baseline_value=round(baseline * 100, 4),
        evaluated_value=round(evaluated * 100, 4),
        change=round((evaluated - baseline) * 100, 4),
        unit="%",
        change_unit="percentage points",
        evidence_refs=[evidence_ref],
    )


def _answer_plan(
    plan: DecisionPlan,
    runs: list[DecisionToolExecution],
    evidence: list[DecisionEvidence],
) -> tuple[str, list[DecisionAction], list[DecisionImpact], list[str], bool]:
    actions: list[DecisionAction] = []
    impacts: list[DecisionImpact] = []
    limitations: list[str] = []
    data_available = False

    if plan.intent == "stockout":
        run = _tool_run(runs, DecisionToolName.GET_STOCKOUT_RISKS)
        if run is None or run.status == "failed":
            return "Stockout analysis could not be completed from the available service.", actions, impacts, limitations, False
        result = run.result or {}
        if result.get("record_count", 0) == 0:
            return "The stockout-risk service returned no records, so current network risk cannot be determined.", actions, impacts, limitations, False
        data_available = True
        counts = result.get("risk_counts", {})
        summary = (
            "The stockout-risk service classified "
            f"{counts.get('critical', 0)} critical, {counts.get('high', 0)} high, "
            f"{counts.get('medium', 0)} medium and {counts.get('low', 0)} low-risk "
            "facility–medicine records."
        )
        high_risk_refs = [
            item.evidence_id
            for item in evidence
            if item.tool_name == DecisionToolName.GET_STOCKOUT_RISKS
            and item.details.get("risk_level") in {"critical", "high"}
        ]
        if high_risk_refs:
            actions.append(
                DecisionAction(
                    description=(
                        "Review the cited critical/high-risk pairs and verify physical "
                        "usable stock and confirmed inbound before deciding on intervention."
                    ),
                    evidence_refs=high_risk_refs[:3],
                )
            )
        elif evidence:
            actions.append(
                DecisionAction(
                    description=(
                        "Review the cited risk records and confirm their stock and demand "
                        "evidence before taking action."
                    ),
                    evidence_refs=[evidence[0].evidence_id],
                )
            )
    elif plan.intent == "expiry":
        run = _tool_run(runs, DecisionToolName.GET_EXPIRY_ALERTS)
        if run is None or run.status == "failed":
            return "Expiry analysis could not be completed from the available service.", actions, impacts, limitations, False
        result = run.result or {}
        if result.get("batch_count", 0) == 0:
            return "The expiry service returned no batch records, so expiry risk cannot be assessed.", actions, impacts, limitations, False
        data_available = True
        summary = (
            f"The expiry service returned {result.get('expired_batch_count', 0)} expired "
            f"batches, {result.get('expiring_within_7_days', 0)} expiring within 7 days, "
            f"{result.get('expiring_within_30_days', 0)} within 30 days and "
            f"{result.get('expiring_within_60_days', 0)} within 60 days."
        )
        if evidence:
            actions.append(
                DecisionAction(
                    description=(
                        "Verify the cited batch balances and expiry dates, then follow "
                        "facility FEFO procedures; expired stock must not be treated as usable."
                    ),
                    evidence_refs=[item.evidence_id for item in evidence[:3]],
                )
            )
    elif plan.intent == "procurement":
        run = _tool_run(runs, DecisionToolName.GET_PROCUREMENT_RECOMMENDATIONS)
        if run is None or run.status == "failed":
            return "Procurement analysis could not be completed from the available service.", actions, impacts, limitations, False
        result = run.result or {}
        if result.get("recommendation_count", 0) == 0:
            return "The procurement service returned no recommendations, so procurement need cannot be assessed.", actions, impacts, limitations, False
        data_available = True
        summary = (
            f"The procurement service returned {result.get('positive_gap_count', 0)} "
            "medicine-level positive gaps and confirmed inbound for "
            f"{result.get('medicines_with_confirmed_inbound', 0)} medicines. "
            "Recommendations are reported by medicine and unit; quantities are not pooled."
        )
        gap_refs = [
            item.evidence_id
            for item in evidence
            if item.tool_name == DecisionToolName.GET_PROCUREMENT_RECOMMENDATIONS
            and (item.details.get("estimated_procurement_gap") or 0) > 0
        ]
        if gap_refs:
            actions.append(
                DecisionAction(
                    description=(
                        "Review each cited gap alongside its returned forecast, inbound "
                        "stock and supplier options; confirm availability before placing "
                        "any order."
                    ),
                    evidence_refs=gap_refs[:3],
                )
            )
        limitations.append(
            "The assistant does not create purchase orders; supplier availability and order decisions require human confirmation."
        )
    elif plan.intent == "transfers":
        eligibility = _tool_run(runs, DecisionToolName.FIND_ELIGIBLE_TRANSFERS)
        optimizer = _tool_run(runs, DecisionToolName.RUN_GLOBAL_OPTIMIZER)
        if eligibility is not None and eligibility.status == "succeeded":
            eligibility_result = eligibility.result or {}
            data_available = True
            eligible_count = eligibility_result.get("eligible_edge_count", 0)
            if optimizer is not None and optimizer.status == "succeeded":
                optimizer_result = optimizer.result or {}
                solver_status = optimizer_result.get("solver_status", "unknown")
                selected_count = optimizer_result.get("selected_transfer_count", 0)
                summary = (
                    f"Eligibility analysis returned {eligible_count} candidate edge(s). "
                    f"The global optimizer reported {solver_status} and selected "
                    f"{selected_count} transfer proposal(s). These are advisory proposals, "
                    "not executed transfers."
                )
                network_ref = "optimizer:network-metrics"
                if solver_status in _SUCCESSFUL_SOLVER_STATUSES:
                    baselines = optimizer_result.get("baseline_comparison", [])
                    no_action = next(
                        (item for item in baselines if item.get("strategy") == "do_nothing"),
                        None,
                    )
                    optimized = next(
                        (item for item in baselines if item.get("strategy") == "global_milp"),
                        None,
                    )
                    if no_action and optimized:
                        impacts.append(
                            _impact_from_service_levels(
                                DecisionToolName.RUN_GLOBAL_OPTIMIZER,
                                "Global MILP proposal versus do-nothing baseline",
                                no_action["network_service_level"],
                                optimized["network_service_level"],
                                network_ref,
                            )
                        )
                transfer_refs = [
                    item.evidence_id
                    for item in evidence
                    if item.tool_name == DecisionToolName.RUN_GLOBAL_OPTIMIZER
                    and item.evidence_id.startswith("optimizer-transfer:")
                ]
                if transfer_refs:
                    actions.append(
                        DecisionAction(
                            description=(
                                "Review the optimizer's selected batch/route proposals, "
                                "confirm current availability and transport constraints, "
                                "and obtain human approval before any transfer."
                            ),
                            evidence_refs=transfer_refs[:3],
                        )
                    )
                elif eligible_count:
                    eligible_refs = [
                        item.evidence_id
                        for item in evidence
                        if item.tool_name == DecisionToolName.FIND_ELIGIBLE_TRANSFERS
                    ]
                    if eligible_refs:
                        actions.append(
                            DecisionAction(
                                description=(
                                    "Review the independent eligible edges and optimizer "
                                    "status; no transfer is approved or executed."
                                ),
                                evidence_refs=eligible_refs[:3],
                            )
                        )
                limitations.extend(optimizer_result.get("limitations", []))
            else:
                summary = (
                    f"Eligibility analysis returned {eligible_count} candidate edge(s), "
                    "but the global optimizer did not return a result."
                )
                eligible_refs = [
                    item.evidence_id
                    for item in evidence
                    if item.tool_name == DecisionToolName.FIND_ELIGIBLE_TRANSFERS
                ]
                if eligible_refs:
                    actions.append(
                        DecisionAction(
                            description=(
                                "Review the returned eligible edges manually; shared "
                                "inventory and route capacity have not been optimized."
                            ),
                            evidence_refs=eligible_refs[:3],
                        )
                    )
        elif optimizer is not None and optimizer.status == "succeeded":
            data_available = True
            result = optimizer.result or {}
            summary = (
                f"The global optimizer reported {result.get('solver_status', 'unknown')} "
                f"and selected {result.get('selected_transfer_count', 0)} transfer proposal(s)."
            )
        else:
            return "Transfer analysis could not be completed from the available services.", actions, impacts, limitations, False
        limitations.append(
            "Transfer eligibility and optimizer outputs are planning recommendations only; no inventory or transfer records are changed."
        )
    elif plan.intent == "crisis":
        run = _tool_run(runs, DecisionToolName.RUN_CRISIS_SIMULATION)
        if run is None or run.status == "failed":
            return "CrisisLab simulation could not be completed from the available service.", actions, impacts, limitations, False
        result = run.result or {}
        scenario = result.get("scenario", {})
        if not scenario.get("applied"):
            return (
                "No open purchase orders were available for the predefined supplier-delay "
                "scenario; no simulation result is available."
            ), actions, impacts, limitations, False
        data_available = True
        baseline = result["baseline_situation"]
        disrupted = result["disrupted_situation"]
        summary = (
            f"CrisisLab applied a {scenario['delay_days']}-day delay to "
            f"{scenario['open_purchase_orders_delayed']} open purchase order(s). "
            "Network service level changed from "
            f"{baseline['network_service_level']:.1%} before disruption to "
            f"{disrupted['network_service_level']:.1%} before redistribution."
        )
        summary_ref = f"crisis:{result['run_id']}:disrupted"
        impacts.append(
            _impact_from_service_levels(
                DecisionToolName.RUN_CRISIS_SIMULATION,
                "Supplier-delay disruption versus baseline, before redistribution",
                baseline["network_service_level"],
                disrupted["network_service_level"],
                summary_ref,
            )
        )
        strategy_results = {
            item["strategy"]: item
            for item in result.get("strategy_results", [])
        }
        do_nothing = strategy_results.get("do_nothing")
        if do_nothing:
            for strategy_name in ("greedy", "global_milp"):
                strategy = strategy_results.get(strategy_name)
                if strategy is None:
                    continue
                if (
                    strategy_name == "global_milp"
                    and strategy.get("solver_status") not in _SUCCESSFUL_SOLVER_STATUSES
                ):
                    continue
                impacts.append(
                    _impact_from_service_levels(
                        DecisionToolName.RUN_CRISIS_SIMULATION,
                        f"{strategy_name} strategy versus do-nothing under the same disruption",
                        do_nothing["network_service_level"],
                        strategy["network_service_level"],
                        f"crisis:{result['run_id']}:strategy:{strategy_name}",
                    )
                )
        action_refs = [
            item.evidence_id
            for item in evidence
            if item.tool_name == DecisionToolName.RUN_CRISIS_SIMULATION
            and item.evidence_id in {
                f"crisis:{result['run_id']}:disrupted",
                f"crisis:{result['run_id']}:strategy:greedy",
                f"crisis:{result['run_id']}:strategy:global_milp",
            }
        ]
        if action_refs:
            actions.append(
                DecisionAction(
                    description=(
                        "Review the delay duration and scenario assumptions, then compare "
                        "the strategy results with operational leads; simulation outputs "
                        "do not change orders or execute transfers."
                    ),
                    evidence_refs=action_refs,
                )
            )
        limitations.extend(result.get("assumptions", []))
        limitations.extend(result.get("limitations", []))
    else:
        runs_by_name = {run.tool_name: run for run in runs}
        successful = [
            runs_by_name[name]
            for name in plan.tools
            if name in runs_by_name and runs_by_name[name].status == "succeeded"
        ]
        if not successful:
            return "No registered analysis returned evidence for the network overview.", actions, impacts, limitations, False
        parts: list[str] = []
        for run in successful:
            result = run.result or {}
            if run.tool_name == DecisionToolName.GET_INVENTORY:
                position_count = result.get("position_count", 0)
                parts.append(
                    f"{position_count} inventory positions"
                    if position_count
                    else "no inventory positions returned"
                )
            elif run.tool_name == DecisionToolName.GET_STOCKOUT_RISKS:
                if result.get("record_count", 0):
                    counts = result.get("risk_counts", {})
                    parts.append(
                        f"{counts.get('critical', 0)} critical and {counts.get('high', 0)} high stockout risks"
                    )
                else:
                    parts.append("no stockout-risk records returned")
            elif run.tool_name == DecisionToolName.GET_EXPIRY_ALERTS:
                if result.get("batch_count", 0):
                    parts.append(
                        f"{result.get('expired_batch_count', 0)} expired batches and "
                        f"{result.get('expiring_within_7_days', 0)} expiring within 7 days"
                    )
                else:
                    parts.append("no expiry batch records returned")
            elif run.tool_name == DecisionToolName.GET_PROCUREMENT_RECOMMENDATIONS:
                if result.get("recommendation_count", 0):
                    parts.append(
                        f"{result.get('positive_gap_count', 0)} medicine-level procurement gaps"
                    )
                else:
                    parts.append("no procurement recommendations returned")
        summary = (
            "Current service outputs: "
            + "; ".join(parts)
            + ". Stock quantities remain separated by medicine and unit."
        )
        data_available = any(
            (run.result or {}).get(
                {
                    DecisionToolName.GET_INVENTORY: "position_count",
                    DecisionToolName.GET_STOCKOUT_RISKS: "record_count",
                    DecisionToolName.GET_EXPIRY_ALERTS: "batch_count",
                    DecisionToolName.GET_PROCUREMENT_RECOMMENDATIONS: "recommendation_count",
                }[run.tool_name],
                0,
            )
            > 0
            for run in successful
        )
        for run in successful:
            refs = [
                item.evidence_id
                for item in evidence
                if item.tool_name == run.tool_name
            ]
            if refs:
                actions.append(
                    DecisionAction(
                        description=(
                            f"Review the evidence returned by {run.tool_name.value} "
                            "and confirm the underlying records before acting."
                        ),
                        evidence_refs=refs[:2],
                    )
                )
        limitations.append(
            "A network overview summarizes returned records; it does not combine quantities across different medicines or units."
        )

    return summary, actions, impacts, limitations, data_available


def answer_decision_question(
    session: Session,
    request: DecisionQuestionRequest,
    dataset_id: str,
) -> DecisionAssistantResponse:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None or not metadata.is_synthetic:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    plan = _select_plan(request.question)
    if plan is None:
        return DecisionAssistantResponse(
            dataset_id=metadata.dataset_id,
            is_synthetic=metadata.is_synthetic,
            as_of_date=metadata.as_of_date.isoformat(),
            response_mode="deterministic_fallback",
            answer_status="unsupported_question",
            situation_summary=(
                "I could not map that question to a registered analysis. Try asking about "
                "stockout risk, batch expiry, procurement, redistribution, inventory, or "
                "supplier-delivery delays."
            ),
            limitations=[
                "Only predefined, allowlisted analyses are available; arbitrary tools, code and database queries are not accepted.",
            ],
        )

    context = DecisionToolContext(
        session,
        dataset_id,
        supplier_delay_days=plan.supplier_delay_days,
    )
    runs: list[DecisionToolExecution] = []
    evidence: list[DecisionEvidence] = []
    for tool_name in plan.tools:
        run, tool_evidence = execute_registered_tool(tool_name, context)
        runs.append(run)
        evidence.extend(tool_evidence)

    summary, actions, impacts, limitations, data_available = _answer_plan(
        plan,
        runs,
        evidence,
    )
    failed_count = sum(run.status == "failed" for run in runs)
    succeeded_count = len(runs) - failed_count
    if not data_available or succeeded_count == 0:
        answer_status = "insufficient_evidence"
    elif failed_count:
        answer_status = "partial"
    else:
        answer_status = "answered"

    if metadata.is_synthetic:
        limitations.append(
            "This response uses synthetic dataset records and is not evidence of real-world clinical or operational performance."
        )
    limitations.extend(
        [
            "Recommendations are decision support only and require human review.",
            "The assistant does not modify inventory, create purchase orders or approve/execute transfers.",
        ]
    )
    for run in runs:
        if run.status == "failed" and run.error:
            limitations.append(f"{run.tool_name.value} failed: {run.error}")

    return DecisionAssistantResponse(
        dataset_id=metadata.dataset_id,
        is_synthetic=metadata.is_synthetic,
        as_of_date=metadata.as_of_date.isoformat(),
        response_mode="deterministic_fallback",
        answer_status=answer_status,
        situation_summary=summary,
        evidence=evidence,
        recommended_actions=actions,
        expected_impact=impacts,
        limitations=_unique(limitations),
        tools_used=runs,
    )

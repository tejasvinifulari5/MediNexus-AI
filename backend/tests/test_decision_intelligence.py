from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from app.config import GeneratorConfig
from app.main import create_app
from app.models import (
    CrisisLabRun,
    DatasetMetadata,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    Supplier,
)
from app.schemas.decision_intelligence import (
    DecisionQuestionRequest,
    DecisionToolName,
)
from app.services.decision_intelligence import (
    TOOL_REGISTRY,
    DecisionToolContext,
    ToolOutput,
    answer_decision_question,
    execute_registered_tool,
)
from app.services.synthetic_data_generator import generate_dataset


_OPERATOR_TOKEN = "o" * 48
_SUPERVISOR_TOKEN = "s" * 48


@pytest.fixture(autouse=True)
def configured_local_operator_tokens(monkeypatch):
    monkeypatch.setenv("MEDINEXUS_OPERATOR_01_TOKEN", _OPERATOR_TOKEN)
    monkeypatch.setenv("MEDINEXUS_SUPERVISOR_01_TOKEN", _SUPERVISOR_TOKEN)


def _auth_headers(token: str = _OPERATOR_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _report(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            seed=42,
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=90,
        ),
    )
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        facility = session.scalars(
            select(Facility).where(Facility.dataset_id == report.dataset_id)
        ).first()
        medicine = session.scalars(
            select(Medicine).where(Medicine.dataset_id == report.dataset_id)
        ).first()
        supplier = session.scalars(
            select(Supplier).where(Supplier.dataset_id == report.dataset_id)
        ).first()
        assert metadata is not None
        assert facility is not None
        assert medicine is not None
        assert supplier is not None
        session.add(
            PurchaseOrder(
                id="decision-test-open-order",
                dataset_id=report.dataset_id,
                facility_id=facility.id,
                supplier_id=supplier.id,
                medicine_id=medicine.id,
                quantity_unit=medicine.quantity_unit,
                quantity_ordered=12,
                ordered_on=metadata.as_of_date - timedelta(days=1),
                expected_on=metadata.as_of_date + timedelta(days=3),
                received_on=None,
                status="open",
                is_synthetic=True,
            )
        )
        session.commit()
    return report


def test_each_registered_tool_executes_existing_analytics(engine):
    report = _report(engine)
    with Session(engine) as session:
        context = DecisionToolContext(session, report.dataset_id)
        assert set(TOOL_REGISTRY) == set(DecisionToolName)
        for tool_name in DecisionToolName:
            execution, evidence = execute_registered_tool(tool_name, context)
            assert execution.status == "succeeded", execution.error
            assert execution.result is not None
            assert evidence


def test_unknown_tool_names_are_rejected(engine):
    report = _report(engine)
    with Session(engine) as session:
        context = DecisionToolContext(session, report.dataset_id)
        try:
            execute_registered_tool("execute_sql", context)
        except ValueError as error:
            assert "Unregistered decision tool" in str(error)
        else:
            raise AssertionError("An unregistered tool name was accepted")


def test_deterministic_fallback_routes_question_and_returns_traceable_evidence(engine):
    report = _report(engine)
    client = TestClient(create_app(engine))
    response = client.post(
        "/api/v1/decision-intelligence/ask",
        json={
            "question": "Which medicines have the highest stockout risk?",
            "dataset_id": report.dataset_id,
        },
        headers=_auth_headers(),
    )
    assert response.status_code == 200
    result = response.json()
    assert result["response_mode"] == "deterministic_fallback"
    assert result["answer_status"] == "answered"
    assert result["tools_used"][0]["tool_name"] == "get_stockout_risks"
    assert result["is_synthetic"] is True
    evidence_ids = {item["evidence_id"] for item in result["evidence"]}
    assert evidence_ids
    for action in result["recommended_actions"]:
        assert action["human_review_required"] is True
        assert action["evidence_refs"]
        assert set(action["evidence_refs"]) <= evidence_ids
    for impact in result["expected_impact"]:
        assert set(impact["evidence_refs"]) <= evidence_ids


def test_tool_failure_is_reported_without_hiding_successful_analysis(engine, monkeypatch):
    report = _report(engine)

    def fail(context):
        assert context.dataset_id == report.dataset_id
        raise RuntimeError("simulated analysis failure")

    monkeypatch.setitem(
        TOOL_REGISTRY,
        DecisionToolName.GET_STOCKOUT_RISKS,
        fail,
    )
    with Session(engine) as session:
        result = answer_decision_question(
            session,
            DecisionQuestionRequest(question="Explain the current network supply situation."),
            report.dataset_id,
        )
    assert result.answer_status == "partial"
    failed = next(
        item for item in result.tools_used
        if item.tool_name == DecisionToolName.GET_STOCKOUT_RISKS
    )
    assert failed.status == "failed"
    assert "simulated analysis failure" in (failed.error or "")
    assert any("get_stockout_risks failed" in item for item in result.limitations)


def test_empty_analysis_returns_insufficient_evidence_not_a_fabricated_answer(
    engine,
    monkeypatch,
):
    report = _report(engine)

    def empty_stockout(context):
        return ToolOutput(
            summary="No risk records returned.",
            result={
                "dataset_id": context.dataset_id,
                "record_count": 0,
                "risk_counts": {},
            },
            evidence=(),
        )

    monkeypatch.setitem(
        TOOL_REGISTRY,
        DecisionToolName.GET_STOCKOUT_RISKS,
        empty_stockout,
    )
    with Session(engine) as session:
        result = answer_decision_question(
            session,
            DecisionQuestionRequest(
                question="Which medicines have the highest stockout risk?"
            ),
            report.dataset_id,
        )
    assert result.answer_status == "insufficient_evidence"
    assert "cannot be determined" in result.situation_summary
    assert result.evidence == []
    assert result.recommended_actions == []
    assert result.expected_impact == []


def test_invalid_and_oversized_questions_are_rejected(engine):
    report = _report(engine)
    client = TestClient(create_app(engine))
    for question in ("   ", "x" * 1001):
        response = client.post(
            "/api/v1/decision-intelligence/ask",
            json={"question": question, "dataset_id": report.dataset_id},
            headers=_auth_headers(),
        )
        assert response.status_code == 422
    extra_tool = client.post(
        "/api/v1/decision-intelligence/ask",
        json={
            "question": "Which medicines have the highest stockout risk?",
            "tool": "get_inventory",
            "dataset_id": report.dataset_id,
        },
        headers=_auth_headers(),
    )
    assert extra_tool.status_code == 422


def test_unsupported_question_does_not_run_tools(engine):
    report = _report(engine)
    with Session(engine) as session:
        result = answer_decision_question(
            session,
            DecisionQuestionRequest(question="Tell me a joke."),
            report.dataset_id,
        )
    assert result.answer_status == "unsupported_question"
    assert result.tools_used == []
    assert result.evidence == []


def test_decision_intelligence_service_rejects_non_synthetic_dataset(engine):
    report = _report(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
        connection.exec_driver_sql(
            "UPDATE dataset_metadata SET is_synthetic = 0 WHERE dataset_id = ?",
            (report.dataset_id,),
        )

    with Session(engine) as session:
        with pytest.raises(LookupError, match="Unknown dataset ID"):
            answer_decision_question(
                session,
                DecisionQuestionRequest(
                    question="Which medicines have the highest stockout risk?"
                ),
                report.dataset_id,
            )


def test_analysis_and_crisis_scenario_do_not_mutate_operational_records(engine):
    report = _report(engine)
    with Session(engine) as session:
        batches_before = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id
            )
        ).all()
        orders_before = session.scalars(
            select(PurchaseOrder).where(
                PurchaseOrder.dataset_id == report.dataset_id
            )
        ).all()
        batch_state = sorted(
            (item.id, item.quantity_on_hand, item.quantity_reserved)
            for item in batches_before
        )
        order_state = sorted(
            (
                item.id,
                item.status,
                item.quantity_ordered,
                item.expected_on,
                item.received_on,
            )
            for item in orders_before
        )

        answer_decision_question(
            session,
            DecisionQuestionRequest(
                question="Where can we redistribute available stock?"
            ),
            report.dataset_id,
        )
        answer_decision_question(
            session,
            DecisionQuestionRequest(
                question="What happens if supplier deliveries are delayed?"
            ),
            report.dataset_id,
        )

        batches_after = session.scalars(
            select(InventoryBatch).where(
                InventoryBatch.dataset_id == report.dataset_id
            )
        ).all()
        orders_after = session.scalars(
            select(PurchaseOrder).where(
                PurchaseOrder.dataset_id == report.dataset_id
            )
        ).all()
        assert batch_state == sorted(
            (item.id, item.quantity_on_hand, item.quantity_reserved)
            for item in batches_after
        )
        assert order_state == sorted(
            (
                item.id,
                item.status,
                item.quantity_ordered,
                item.expected_on,
                item.received_on,
            )
            for item in orders_after
        )
        assert session.scalars(
            select(CrisisLabRun.id).where(
                CrisisLabRun.dataset_id == report.dataset_id
            )
        ).all() == []


def test_supplier_delay_question_uses_explicit_delay_days(engine):
    report = _report(engine)
    with Session(engine) as session:
        result = answer_decision_question(
            session,
            DecisionQuestionRequest(
                question="Simulate supplier deliveries delayed by 14 days."
            ),
            report.dataset_id,
        )
        persisted_runs = session.scalars(
            select(CrisisLabRun.id).where(
                CrisisLabRun.dataset_id == report.dataset_id
            )
        ).all()
    assert result.response_mode == "deterministic_fallback"
    assert result.tools_used[0].tool_name == DecisionToolName.RUN_CRISIS_SIMULATION
    assert result.tools_used[0].result is not None
    scenario = result.tools_used[0].result["scenario"]
    assert scenario["delay_days"] == 14
    assert persisted_runs == []


def test_decision_intelligence_requires_auth_and_never_persists_crisis_runs(engine):
    report = _report(engine)
    client = TestClient(create_app(engine))
    request = {
        "question": "What happens if supplier deliveries are delayed?",
        "dataset_id": report.dataset_id,
    }

    missing_token = client.post("/api/v1/decision-intelligence/ask", json=request)
    invalid_token = client.post(
        "/api/v1/decision-intelligence/ask",
        json=request,
        headers=_auth_headers("invalid-token"),
    )
    with Session(engine) as session:
        assert session.scalars(
            select(CrisisLabRun.id).where(
                CrisisLabRun.dataset_id == report.dataset_id
            )
        ).all() == []
    authorized = client.post(
        "/api/v1/decision-intelligence/ask",
        json=request,
        headers=_auth_headers(),
    )

    assert missing_token.status_code == 401
    assert invalid_token.status_code == 401
    assert authorized.status_code == 200
    assert authorized.json()["answer_status"] == "answered"
    with Session(engine) as session:
        assert session.scalars(
            select(CrisisLabRun.id).where(
                CrisisLabRun.dataset_id == report.dataset_id
            )
        ).all() == []

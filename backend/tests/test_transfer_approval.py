from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from app.config import GeneratorConfig
from app.main import create_app
from app.models import (
    DatasetMetadata,
    InventoryBatch,
    InventoryMovement,
    PurchaseOrder,
    TransferProposal,
    TransferProposalAudit,
    TransferProposalRun,
)
from app.schemas.transfer_approval import (
    TransferProposalReviewRequest,
    TransferProposalStatus,
)
from app.services.global_resource_optimizer import get_transfer_optimization
from app.services.synthetic_data_generator import generate_dataset


_OPERATOR_TOKEN = "o" * 48
_SUPERVISOR_TOKEN = "s" * 48


@pytest.fixture(autouse=True)
def configured_local_operator_tokens(monkeypatch):
    monkeypatch.setenv("MEDINEXUS_OPERATOR_01_TOKEN", _OPERATOR_TOKEN)
    monkeypatch.setenv("MEDINEXUS_SUPERVISOR_01_TOKEN", _SUPERVISOR_TOKEN)


def _auth_headers(token: str = _OPERATOR_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _generate(client: TestClient, dataset_id: str, token: str = _OPERATOR_TOKEN):
    return client.post(
        "/api/v1/transfers/proposals/generate",
        json={"dataset_id": dataset_id},
        headers=_auth_headers(token),
    )


def _generated(engine):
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


def _records_snapshot(session: Session, model, dataset_id: str):
    rows = session.scalars(
        select(model)
        .where(model.dataset_id == dataset_id)
        .order_by(*model.__table__.primary_key.columns)
    )
    return [
        tuple(getattr(row, column.key) for column in model.__table__.columns)
        for row in rows
    ]


def _operational_snapshot(engine, dataset_id: str):
    with Session(engine) as session:
        return {
            model.__tablename__: _records_snapshot(session, model, dataset_id)
            for model in (InventoryBatch, PurchaseOrder, InventoryMovement)
        }


def test_optimizer_proposals_are_persisted_idempotently_with_audit_evidence(engine):
    report = _generated(engine)
    with Session(engine) as session:
        optimizer_response = get_transfer_optimization(session, report.dataset_id)
    assert optimizer_response.selected_transfers

    before = _operational_snapshot(engine, report.dataset_id)
    client = TestClient(create_app(engine))
    generated = _generate(client, report.dataset_id)
    assert generated.status_code == 200
    result = generated.json()
    assert result["already_generated"] is False
    assert result["is_synthetic"] is True
    assert result["optimizer_run"]["optimizer_response"]["selected_transfers"] == [
        item.model_dump(mode="json")
        for item in optimizer_response.selected_transfers
    ]
    assert len(result["proposals"]) == len(optimizer_response.selected_transfers)
    assert all(item["status"] == "pending_review" for item in result["proposals"])

    with Session(engine) as session:
        batches = {
            batch.id: batch
            for batch in session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == report.dataset_id
                )
            )
        }
        for proposal in result["proposals"]:
            transfer = proposal["recommendation"]
            assert proposal["batch_expiry_date"] == batches[
                transfer["source_batch_id"]
            ].expires_on.isoformat()

    repeated = _generate(client, report.dataset_id)
    assert repeated.status_code == 200
    repeated_result = repeated.json()
    assert repeated_result["already_generated"] is True
    assert repeated_result["optimizer_run"]["optimizer_run_id"] == result[
        "optimizer_run"
    ]["optimizer_run_id"]
    assert {
        item["proposal_id"] for item in repeated_result["proposals"]
    } == {item["proposal_id"] for item in result["proposals"]}

    first = result["proposals"][0]
    detail = client.get(
        f"/api/v1/transfers/proposals/{first['proposal_id']}",
        headers=_auth_headers(),
    )
    audit = client.get(
        f"/api/v1/transfers/proposals/{first['proposal_id']}/audit",
        headers=_auth_headers(),
    )
    filtered = client.get(
        "/api/v1/transfers/proposals",
        params={"dataset_id": report.dataset_id, "status": "pending_review"},
        headers=_auth_headers(),
    )
    assert detail.status_code == 200
    assert detail.json()["proposal"]["recommendation"] == first["recommendation"]
    assert audit.status_code == 200
    assert audit.json()["history"][0]["new_status"] == "pending_review"
    assert audit.json()["history"][0]["operator_identifier"] == "operator-01"
    assert len(filtered.json()["proposals"]) == len(result["proposals"])
    assert _operational_snapshot(engine, report.dataset_id) == before


def test_proposal_reads_require_local_operator_auth(engine, monkeypatch):
    report = _generated(engine)
    client = TestClient(create_app(engine))
    generated = _generate(client, report.dataset_id)
    proposal_id = generated.json()["proposals"][0]["proposal_id"]

    unauthenticated_responses = (
        client.get(
            "/api/v1/transfers/proposals",
            params={"dataset_id": report.dataset_id},
        ),
        client.get(f"/api/v1/transfers/proposals/{proposal_id}"),
        client.get(f"/api/v1/transfers/proposals/{proposal_id}/audit"),
    )
    assert all(response.status_code == 401 for response in unauthenticated_responses)

    invalid_headers = _auth_headers("invalid-token")
    invalid_responses = (
        client.get(
            "/api/v1/transfers/proposals",
            params={"dataset_id": report.dataset_id},
            headers=invalid_headers,
        ),
        client.get(
            f"/api/v1/transfers/proposals/{proposal_id}",
            headers=invalid_headers,
        ),
        client.get(
            f"/api/v1/transfers/proposals/{proposal_id}/audit",
            headers=invalid_headers,
        ),
    )
    assert all(response.status_code == 401 for response in invalid_responses)

    authorized_headers = _auth_headers()
    authorized_responses = (
        client.get(
            "/api/v1/transfers/proposals",
            params={"dataset_id": report.dataset_id},
            headers=authorized_headers,
        ),
        client.get(
            f"/api/v1/transfers/proposals/{proposal_id}",
            headers=authorized_headers,
        ),
        client.get(
            f"/api/v1/transfers/proposals/{proposal_id}/audit",
            headers=authorized_headers,
        ),
    )
    assert all(response.status_code == 200 for response in authorized_responses)

    monkeypatch.delenv("MEDINEXUS_OPERATOR_01_TOKEN")
    unconfigured_responses = (
        client.get(
            "/api/v1/transfers/proposals",
            params={"dataset_id": report.dataset_id},
            headers=authorized_headers,
        ),
        client.get(
            f"/api/v1/transfers/proposals/{proposal_id}",
            headers=authorized_headers,
        ),
        client.get(
            f"/api/v1/transfers/proposals/{proposal_id}/audit",
            headers=authorized_headers,
        ),
    )
    assert all(response.status_code == 503 for response in unconfigured_responses)


def test_non_synthetic_proposals_are_hidden_and_cannot_be_reviewed(engine):
    report = _generated(engine)
    client = TestClient(create_app(engine))
    generated = _generate(client, report.dataset_id)
    proposal_id = generated.json()["proposals"][0]["proposal_id"]

    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
        connection.exec_driver_sql(
            "UPDATE dataset_metadata SET is_synthetic = 0 WHERE dataset_id = ?",
            (report.dataset_id,),
        )

    detail = client.get(
        f"/api/v1/transfers/proposals/{proposal_id}",
        headers=_auth_headers(),
    )
    audit = client.get(
        f"/api/v1/transfers/proposals/{proposal_id}/audit",
        headers=_auth_headers(),
    )
    approved = client.post(
        f"/api/v1/transfers/proposals/{proposal_id}/approve",
        json={"reason": "Review hidden provenance"},
        headers=_auth_headers(),
    )
    rejected = client.post(
        f"/api/v1/transfers/proposals/{proposal_id}/reject",
        json={"reason": "Review hidden provenance"},
        headers=_auth_headers(),
    )

    assert detail.status_code == 404
    assert audit.status_code == 404
    assert approved.status_code == 404
    assert rejected.status_code == 404
    with Session(engine) as session:
        proposal = session.get(TransferProposal, proposal_id)
        history = session.scalars(
            select(TransferProposalAudit).where(
                TransferProposalAudit.proposal_id == proposal_id
            )
        ).all()
    assert proposal is not None
    assert proposal.status == "pending_review"
    assert [event.new_status for event in history] == ["pending_review"]


def test_approval_and_rejection_are_final_and_leave_operational_records_unchanged(engine):
    report = _generated(engine)
    before = _operational_snapshot(engine, report.dataset_id)
    client = TestClient(create_app(engine))
    generated = _generate(client, report.dataset_id)
    proposals = generated.json()["proposals"]
    assert len(proposals) >= 2
    approve_id, reject_id = proposals[0]["proposal_id"], proposals[1]["proposal_id"]

    approved = client.post(
        f"/api/v1/transfers/proposals/{approve_id}/approve",
        json={"reason": "Evidence reviewed"},
        headers=_auth_headers(),
    )
    rejected = client.post(
        f"/api/v1/transfers/proposals/{reject_id}/reject",
        json={"reason": "Route not operational"},
        headers=_auth_headers(_SUPERVISOR_TOKEN),
    )
    assert approved.status_code == 200
    assert approved.json()["proposal"]["status"] == "approved"
    assert rejected.status_code == 200
    assert rejected.json()["proposal"]["status"] == "rejected"

    assert client.post(
        f"/api/v1/transfers/proposals/{approve_id}/approve",
        json={"reason": "Repeat"},
        headers=_auth_headers(),
    ).status_code == 409
    assert client.post(
        f"/api/v1/transfers/proposals/{reject_id}/approve",
        json={"reason": "Attempt to reverse"},
        headers=_auth_headers(),
    ).status_code == 409
    assert client.post(
        f"/api/v1/transfers/proposals/{approve_id}/reject",
        json={"reason": "Attempt to reverse"},
        headers=_auth_headers(),
    ).status_code == 409

    with Session(engine) as session:
        approval_history = session.scalars(
            select(TransferProposalAudit).where(
                TransferProposalAudit.proposal_id == approve_id
            )
        ).all()
        rejection_history = session.scalars(
            select(TransferProposalAudit).where(
                TransferProposalAudit.proposal_id == reject_id
            )
        ).all()
    assert [event.new_status for event in approval_history] == [
        "pending_review",
        "approved",
    ]
    assert [event.new_status for event in rejection_history] == [
        "pending_review",
        "rejected",
    ]
    assert approval_history[-1].operator_identifier == "operator-01"
    assert rejection_history[-1].operator_identifier == "supervisor-01"
    assert _operational_snapshot(engine, report.dataset_id) == before


def test_local_tokens_map_to_server_identities_and_roles(engine):
    client = TestClient(create_app(engine))
    operator = client.get(
        "/api/v1/transfers/operator",
        headers=_auth_headers(),
    )
    supervisor = client.get(
        "/api/v1/transfers/operator",
        headers=_auth_headers(_SUPERVISOR_TOKEN),
    )

    assert operator.status_code == 200
    assert operator.json() == {
        "operator_identifier": "operator-01",
        "role": "reviewer",
    }
    assert supervisor.status_code == 200
    assert supervisor.json() == {
        "operator_identifier": "supervisor-01",
        "role": "supervisor",
    }
    assert _OPERATOR_TOKEN not in operator.text
    assert _SUPERVISOR_TOKEN not in supervisor.text


def test_proposal_writes_reject_missing_invalid_and_client_supplied_identity(
    engine,
):
    report = _generated(engine)
    client = TestClient(create_app(engine))
    generation_url = "/api/v1/transfers/proposals/generate"

    missing_token = client.post(generation_url, json={"dataset_id": report.dataset_id})
    invalid_token = client.post(
        generation_url,
        json={"dataset_id": report.dataset_id},
        headers=_auth_headers("invalid-token"),
    )
    client_identity = client.post(
        generation_url,
        json={
            "dataset_id": report.dataset_id,
            "operator_identifier": "supervisor-01",
            "role": "supervisor",
        },
        headers=_auth_headers(),
    )

    assert missing_token.status_code == 401
    assert invalid_token.status_code == 401
    assert client_identity.status_code == 422

    generated = _generate(client, report.dataset_id)
    proposal_id = generated.json()["proposals"][0]["proposal_id"]
    missing_review_token = client.post(
        f"/api/v1/transfers/proposals/{proposal_id}/approve",
        json={"reason": "Evidence reviewed"},
    )
    client_review_identity = client.post(
        f"/api/v1/transfers/proposals/{proposal_id}/approve",
        json={
            "operator_identifier": "supervisor-01",
            "role": "supervisor",
            "reason": "Evidence reviewed",
        },
        headers=_auth_headers(),
    )

    assert missing_review_token.status_code == 401
    assert client_review_identity.status_code == 422
    with Session(engine) as session:
        proposal = session.get(TransferProposal, proposal_id)
        history = session.scalars(
            select(TransferProposalAudit).where(
                TransferProposalAudit.proposal_id == proposal_id
            )
        ).all()
    assert proposal is not None
    assert proposal.status == "pending_review"
    assert [event.new_status for event in history] == ["pending_review"]


def test_proposal_writes_fail_closed_when_local_auth_is_not_configured(
    engine,
    monkeypatch,
):
    report = _generated(engine)
    monkeypatch.delenv("MEDINEXUS_OPERATOR_01_TOKEN")
    client = TestClient(create_app(engine))

    response = client.post(
        "/api/v1/transfers/proposals/generate",
        json={"dataset_id": report.dataset_id},
        headers=_auth_headers(),
    )

    assert response.status_code == 503
    assert "token" not in response.text.lower()


def test_local_auth_rejects_reused_or_weak_server_tokens(engine, monkeypatch):
    monkeypatch.setenv("MEDINEXUS_SUPERVISOR_01_TOKEN", _OPERATOR_TOKEN)
    client = TestClient(create_app(engine))

    response = client.get(
        "/api/v1/transfers/operator",
        headers=_auth_headers(),
    )
    assert response.status_code == 503

    monkeypatch.setenv("MEDINEXUS_OPERATOR_01_TOKEN", "short")
    monkeypatch.setenv("MEDINEXUS_SUPERVISOR_01_TOKEN", _SUPERVISOR_TOKEN)
    weak_token = client.get(
        "/api/v1/transfers/operator",
        headers=_auth_headers("short"),
    )
    assert weak_token.status_code == 503


def test_changed_source_snapshot_stales_proposal_and_records_blocked_review(engine):
    report = _generated(engine)
    client = TestClient(create_app(engine))
    generated = _generate(client, report.dataset_id)
    proposal = generated.json()["proposals"][0]
    batch_id = proposal["recommendation"]["source_batch_id"]

    with Session(engine) as session:
        batch = session.get(InventoryBatch, batch_id)
        assert batch is not None
        batch.quantity_on_hand += 1
        session.commit()

    blocked = client.post(
        f"/api/v1/transfers/proposals/{proposal['proposal_id']}/approve",
        json={"reason": "Recheck current stock"},
        headers=_auth_headers(),
    )
    assert blocked.status_code == 409
    assert "stale" in blocked.json()["detail"].lower()

    detail = client.get(
        f"/api/v1/transfers/proposals/{proposal['proposal_id']}",
        headers=_auth_headers(),
    ).json()
    audit = client.get(
        f"/api/v1/transfers/proposals/{proposal['proposal_id']}/audit",
        headers=_auth_headers(),
    ).json()
    assert detail["proposal"]["status"] == "stale"
    assert [event["new_status"] for event in audit["history"]] == [
        "pending_review",
        "stale",
    ]
    assert audit["history"][-1]["operator_identifier"] == "operator-01"


def test_review_validation_and_audit_history_are_read_only(engine):
    report = _generated(engine)
    client = TestClient(create_app(engine))
    arbitrary_quantity = client.post(
        "/api/v1/transfers/proposals/generate",
        json={
            "dataset_id": report.dataset_id,
            "quantity": 1,
        },
        headers=_auth_headers(),
    )
    generated = _generate(client, report.dataset_id)
    proposal_id = generated.json()["proposals"][0]["proposal_id"]
    missing_reason = client.post(
        f"/api/v1/transfers/proposals/{proposal_id}/approve",
        json={"reason": "  "},
        headers=_auth_headers(),
    )
    invalid_id = client.get(
        "/api/v1/transfers/proposals/not-a-uuid",
        headers=_auth_headers(),
    )
    unknown_id = client.get(
        "/api/v1/transfers/proposals/00000000-0000-0000-0000-000000000001",
        headers=_auth_headers(),
    )
    history_url = f"/api/v1/transfers/proposals/{proposal_id}/audit"
    assert arbitrary_quantity.status_code == 422
    assert missing_reason.status_code == 422
    assert invalid_id.status_code == 422
    assert unknown_id.status_code == 404
    assert client.put(history_url, json={}).status_code == 405
    assert client.delete(history_url).status_code == 405


def test_generation_failure_rolls_back_run_proposals_and_audit(engine, monkeypatch):
    from app.services import transfer_approval

    report = _generated(engine)
    with Session(engine) as session:
        optimizer_response = get_transfer_optimization(session, report.dataset_id)
    bad_transfer = optimizer_response.selected_transfers[0].model_copy(
        update={"source_batch_id": "missing-source-batch"}
    )
    bad_result = optimizer_response.model_copy(
        update={"selected_transfers": [bad_transfer]}
    )
    monkeypatch.setattr(
        transfer_approval,
        "get_transfer_optimization",
        lambda *_args, **_kwargs: bad_result,
    )

    client = TestClient(create_app(engine))
    response = client.post(
        "/api/v1/transfers/proposals/generate",
        json={"dataset_id": report.dataset_id},
        headers=_auth_headers(),
    )
    assert response.status_code == 409
    with Session(engine) as session:
        assert session.scalars(select(TransferProposalRun)).all() == []
        assert session.scalars(select(TransferProposal)).all() == []
        assert session.scalars(select(TransferProposalAudit)).all() == []


def test_review_failure_rolls_back_status_and_audit(engine, monkeypatch):
    from app.services import transfer_approval

    report = _generated(engine)
    client = TestClient(create_app(engine))
    generated = _generate(client, report.dataset_id)
    proposal_id = generated.json()["proposals"][0]["proposal_id"]

    def fail_audit_insert(**_kwargs):
        raise RuntimeError("simulated audit persistence failure")

    monkeypatch.setattr(transfer_approval, "_add_audit", fail_audit_insert)
    with Session(engine) as session:
        with pytest.raises(RuntimeError, match="simulated audit persistence failure"):
            transfer_approval.review_transfer_proposal(
                session,
                proposal_id,
                TransferProposalReviewRequest(reason="Reviewed evidence"),
                TransferProposalStatus.APPROVED,
                "operator-01",
            )

    with Session(engine) as session:
        proposal = session.get(TransferProposal, proposal_id)
        history = session.scalars(
            select(TransferProposalAudit).where(
                TransferProposalAudit.proposal_id == proposal_id
            )
        ).all()
    assert proposal is not None
    assert proposal.status == "pending_review"
    assert [event.new_status for event in history] == ["pending_review"]

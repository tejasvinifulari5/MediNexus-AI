from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    DailyConsumption,
    DatasetMetadata,
    Facility,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    Supplier,
    SupplierMedicine,
    TransferProposal,
    TransferProposalAudit,
    TransferProposalRun,
    TransportRoute,
)
from app.schemas.supply_intelligence import (
    OptimizationTransfer,
    TransferOptimizationResponse,
)
from app.schemas.transfer_approval import (
    TransferProposalAuditRecord,
    TransferProposalAuditResponse,
    TransferProposalDetailResponse,
    TransferProposalGenerationResponse,
    TransferProposalListResponse,
    TransferProposalRecord,
    TransferProposalReviewRequest,
    TransferProposalRunRecord,
    TransferProposalStatus,
)
from app.services.global_resource_optimizer import get_transfer_optimization


class TransferWorkflowConflict(ValueError):
    pass


_OPTIMIZER_SOURCE_MODELS = (
    DatasetMetadata,
    Facility,
    Medicine,
    Supplier,
    SupplierMedicine,
    DailyConsumption,
    InventoryBatch,
    PurchaseOrder,
    TransportRoute,
)


def _iso_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _json_value(value: object) -> object:
    return value.isoformat() if isinstance(value, (date, datetime)) else value


def compute_optimizer_source_hash(session: Session, dataset_id: str) -> str | None:
    if session.get(DatasetMetadata, dataset_id) is None:
        return None

    digest = hashlib.sha256(b"medinexus-transfer-optimizer-inputs-v1")
    for model in _OPTIMIZER_SOURCE_MODELS:
        digest.update(model.__tablename__.encode("utf-8"))
        statement = (
            select(model)
            .where(model.dataset_id == dataset_id)
            .order_by(*model.__table__.primary_key.columns)
        )
        for record in session.scalars(statement):
            values = {
                column.key: _json_value(getattr(record, column.key))
                for column in model.__table__.columns
            }
            digest.update(
                json.dumps(
                    values,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
            )
            digest.update(b"\n")
    return digest.hexdigest()


def _optimizer_response_json(
    response: TransferOptimizationResponse,
) -> tuple[str, str]:
    serialized = json.dumps(
        response.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    )
    return serialized, hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _recommendation_key(recommendation: OptimizationTransfer) -> tuple[str, str]:
    serialized = json.dumps(
        recommendation.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    )
    return serialized, hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _run_record(run: TransferProposalRun) -> TransferProposalRunRecord:
    return TransferProposalRunRecord(
        optimizer_run_id=run.id,
        dataset_id=run.dataset_id,
        source_snapshot_hash=run.source_snapshot_hash,
        optimizer_result_hash=run.optimizer_result_hash,
        solver_status=run.solver_status,
        is_synthetic=run.is_synthetic,
        generated_by=run.generated_by,
        generated_at=_iso_timestamp(run.generated_at),
        optimizer_response=TransferOptimizationResponse.model_validate_json(
            run.optimizer_response_json
        ),
    )


def _proposal_record(proposal: TransferProposal) -> TransferProposalRecord:
    return TransferProposalRecord(
        proposal_id=proposal.id,
        dataset_id=proposal.dataset_id,
        optimizer_run_id=proposal.optimizer_run_id,
        source_snapshot_hash=proposal.source_snapshot_hash,
        status=TransferProposalStatus(proposal.status),
        recommendation=OptimizationTransfer.model_validate_json(
            proposal.recommendation_json
        ),
        batch_expiry_date=proposal.batch_expiry_date,
        generated_by=proposal.generated_by,
        generated_at=_iso_timestamp(proposal.generated_at),
    )


def _audit_record(audit: TransferProposalAudit) -> TransferProposalAuditRecord:
    return TransferProposalAuditRecord(
        audit_id=audit.id,
        dataset_id=audit.dataset_id,
        proposal_id=audit.proposal_id,
        optimizer_run_id=audit.optimizer_run_id,
        previous_status=(
            TransferProposalStatus(audit.previous_status)
            if audit.previous_status is not None
            else None
        ),
        new_status=TransferProposalStatus(audit.new_status),
        operator_identifier=audit.operator_identifier,
        recorded_at=_iso_timestamp(audit.recorded_at),
        reason=audit.reason,
    )


def _proposal_list(
    session: Session,
    dataset_id: str,
    status: TransferProposalStatus | None = None,
) -> list[TransferProposalRecord]:
    statement = select(TransferProposal).where(
        TransferProposal.dataset_id == dataset_id
    )
    if status is not None:
        statement = statement.where(TransferProposal.status == status.value)
    statement = statement.order_by(
        TransferProposal.generated_at.desc(), TransferProposal.id
    )
    return [_proposal_record(item) for item in session.scalars(statement)]


def _proposal_detail(
    session: Session,
    proposal: TransferProposal,
) -> TransferProposalDetailResponse:
    run = _require_synthetic_proposal(session, proposal)
    return TransferProposalDetailResponse(
        proposal=_proposal_record(proposal),
        optimizer_run=_run_record(run),
    )


def _require_synthetic_dataset(
    session: Session,
    dataset_id: str,
) -> DatasetMetadata:
    metadata = session.get(DatasetMetadata, dataset_id)
    if metadata is None or not metadata.is_synthetic:
        raise LookupError(f"Unknown dataset ID: {dataset_id}")
    return metadata


def _add_audit(
    *,
    proposal: TransferProposal,
    previous_status: str | None,
    new_status: str,
    operator_identifier: str,
    reason: str,
) -> TransferProposalAudit:
    return TransferProposalAudit(
        id=str(uuid4()),
        dataset_id=proposal.dataset_id,
        proposal_id=proposal.id,
        optimizer_run_id=proposal.optimizer_run_id,
        previous_status=previous_status,
        new_status=new_status,
        operator_identifier=operator_identifier,
        recorded_at=datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        reason=reason,
    )


def generate_transfer_proposals(
    session: Session,
    dataset_id: str,
    operator_identifier: str,
) -> TransferProposalGenerationResponse:
    try:
        _require_synthetic_dataset(session, dataset_id)
        source_hash_before = compute_optimizer_source_hash(session, dataset_id)
        if source_hash_before is None:
            raise LookupError(f"Unknown dataset ID: {dataset_id}")

        optimizer_response = get_transfer_optimization(session, dataset_id)
        source_hash_after = compute_optimizer_source_hash(session, dataset_id)
        if source_hash_after != source_hash_before:
            raise TransferWorkflowConflict(
                "The dataset changed while the optimizer was running; retry proposal generation."
            )
        if optimizer_response.solver_status not in {
            "optimal",
            "no_eligible_candidates",
        }:
            raise TransferWorkflowConflict(
                "The optimizer did not produce a valid plan: "
                f"{optimizer_response.solver_status} — {optimizer_response.solver_message}"
            )

        response_json, result_hash = _optimizer_response_json(optimizer_response)
        run_id = hashlib.sha256(
            f"{dataset_id}:{source_hash_before}:{result_hash}".encode("utf-8")
        ).hexdigest()
        existing_run = session.get(TransferProposalRun, run_id)
        if existing_run is not None:
            return TransferProposalGenerationResponse(
                dataset_id=dataset_id,
                is_synthetic=existing_run.is_synthetic,
                optimizer_run=_run_record(existing_run),
                proposals=_proposal_list(session, dataset_id),
                already_generated=True,
            )

        generated_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        run = TransferProposalRun(
            id=run_id,
            dataset_id=dataset_id,
            source_snapshot_hash=source_hash_before,
            optimizer_result_hash=result_hash,
            solver_status=optimizer_response.solver_status,
            is_synthetic=optimizer_response.is_synthetic,
            optimizer_response_json=response_json,
            generated_by=operator_identifier,
            generated_at=generated_at,
        )
        session.add(run)

        prior_pending = session.scalars(
            select(TransferProposal).where(
                TransferProposal.dataset_id == dataset_id,
                TransferProposal.status == TransferProposalStatus.PENDING_REVIEW.value,
            )
        ).all()
        for old_proposal in prior_pending:
            if old_proposal.optimizer_run_id == run_id:
                continue
            old_status = old_proposal.status
            new_status = (
                TransferProposalStatus.STALE.value
                if old_proposal.source_snapshot_hash != source_hash_before
                else TransferProposalStatus.SUPERSEDED.value
            )
            old_proposal.status = new_status
            session.add(_add_audit(
                proposal=old_proposal,
                previous_status=old_status,
                new_status=new_status,
                operator_identifier=operator_identifier,
                reason=(
                    "A newer optimizer run replaced this pending recommendation. "
                    + (
                        "The source dataset snapshot changed."
                        if new_status == TransferProposalStatus.STALE.value
                        else "The source snapshot matches, but the optimizer result changed."
                    )
                ),
            ))

        batch_ids = {
            item.source_batch_id for item in optimizer_response.selected_transfers
        }
        batches = {
            batch.id: batch
            for batch in session.scalars(
                select(InventoryBatch).where(
                    InventoryBatch.dataset_id == dataset_id,
                    InventoryBatch.id.in_(batch_ids),
                )
            )
        } if batch_ids else {}

        for recommendation in optimizer_response.selected_transfers:
            batch = batches.get(recommendation.source_batch_id)
            if (
                batch is None
                or batch.facility_id != recommendation.donor_facility_id
                or batch.medicine_id != recommendation.medicine_id
            ):
                raise TransferWorkflowConflict(
                    "The optimizer selected a batch that no longer matches the dataset; "
                    "no proposals were saved."
                )
            recommendation_json, recommendation_key = _recommendation_key(
                recommendation
            )
            proposal = TransferProposal(
                id=str(uuid4()),
                dataset_id=dataset_id,
                optimizer_run_id=run_id,
                recommendation_key=recommendation_key,
                source_snapshot_hash=source_hash_before,
                recommendation_json=recommendation_json,
                batch_expiry_date=batch.expires_on,
                status=TransferProposalStatus.PENDING_REVIEW.value,
                generated_by=operator_identifier,
                generated_at=generated_at,
            )
            session.add(proposal)
            session.flush()
            session.add(_add_audit(
                proposal=proposal,
                previous_status=None,
                new_status=TransferProposalStatus.PENDING_REVIEW.value,
                operator_identifier=operator_identifier,
                reason=f"Generated from selected transfer in optimizer run {run_id}.",
            ))

        session.commit()
        return TransferProposalGenerationResponse(
            dataset_id=dataset_id,
            is_synthetic=run.is_synthetic,
            optimizer_run=_run_record(run),
            proposals=_proposal_list(session, dataset_id),
            already_generated=False,
        )
    except IntegrityError:
        session.rollback()
        existing_run = (
            session.get(TransferProposalRun, run_id)
            if "run_id" in locals()
            else None
        )
        if existing_run is not None:
            return TransferProposalGenerationResponse(
                dataset_id=dataset_id,
                is_synthetic=existing_run.is_synthetic,
                optimizer_run=_run_record(existing_run),
                proposals=_proposal_list(session, dataset_id),
                already_generated=True,
            )
        raise TransferWorkflowConflict(
            "Proposal generation conflicted with another request; retry."
        ) from None
    except Exception:
        session.rollback()
        raise


def list_transfer_proposals(
    session: Session,
    dataset_id: str,
    status: TransferProposalStatus | None = None,
) -> TransferProposalListResponse:
    metadata = _require_synthetic_dataset(session, dataset_id)
    return TransferProposalListResponse(
        dataset_id=dataset_id,
        is_synthetic=metadata.is_synthetic,
        proposals=_proposal_list(session, dataset_id, status),
    )


def get_transfer_proposal(
    session: Session,
    proposal_id: str,
) -> TransferProposalDetailResponse:
    proposal = session.get(TransferProposal, proposal_id)
    if proposal is None:
        raise LookupError(f"Unknown transfer proposal ID: {proposal_id}")
    return _proposal_detail(session, proposal)


def get_transfer_proposal_audit(
    session: Session,
    proposal_id: str,
) -> TransferProposalAuditResponse:
    proposal = session.get(TransferProposal, proposal_id)
    if proposal is None:
        raise LookupError(f"Unknown transfer proposal ID: {proposal_id}")
    _require_synthetic_proposal(session, proposal)
    events = session.scalars(
        select(TransferProposalAudit)
        .where(TransferProposalAudit.proposal_id == proposal_id)
        .order_by(TransferProposalAudit.recorded_at, TransferProposalAudit.id)
    )
    return TransferProposalAuditResponse(
        proposal_id=proposal_id,
        dataset_id=proposal.dataset_id,
        history=[_audit_record(event) for event in events],
    )


def review_transfer_proposal(
    session: Session,
    proposal_id: str,
    request: TransferProposalReviewRequest,
    decision: TransferProposalStatus,
    operator_identifier: str,
) -> TransferProposalDetailResponse:
    if decision not in {
        TransferProposalStatus.APPROVED,
        TransferProposalStatus.REJECTED,
    }:
        raise ValueError(f"Unsupported transfer review decision: {decision.value}")

    try:
        proposal = session.get(TransferProposal, proposal_id)
        if proposal is None:
            raise LookupError(f"Unknown transfer proposal ID: {proposal_id}")
        _require_synthetic_proposal(session, proposal)
        if proposal.status != TransferProposalStatus.PENDING_REVIEW.value:
            raise TransferWorkflowConflict(
                f"Proposal cannot be reviewed from status '{proposal.status}'."
            )

        current_hash = compute_optimizer_source_hash(session, proposal.dataset_id)
        if current_hash != proposal.source_snapshot_hash:
            if not _transition_proposal_status(
                session,
                proposal_id,
                TransferProposalStatus.PENDING_REVIEW,
                TransferProposalStatus.STALE,
            ):
                raise TransferWorkflowConflict(
                    "The proposal status changed while it was being reviewed."
                )
            session.add(_add_audit(
                proposal=proposal,
                previous_status=TransferProposalStatus.PENDING_REVIEW.value,
                new_status=TransferProposalStatus.STALE.value,
                operator_identifier=operator_identifier,
                reason=(
                    "Review blocked because the supporting dataset snapshot changed or "
                    f"is no longer available. Operator note: {request.reason}"
                ),
            ))
            session.commit()
            raise TransferWorkflowConflict(
                "The supporting dataset changed; the proposal is now stale and cannot be reviewed."
            )

        if not _transition_proposal_status(
            session,
            proposal_id,
            TransferProposalStatus.PENDING_REVIEW,
            decision,
        ):
            raise TransferWorkflowConflict(
                "The proposal status changed while it was being reviewed."
            )
        confirmed_hash = compute_optimizer_source_hash(session, proposal.dataset_id)
        if confirmed_hash != proposal.source_snapshot_hash:
            if not _transition_proposal_status(
                session,
                proposal_id,
                decision,
                TransferProposalStatus.STALE,
            ):
                raise TransferWorkflowConflict(
                    "The proposal status changed while its source snapshot was rechecked."
                )
            session.add(_add_audit(
                proposal=proposal,
                previous_status=TransferProposalStatus.PENDING_REVIEW.value,
                new_status=TransferProposalStatus.STALE.value,
                operator_identifier=operator_identifier,
                reason=(
                    "Review blocked because the supporting dataset changed during the "
                    f"review request. Operator note: {request.reason}"
                ),
            ))
            session.commit()
            raise TransferWorkflowConflict(
                "The supporting dataset changed during review; the proposal is now stale."
            )

        session.add(_add_audit(
            proposal=proposal,
            previous_status=TransferProposalStatus.PENDING_REVIEW.value,
            new_status=decision.value,
            operator_identifier=operator_identifier,
            reason=request.reason,
        ))
        session.commit()
        return _proposal_detail(session, proposal)
    except Exception:
        session.rollback()
        raise


def _transition_proposal_status(
    session: Session,
    proposal_id: str,
    previous_status: TransferProposalStatus,
    new_status: TransferProposalStatus,
) -> bool:
    result = session.execute(
        update(TransferProposal)
        .where(
            TransferProposal.id == proposal_id,
            TransferProposal.status == previous_status.value,
        )
        .values(status=new_status.value)
        .execution_options(synchronize_session="fetch")
    )
    return result.rowcount == 1


def _require_synthetic_proposal(
    session: Session,
    proposal: TransferProposal,
) -> TransferProposalRun:
    _require_synthetic_dataset(session, proposal.dataset_id)
    run = session.get(TransferProposalRun, proposal.optimizer_run_id)
    if (
        run is None
        or not run.is_synthetic
        or run.dataset_id != proposal.dataset_id
    ):
        raise LookupError(f"Unknown transfer proposal ID: {proposal.id}")
    return run

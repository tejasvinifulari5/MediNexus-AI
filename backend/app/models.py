from __future__ import annotations

from datetime import date

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class DatasetMetadata(Base):
    __tablename__ = "dataset_metadata"

    dataset_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    random_seed: Mapped[int] = mapped_column(Integer, nullable=False)
    generator_version: Mapped[str] = mapped_column(String(32), nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    generated_at: Mapped[str] = mapped_column(String(40), nullable=False)
    facility_count: Mapped[int] = mapped_column(Integer, nullable=False)
    medicine_count: Mapped[int] = mapped_column(Integer, nullable=False)
    supplier_count: Mapped[int] = mapped_column(Integer, nullable=False)
    historical_days: Mapped[int] = mapped_column(Integer, nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        CheckConstraint("facility_count >= 2", name="ck_dataset_facilities"),
        CheckConstraint("medicine_count >= 1", name="ck_dataset_medicines"),
        CheckConstraint("supplier_count >= 1", name="ck_dataset_suppliers"),
        CheckConstraint("historical_days >= 3", name="ck_dataset_history"),
        CheckConstraint("is_synthetic = 1", name="ck_dataset_is_synthetic"),
    )


class Facility(Base):
    __tablename__ = "facilities"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    region: Mapped[str] = mapped_column(String(80), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_facility_dataset_id"),
        UniqueConstraint("dataset_id", "name", name="uq_facility_dataset_name"),
        CheckConstraint("is_synthetic = 1", name="ck_facility_is_synthetic"),
        Index("ix_facilities_dataset_active", "dataset_id", "is_active"),
    )


class Medicine(Base):
    __tablename__ = "medicines"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    strength: Mapped[str] = mapped_column(String(40), nullable=False)
    form: Mapped[str] = mapped_column(String(40), nullable=False)
    quantity_unit: Mapped[str] = mapped_column(String(32), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_medicine_dataset_id"),
        UniqueConstraint("dataset_id", "name", name="uq_medicine_dataset_name"),
        CheckConstraint("is_synthetic = 1", name="ck_medicine_is_synthetic"),
        Index("ix_medicines_dataset_name", "dataset_id", "name"),
    )


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_supplier_dataset_id"),
        UniqueConstraint("dataset_id", "name", name="uq_supplier_dataset_name"),
        CheckConstraint("is_synthetic = 1", name="ck_supplier_is_synthetic"),
    )


class SupplierMedicine(Base):
    __tablename__ = "supplier_medicine"

    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"),
        primary_key=True,
    )
    supplier_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    medicine_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    lead_time_days: Mapped[int] = mapped_column(Integer, nullable=False)
    minimum_order_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "supplier_id"],
            ["suppliers.dataset_id", "suppliers.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "medicine_id"],
            ["medicines.dataset_id", "medicines.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("lead_time_days >= 0", name="ck_supplier_medicine_lead_time"),
        CheckConstraint(
            "minimum_order_quantity >= 0", name="ck_supplier_medicine_minimum_order"
        ),
        CheckConstraint("is_synthetic = 1", name="ck_supplier_medicine_is_synthetic"),
        Index("ix_supplier_medicine_medicine", "dataset_id", "medicine_id"),
    )


class InventoryBatch(Base):
    __tablename__ = "inventory_batches"

    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"), nullable=False
    )
    facility_id: Mapped[str] = mapped_column(String(64), nullable=False)
    medicine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    supplier_id: Mapped[str] = mapped_column(String(64), nullable=False)
    purchase_order_id: Mapped[str | None] = mapped_column(
        ForeignKey("purchase_orders.id"), nullable=True
    )
    batch_code: Mapped[str] = mapped_column(String(100), nullable=False)
    received_on: Mapped[date] = mapped_column(Date, nullable=False)
    expires_on: Mapped[date] = mapped_column(Date, nullable=False)
    quantity_unit: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity_received: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_on_hand: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_reserved: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost: Mapped[float] = mapped_column(Float, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_batch_dataset_id"),
        UniqueConstraint(
            "dataset_id",
            "id",
            "facility_id",
            "medicine_id",
            name="uq_batch_dataset_id_facility_medicine",
        ),
        UniqueConstraint("dataset_id", "batch_code", name="uq_batch_dataset_code"),
        ForeignKeyConstraint(
            ["dataset_id", "facility_id"],
            ["facilities.dataset_id", "facilities.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "medicine_id"],
            ["medicines.dataset_id", "medicines.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "supplier_id", "medicine_id"],
            [
                "supplier_medicine.dataset_id",
                "supplier_medicine.supplier_id",
                "supplier_medicine.medicine_id",
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint("quantity_received > 0", name="ck_batch_received_positive"),
        CheckConstraint("quantity_on_hand >= 0", name="ck_batch_on_hand_nonnegative"),
        CheckConstraint("quantity_reserved >= 0", name="ck_batch_reserved_nonnegative"),
        CheckConstraint(
            "quantity_reserved <= quantity_on_hand", name="ck_batch_reserved_lte_on_hand"
        ),
        CheckConstraint("unit_cost >= 0", name="ck_batch_unit_cost_nonnegative"),
        CheckConstraint("expires_on >= received_on", name="ck_batch_expiry_after_receipt"),
        CheckConstraint("is_synthetic = 1", name="ck_batch_is_synthetic"),
        Index("ix_batches_facility_medicine", "dataset_id", "facility_id", "medicine_id"),
        Index("ix_batches_expiry", "dataset_id", "expires_on"),
        Index("ix_batches_purchase_order", "dataset_id", "purchase_order_id"),
    )


class DailyConsumption(Base):
    __tablename__ = "daily_consumption"

    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"),
        primary_key=True,
    )
    facility_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    medicine_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    consumption_date: Mapped[date] = mapped_column(Date, primary_key=True)
    quantity_unit: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity_requested: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_fulfilled: Mapped[int] = mapped_column(Integer, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "facility_id"],
            ["facilities.dataset_id", "facilities.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "medicine_id"],
            ["medicines.dataset_id", "medicines.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("quantity_requested >= 0", name="ck_consumption_requested_nonnegative"),
        CheckConstraint("quantity_fulfilled >= 0", name="ck_consumption_fulfilled_nonnegative"),
        CheckConstraint(
            "quantity_fulfilled <= quantity_requested",
            name="ck_consumption_fulfilled_lte_requested",
        ),
        CheckConstraint("is_synthetic = 1", name="ck_consumption_is_synthetic"),
        Index(
            "ix_consumption_facility_medicine_date",
            "dataset_id",
            "facility_id",
            "medicine_id",
            "consumption_date",
        ),
    )


class TransportRoute(Base):
    __tablename__ = "transport_routes"

    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"), nullable=False
    )
    origin_facility_id: Mapped[str] = mapped_column(String(64), nullable=False)
    destination_facility_id: Mapped[str] = mapped_column(String(64), nullable=False)
    travel_time_hours: Mapped[float] = mapped_column(Float, nullable=False)
    capacity_units: Mapped[int] = mapped_column(Integer, nullable=False)
    capacity_unit: Mapped[str] = mapped_column(String(48), nullable=False)
    cost_per_unit: Mapped[float] = mapped_column(Float, nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "dataset_id",
            "origin_facility_id",
            "destination_facility_id",
            name="uq_route_dataset_direction",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "origin_facility_id"],
            ["facilities.dataset_id", "facilities.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "destination_facility_id"],
            ["facilities.dataset_id", "facilities.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "origin_facility_id != destination_facility_id", name="ck_route_distinct_facilities"
        ),
        CheckConstraint("travel_time_hours >= 0", name="ck_route_travel_nonnegative"),
        CheckConstraint("capacity_units >= 0", name="ck_route_capacity_nonnegative"),
        CheckConstraint("cost_per_unit >= 0", name="ck_route_cost_nonnegative"),
        CheckConstraint("is_synthetic = 1", name="ck_route_is_synthetic"),
        Index("ix_routes_origin", "dataset_id", "origin_facility_id"),
    )


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"), nullable=False
    )
    facility_id: Mapped[str] = mapped_column(String(64), nullable=False)
    supplier_id: Mapped[str] = mapped_column(String(64), nullable=False)
    medicine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    quantity_unit: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity_ordered: Mapped[int] = mapped_column(Integer, nullable=False)
    ordered_on: Mapped[date] = mapped_column(Date, nullable=False)
    expected_on: Mapped[date] = mapped_column(Date, nullable=False)
    received_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "facility_id"],
            ["facilities.dataset_id", "facilities.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "supplier_id", "medicine_id"],
            [
                "supplier_medicine.dataset_id",
                "supplier_medicine.supplier_id",
                "supplier_medicine.medicine_id",
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint("quantity_ordered > 0", name="ck_order_quantity_positive"),
        CheckConstraint(
            "expected_on >= ordered_on", name="ck_order_expected_after_ordered"
        ),
        CheckConstraint(
            "status IN ('open', 'received', 'cancelled')", name="ck_order_status"
        ),
        CheckConstraint(
            "(status = 'received' AND received_on IS NOT NULL) OR "
            "(status != 'received' AND received_on IS NULL)",
            name="ck_order_received_date_matches_status",
        ),
        CheckConstraint("is_synthetic = 1", name="ck_order_is_synthetic"),
        Index("ix_purchase_orders_facility_status", "dataset_id", "facility_id", "status"),
    )


class InventoryMovement(Base):
    __tablename__ = "inventory_movements"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"), nullable=False
    )
    batch_id: Mapped[str] = mapped_column(String(96), nullable=False)
    facility_id: Mapped[str] = mapped_column(String(64), nullable=False)
    medicine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    movement_date: Mapped[date] = mapped_column(Date, nullable=False)
    movement_type: Mapped[str] = mapped_column(String(16), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_unit: Mapped[str] = mapped_column(String(32), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "batch_id", "facility_id", "medicine_id"],
            [
                "inventory_batches.dataset_id",
                "inventory_batches.id",
                "inventory_batches.facility_id",
                "inventory_batches.medicine_id",
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "movement_type IN ('opening', 'receipt', 'issue', 'expiry')",
            name="ck_movement_type",
        ),
        CheckConstraint("quantity > 0", name="ck_movement_quantity_positive"),
        CheckConstraint("is_synthetic = 1", name="ck_movement_is_synthetic"),
        Index("ix_movements_batch_date", "dataset_id", "batch_id", "movement_date"),
        Index("ix_movements_facility_date", "dataset_id", "facility_id", "movement_date"),
    )


class DatasetReservationHistory(Base):
    __tablename__ = "dataset_reservation_history"

    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"),
        primary_key=True,
    )
    complete_from_date: Mapped[date] = mapped_column(Date, nullable=False)
    complete_through_date: Mapped[date] = mapped_column(Date, nullable=False)
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    recorded_at: Mapped[str] = mapped_column(String(40), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "complete_through_date >= complete_from_date",
            name="ck_reservation_history_dates",
        ),
        CheckConstraint(
            "length(trim(policy_version)) > 0",
            name="ck_reservation_history_policy",
        ),
        CheckConstraint("is_synthetic = 1", name="ck_reservation_history_synthetic"),
    )


class DatasetKnowledgeHistory(Base):
    __tablename__ = "dataset_knowledge_history"

    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"),
        primary_key=True,
    )
    complete_from_date: Mapped[date] = mapped_column(Date, nullable=False)
    complete_through_date: Mapped[date] = mapped_column(Date, nullable=False)
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    recorded_at: Mapped[str] = mapped_column(String(40), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "complete_through_date >= complete_from_date",
            name="ck_knowledge_history_dates",
        ),
        CheckConstraint(
            "length(trim(policy_version)) > 0",
            name="ck_knowledge_history_policy",
        ),
        CheckConstraint("is_synthetic = 1", name="ck_knowledge_history_synthetic"),
    )


class DatasetKnowledgeEvent(Base):
    __tablename__ = "dataset_knowledge_events"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id"), nullable=False
    )
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(200), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    effective_at: Mapped[str] = mapped_column(String(40), nullable=False)
    recorded_at: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "dataset_id",
            "entity_type",
            "entity_id",
            "entity_sequence",
            name="uq_knowledge_event_entity_sequence",
        ),
        UniqueConstraint(
            "dataset_id",
            "idempotency_key",
            name="uq_knowledge_event_idempotency",
        ),
        CheckConstraint(
            "entity_type IN ('facility', 'medicine', 'supplier', 'route', "
            "'batch', 'movement', 'demand', 'purchase_order')",
            name="ck_knowledge_event_entity_type",
        ),
        CheckConstraint(
            "length(trim(entity_id)) > 0",
            name="ck_knowledge_event_entity_id",
        ),
        CheckConstraint(
            "length(trim(event_type)) > 0",
            name="ck_knowledge_event_type",
        ),
        CheckConstraint(
            "length(trim(effective_at)) > 0 AND length(trim(recorded_at)) > 0",
            name="ck_knowledge_event_timestamps",
        ),
        CheckConstraint(
            "entity_sequence > 0",
            name="ck_knowledge_event_sequence",
        ),
        CheckConstraint(
            "length(trim(idempotency_key)) > 0",
            name="ck_knowledge_event_idempotency",
        ),
        CheckConstraint(
            "length(trim(payload_json)) > 0",
            name="ck_knowledge_event_payload",
        ),
        CheckConstraint("is_synthetic = 1", name="ck_knowledge_event_synthetic"),
        Index(
            "ix_knowledge_events_entity_time",
            "dataset_id",
            "entity_type",
            "entity_id",
            "effective_at",
            "entity_sequence",
        ),
        Index(
            "ix_knowledge_events_recorded_time",
            "dataset_id",
            "recorded_at",
        ),
    )


class InventoryReservationEvent(Base):
    __tablename__ = "inventory_reservation_events"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(40), nullable=False)
    batch_id: Mapped[str] = mapped_column(String(96), nullable=False)
    facility_id: Mapped[str] = mapped_column(String(64), nullable=False)
    medicine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reservation_id: Mapped[str] = mapped_column(String(120), nullable=False)
    event_type: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_at: Mapped[str] = mapped_column(String(40), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[str] = mapped_column(String(40), nullable=False)
    batch_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "batch_id", "facility_id", "medicine_id"],
            [
                "inventory_batches.dataset_id",
                "inventory_batches.id",
                "inventory_batches.facility_id",
                "inventory_batches.medicine_id",
            ],
        ),
        UniqueConstraint(
            "dataset_id",
            "batch_id",
            "batch_sequence",
            name="uq_reservation_event_batch_sequence",
        ),
        UniqueConstraint(
            "dataset_id",
            "idempotency_key",
            name="uq_reservation_event_idempotency",
        ),
        CheckConstraint(
            "event_type IN ('reserve', 'release')",
            name="ck_reservation_event_type",
        ),
        CheckConstraint("quantity > 0", name="ck_reservation_event_quantity"),
        CheckConstraint("batch_sequence > 0", name="ck_reservation_event_sequence"),
        CheckConstraint(
            "length(trim(reservation_id)) > 0",
            name="ck_reservation_event_reservation_id",
        ),
        CheckConstraint(
            "length(trim(idempotency_key)) > 0",
            name="ck_reservation_event_idempotency",
        ),
        CheckConstraint(
            "reason IN ('operator', 'fulfilled', 'cancelled', 'expired', "
            "'synthetic_generation')",
            name="ck_reservation_event_reason",
        ),
        CheckConstraint("is_synthetic = 1", name="ck_reservation_event_synthetic"),
        Index(
            "ix_reservation_events_batch_effective",
            "dataset_id",
            "batch_id",
            "effective_at",
            "batch_sequence",
        ),
        Index(
            "ix_reservation_events_reservation_effective",
            "dataset_id",
            "reservation_id",
            "effective_at",
            "batch_sequence",
        ),
    )


class CrisisLabRun(Base):
    __tablename__ = "crisis_lab_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"),
        nullable=False,
    )
    request_json: Mapped[str] = mapped_column(Text, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset_metadata.dataset_id", ondelete="CASCADE"),
        nullable=False,
    )
    dataset_seed: Mapped[int] = mapped_column(Integer, nullable=False)
    generator_version: Mapped[str] = mapped_column(String(32), nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    configuration_json: Mapped[str] = mapped_column(Text, nullable=False)
    result_json: Mapped[str] = mapped_column(Text, nullable=False)
    executed_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        Index("ix_evaluation_runs_dataset_executed", "dataset_id", "executed_at"),
    )


class TransferProposalRun(Base):
    __tablename__ = "transfer_proposal_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(40), nullable=False)
    source_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    optimizer_result_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    solver_status: Mapped[str] = mapped_column(String(32), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)
    optimizer_response_json: Mapped[str] = mapped_column(Text, nullable=False)
    generated_by: Mapped[str] = mapped_column(String(128), nullable=False)
    generated_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_proposal_run_dataset_id"),
        CheckConstraint(
            "solver_status IN ('optimal', 'no_eligible_candidates')",
            name="ck_proposal_run_solver_status",
        ),
        CheckConstraint("is_synthetic = 1", name="ck_proposal_run_is_synthetic"),
        Index("ix_proposal_runs_dataset_generated", "dataset_id", "generated_at"),
    )


class TransferProposal(Base):
    __tablename__ = "transfer_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(40), nullable=False)
    optimizer_run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    recommendation_key: Mapped[str] = mapped_column(String(64), nullable=False)
    source_snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    recommendation_json: Mapped[str] = mapped_column(Text, nullable=False)
    batch_expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    generated_by: Mapped[str] = mapped_column(String(128), nullable=False)
    generated_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        UniqueConstraint("dataset_id", "id", name="uq_transfer_proposal_dataset_id"),
        UniqueConstraint(
            "optimizer_run_id",
            "recommendation_key",
            name="uq_transfer_proposal_run_recommendation",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "optimizer_run_id"],
            ["transfer_proposal_runs.dataset_id", "transfer_proposal_runs.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('pending_review', 'approved', 'rejected', 'stale', 'superseded')",
            name="ck_transfer_proposal_status",
        ),
        Index("ix_transfer_proposals_dataset_status", "dataset_id", "status"),
        Index("ix_transfer_proposals_optimizer_run", "optimizer_run_id"),
    )


class TransferProposalAudit(Base):
    __tablename__ = "transfer_proposal_audits"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(40), nullable=False)
    proposal_id: Mapped[str] = mapped_column(String(36), nullable=False)
    optimizer_run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    new_status: Mapped[str] = mapped_column(String(20), nullable=False)
    operator_identifier: Mapped[str] = mapped_column(String(128), nullable=False)
    recorded_at: Mapped[str] = mapped_column(String(40), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "proposal_id"],
            ["transfer_proposals.dataset_id", "transfer_proposals.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "proposal_id",
            "new_status",
            name="uq_transfer_proposal_audit_status",
        ),
        CheckConstraint(
            "new_status IN ('pending_review', 'approved', 'rejected', 'stale', 'superseded')",
            name="ck_transfer_proposal_audit_new_status",
        ),
        CheckConstraint(
            "previous_status IS NULL OR previous_status IN "
            "('pending_review', 'approved', 'rejected', 'stale', 'superseded')",
            name="ck_transfer_proposal_audit_previous_status",
        ),
        CheckConstraint(
            "length(trim(operator_identifier)) > 0",
            name="ck_transfer_proposal_audit_operator",
        ),
        Index("ix_transfer_proposal_audits_proposal_time", "proposal_id", "recorded_at"),
    )

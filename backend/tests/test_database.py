from types import SimpleNamespace

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import GeneratorConfig
from app.database import create_database_engine, create_schema
from app.models import DatasetKnowledgeEvent, DatasetMetadata, Facility
from app.services.synthetic_data_generator import generate_dataset


def test_database_schema_creates_all_required_tables(engine):
    table_names = set(inspect(engine).get_table_names())
    assert {
        "facilities",
        "medicines",
        "suppliers",
        "supplier_medicine",
        "inventory_batches",
        "daily_consumption",
        "transport_routes",
        "purchase_orders",
        "inventory_movements",
        "inventory_reservation_events",
        "dataset_reservation_history",
        "dataset_knowledge_history",
        "dataset_knowledge_events",
        "dataset_metadata",
        "evaluation_runs",
    }.issubset(table_names)


def test_schema_migrates_legacy_batch_table_to_link_purchase_orders(tmp_path):
    database_path = tmp_path / "legacy_medinexus.db"
    legacy_engine = create_database_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        with legacy_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE inventory_batches ("
                "id VARCHAR(96) PRIMARY KEY, "
                "dataset_id VARCHAR(40) NOT NULL, "
                "facility_id VARCHAR(64) NOT NULL, "
                "medicine_id VARCHAR(64) NOT NULL, "
                "supplier_id VARCHAR(64) NOT NULL, "
                "batch_code VARCHAR(100) NOT NULL, "
                "received_on DATE NOT NULL, "
                "expires_on DATE NOT NULL, "
                "quantity_unit VARCHAR(32) NOT NULL, "
                "quantity_received INTEGER NOT NULL, "
                "quantity_on_hand INTEGER NOT NULL, "
                "quantity_reserved INTEGER NOT NULL, "
                "unit_cost FLOAT NOT NULL, "
                "is_synthetic BOOLEAN NOT NULL)"
            )
        create_schema(legacy_engine)
        columns = {
            column["name"]
            for column in inspect(legacy_engine).get_columns("inventory_batches")
        }
        foreign_keys = inspect(legacy_engine).get_foreign_keys("inventory_batches")
        assert "purchase_order_id" in columns
        assert any(
            foreign_key["referred_table"] == "purchase_orders"
            for foreign_key in foreign_keys
        )
        with legacy_engine.connect() as connection:
            triggers = {
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='trigger' "
                    "AND tbl_name='inventory_reservation_events'"
                )
            }
            knowledge_triggers = {
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='trigger' "
                    "AND tbl_name='dataset_knowledge_events'"
                )
            }
        assert {
            "trg_inventory_reservation_events_no_update",
            "trg_inventory_reservation_events_no_delete",
            "trg_inventory_reservation_events_no_replace",
            "trg_inventory_reservation_events_reservation_batch",
        }.issubset(triggers)
        assert {
            "trg_dataset_knowledge_events_no_update",
            "trg_dataset_knowledge_events_no_delete",
            "trg_dataset_knowledge_events_no_replace",
        }.issubset(knowledge_triggers)
    finally:
        legacy_engine.dispose()


def test_sqlite_foreign_key_enforcement_is_enabled(engine):
    with engine.connect() as connection:
        assert connection.scalar(text("PRAGMA foreign_keys")) == 1
        assert connection.scalar(text("PRAGMA recursive_triggers")) == 1


def test_schema_installs_ledger_triggers_idempotently(engine):
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "DROP TRIGGER trg_inventory_reservation_events_no_update"
        )
        connection.exec_driver_sql(
            "DROP TRIGGER trg_inventory_reservation_events_no_delete"
        )
        connection.exec_driver_sql(
            "DROP TRIGGER trg_inventory_reservation_events_no_replace"
        )
        connection.exec_driver_sql(
            "DROP TRIGGER trg_inventory_reservation_events_reservation_batch"
        )
        connection.exec_driver_sql(
            "DROP TRIGGER trg_dataset_knowledge_events_no_update"
        )
        connection.exec_driver_sql(
            "DROP TRIGGER trg_dataset_knowledge_events_no_delete"
        )
        connection.exec_driver_sql(
            "DROP TRIGGER trg_dataset_knowledge_events_no_replace"
        )

    create_schema(engine)
    create_schema(engine)

    with engine.connect() as connection:
        triggers = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master "
                "WHERE type='trigger' AND tbl_name='inventory_reservation_events'"
            )
        }
    assert {
        "trg_inventory_reservation_events_no_update",
        "trg_inventory_reservation_events_no_delete",
        "trg_inventory_reservation_events_no_replace",
        "trg_inventory_reservation_events_reservation_batch",
    }.issubset(triggers)
    with engine.connect() as connection:
        knowledge_triggers = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master "
                "WHERE type='trigger' AND tbl_name='dataset_knowledge_events'"
            )
        }
    assert {
        "trg_dataset_knowledge_events_no_update",
        "trg_dataset_knowledge_events_no_delete",
        "trg_dataset_knowledge_events_no_replace",
    }.issubset(knowledge_triggers)


def test_knowledge_events_reject_update_delete_and_replace(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(
            facility_count=2,
            medicine_count=2,
            supplier_count=1,
            historical_days=5,
        ),
    )
    with Session(engine) as session:
        event = session.scalars(
            select(DatasetKnowledgeEvent)
            .where(DatasetKnowledgeEvent.dataset_id == report.dataset_id)
            .order_by(DatasetKnowledgeEvent.id)
        ).first()
        assert event is not None
        event_id = event.id
        original_payload = event.payload_json

    with engine.begin() as connection:
        with pytest.raises(IntegrityError, match="append-only"):
            connection.execute(
                text(
                    "UPDATE dataset_knowledge_events "
                    "SET payload_json = '{}' WHERE id = :event_id"
                ),
                {"event_id": event_id},
            )
    with engine.begin() as connection:
        with pytest.raises(IntegrityError, match="append-only"):
            connection.execute(
                text("DELETE FROM dataset_knowledge_events WHERE id = :event_id"),
                {"event_id": event_id},
            )
    with engine.begin() as connection:
        with pytest.raises(IntegrityError, match="append-only"):
            connection.execute(
                text(
                    "INSERT OR REPLACE INTO dataset_knowledge_events "
                    "SELECT * FROM dataset_knowledge_events WHERE id = :event_id"
                ),
                {"event_id": event_id},
            )

    with Session(engine) as session:
        preserved = session.get(DatasetKnowledgeEvent, event_id)
        assert preserved is not None
        assert preserved.payload_json == original_payload


def test_schema_fails_closed_for_unsupported_dialects():
    unsupported_engine = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql")
    )
    with pytest.raises(RuntimeError, match="supported only on SQLite"):
        create_schema(unsupported_engine)


def test_database_rejects_facility_without_dataset(engine):
    with Session(engine) as session:
        session.add(
            Facility(
                id="orphan-facility",
                dataset_id="missing-dataset",
                name="Synthetic Orphan",
                region="Synthetic Region",
                is_active=True,
                is_synthetic=True,
            )
        )
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
        else:
            raise AssertionError("SQLite accepted a row with a missing dataset foreign key")


def test_dataset_metadata_records_generation_configuration(engine):
    report = generate_dataset(
        engine,
        GeneratorConfig(facility_count=2, medicine_count=2, supplier_count=1, historical_days=5),
    )
    with Session(engine) as session:
        metadata = session.get(DatasetMetadata, report.dataset_id)
        assert metadata is not None
        assert metadata.random_seed == 42
        assert metadata.as_of_date.isoformat() == "2026-12-01"
        assert metadata.historical_days == 5
        assert metadata.is_synthetic is True
        assert metadata.generated_at.endswith("+00:00")

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, create_engine, event, inspect
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def create_database_engine(database_url: str, *, echo: bool = False) -> Engine:
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:"):
        Path(url.database).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

    connect_args = {"check_same_thread": False} if url.get_backend_name() == "sqlite" else {}
    engine = create_engine(database_url, echo=echo, connect_args=connect_args)

    if url.get_backend_name() == "sqlite":
        @event.listens_for(engine, "connect")
        def enable_sqlite_foreign_keys(dbapi_connection: object, _: object) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA recursive_triggers=ON")
            cursor.close()

    return engine


def create_schema(engine: Engine) -> None:
    if engine.dialect.name != "sqlite":
        raise RuntimeError(
            "Reservation ledger immutability is supported only on SQLite; "
            f"refusing schema startup for {engine.dialect.name!r}."
        )

    from app import models  # noqa: F401

    Base.metadata.create_all(engine)
    if engine.dialect.name == "sqlite":
        columns = {
            column["name"] for column in inspect(engine).get_columns("inventory_batches")
        }
        if "purchase_order_id" not in columns:
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "ALTER TABLE inventory_batches "
                    "ADD COLUMN purchase_order_id VARCHAR(96) "
                    "REFERENCES purchase_orders (id)"
                )
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_batches_purchase_order "
                "ON inventory_batches (dataset_id, purchase_order_id)"
            )
            connection.exec_driver_sql(
                "CREATE TRIGGER IF NOT EXISTS "
                "trg_dataset_knowledge_events_no_update "
                "BEFORE UPDATE ON dataset_knowledge_events "
                "BEGIN "
                "SELECT RAISE(ABORT, "
                "'dataset_knowledge_events is append-only'); "
                "END"
            )
            connection.exec_driver_sql(
                "CREATE TRIGGER IF NOT EXISTS "
                "trg_dataset_knowledge_events_no_delete "
                "BEFORE DELETE ON dataset_knowledge_events "
                "BEGIN "
                "SELECT RAISE(ABORT, "
                "'dataset_knowledge_events is append-only'); "
                "END"
            )
            connection.exec_driver_sql(
                "CREATE TRIGGER IF NOT EXISTS "
                "trg_dataset_knowledge_events_no_replace "
                "BEFORE INSERT ON dataset_knowledge_events "
                "WHEN EXISTS ("
                "SELECT 1 FROM dataset_knowledge_events "
                "WHERE id = NEW.id "
                "OR (dataset_id = NEW.dataset_id "
                "AND idempotency_key = NEW.idempotency_key) "
                "OR (dataset_id = NEW.dataset_id "
                "AND entity_type = NEW.entity_type "
                "AND entity_id = NEW.entity_id "
                "AND entity_sequence = NEW.entity_sequence)"
                ") "
                "BEGIN "
                "SELECT RAISE(ABORT, "
                "'dataset_knowledge_events is append-only and cannot be replaced'); "
                "END"
            )
            connection.exec_driver_sql(
                "CREATE TRIGGER IF NOT EXISTS "
                "trg_inventory_reservation_events_no_update "
                "BEFORE UPDATE ON inventory_reservation_events "
                "BEGIN "
                "SELECT RAISE(ABORT, "
                "'inventory_reservation_events is append-only'); "
                "END"
            )
            connection.exec_driver_sql(
                "CREATE TRIGGER IF NOT EXISTS "
                "trg_inventory_reservation_events_no_delete "
                "BEFORE DELETE ON inventory_reservation_events "
                "BEGIN "
                "SELECT RAISE(ABORT, "
                "'inventory_reservation_events is append-only'); "
                "END"
            )
            connection.exec_driver_sql(
                "CREATE TRIGGER IF NOT EXISTS "
                "trg_inventory_reservation_events_no_replace "
                "BEFORE INSERT ON inventory_reservation_events "
                "WHEN EXISTS ("
                "SELECT 1 FROM inventory_reservation_events "
                "WHERE id = NEW.id "
                "OR (dataset_id = NEW.dataset_id "
                "AND idempotency_key = NEW.idempotency_key) "
                "OR (dataset_id = NEW.dataset_id "
                "AND batch_id = NEW.batch_id "
                "AND batch_sequence = NEW.batch_sequence)"
                ") "
                "BEGIN "
                "SELECT RAISE(ABORT, "
                "'inventory_reservation_events is append-only and cannot be replaced'); "
                "END"
            )
            connection.exec_driver_sql(
                "CREATE TRIGGER IF NOT EXISTS "
                "trg_inventory_reservation_events_reservation_batch "
                "BEFORE INSERT ON inventory_reservation_events "
                "WHEN EXISTS ("
                "SELECT 1 FROM inventory_reservation_events "
                "WHERE dataset_id = NEW.dataset_id "
                "AND reservation_id = NEW.reservation_id "
                "AND batch_id != NEW.batch_id"
                ") "
                "BEGIN "
                "SELECT RAISE(ABORT, "
                "'reservation ID cannot be associated with multiple batches'); "
                "END"
            )

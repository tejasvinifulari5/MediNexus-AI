from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from app.config import DEFAULT_AS_OF_DATE, GeneratorConfig, default_database_url
from app.database import create_database_engine, create_schema
from app.models import DatasetMetadata
from app.services.synthetic_data_generator import generate_dataset
from sqlalchemy import func, select
from sqlalchemy.orm import Session


def _database_url(database: str | None) -> str:
    if database is None:
        return default_database_url()
    return f"sqlite:///{Path(database).expanduser().resolve().as_posix()}"


def refuse_if_not_empty(engine) -> None:
    with Session(engine) as session:
        existing_count = session.scalar(
            select(func.count()).select_from(DatasetMetadata)
        ) or 0
    if existing_count > 0:
        raise RuntimeError(
            "Refused synthetic initialization because the database "
            "already contains dataset metadata."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the synthetic MediNexus dataset.")
    parser.add_argument("--seed", type=int, default=42, help="Random seed (default: 42)")
    parser.add_argument(
        "--as-of-date",
        type=date.fromisoformat,
        default=DEFAULT_AS_OF_DATE,
        metavar="YYYY-MM-DD",
        help="Dataset reference date (default: 2026-12-01)",
    )
    parser.add_argument(
        "--database",
        help="SQLite database file (default: MEDINEXUS_DATABASE_URL or backend/data/medinexus.db)",
    )
    parser.add_argument(
        "--only-if-empty",
        action="store_true",
        help="Refuse to generate if any synthetic dataset metadata already exists",
    )
    args = parser.parse_args()

    config = GeneratorConfig(seed=args.seed, as_of_date=args.as_of_date)
    engine = create_database_engine(_database_url(args.database))
    try:
        create_schema(engine)
        if args.only_if_empty:
            refuse_if_not_empty(engine)
        report = generate_dataset(engine, config)
    finally:
        engine.dispose()

    print("Synthetic dataset generation complete")
    print(f"Dataset ID: {report.dataset_id}")
    print(f"Seed: {report.seed}")
    print(f"Facilities created: {report.facilities_created}")
    print(f"Medicines created: {report.medicines_created}")
    print(f"Suppliers created: {report.suppliers_created}")
    print(f"Inventory batches created: {report.inventory_batches_created}")
    print(f"Consumption observations created: {report.consumption_observations_created}")
    print(f"Routes created: {report.routes_created}")
    print(f"Purchase orders created: {report.purchase_orders_created}")
    print(f"Received purchase orders: {report.received_orders_created}")
    print(f"Open purchase orders: {report.open_orders_created}")
    print(f"Delayed purchase orders: {report.delayed_orders_created}")
    print(f"Short-delivered purchase orders: {report.short_delivered_orders_created}")
    print(f"Validation status: {report.validation_status}")


if __name__ == "__main__":
    main()

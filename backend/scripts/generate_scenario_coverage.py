from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import default_database_url
from app.database import create_database_engine
from app.models import DatasetMetadata
from app.services.scenario_coverage import (
    analyze_scenario_coverage,
    render_scenario_coverage_report,
)


def _database_url(database: str | None) -> str:
    if database is None:
        return default_database_url()
    return f"sqlite:///{Path(database).expanduser().resolve().as_posix()}"


def main() -> None:
    repository_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(
        description="Build a coverage report from a persisted synthetic dataset."
    )
    parser.add_argument("--database", help="SQLite database; defaults to MediNexus configuration")
    parser.add_argument("--dataset-id", help="Dataset ID; defaults to the latest generated dataset")
    parser.add_argument(
        "--output",
        default=str(repository_root / "SYNTHETIC_SCENARIO_COVERAGE.md"),
        help="Markdown report output path",
    )
    args = parser.parse_args()

    engine = create_database_engine(_database_url(args.database))
    try:
        with Session(engine) as session:
            dataset_id = args.dataset_id
            if dataset_id is None:
                metadata = session.scalars(
                    select(DatasetMetadata).order_by(DatasetMetadata.generated_at.desc())
                ).first()
                if metadata is None:
                    raise RuntimeError("No generated dataset is available")
                dataset_id = metadata.dataset_id
            coverage = analyze_scenario_coverage(session, dataset_id)
            report_text = render_scenario_coverage_report(coverage)
        output_path = Path(args.output).expanduser().resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(report_text, encoding="utf-8")
        print(f"Scenario coverage report: {output_path}")
        print(f"Dataset ID: {coverage.dataset_id}")
        print(f"Transfer candidate edges: {coverage.transfer_candidate_count}")
        print(f"Procurement-gap medicines: {coverage.procurement_gap_medicine_count}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()

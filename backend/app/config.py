from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import hashlib
import json
import math
import os
from pathlib import Path


GENERATOR_VERSION = "1.4.0"
RESERVATION_POLICY_VERSION = "1.0.0"
DEFAULT_AS_OF_DATE = date(2026, 12, 1)


@dataclass(frozen=True)
class RiskThresholdConfig:
    critical_max_days: float = 2.0
    high_max_days: float = 5.0
    medium_max_days: float = 10.0

    def __post_init__(self) -> None:
        values = (
            self.critical_max_days,
            self.high_max_days,
            self.medium_max_days,
        )
        if any(not math.isfinite(value) or value < 0 for value in values):
            raise ValueError("Risk thresholds must be finite and nonnegative")
        if not (
            self.critical_max_days
            <= self.high_max_days
            <= self.medium_max_days
        ):
            raise ValueError("Risk thresholds must be in ascending order")


DEFAULT_RISK_THRESHOLDS = RiskThresholdConfig()


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 42
    facility_count: int = 10
    medicine_count: int = 20
    supplier_count: int = 5
    historical_days: int = 90
    as_of_date: date = DEFAULT_AS_OF_DATE

    def __post_init__(self) -> None:
        if self.facility_count < 2:
            raise ValueError("facility_count must be at least 2")
        if self.medicine_count < 1:
            raise ValueError("medicine_count must be at least 1")
        if self.supplier_count < 1:
            raise ValueError("supplier_count must be at least 1")
        if self.historical_days < 3:
            raise ValueError("historical_days must be at least 3")

    @property
    def start_date(self) -> date:
        from datetime import timedelta

        return self.as_of_date - timedelta(days=self.historical_days - 1)

    @property
    def dataset_id(self) -> str:
        identity = {
            "seed": self.seed,
            "facility_count": self.facility_count,
            "medicine_count": self.medicine_count,
            "supplier_count": self.supplier_count,
            "historical_days": self.historical_days,
            "as_of_date": self.as_of_date.isoformat(),
            "generator_version": GENERATOR_VERSION,
        }
        serialized = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:16]
        return f"synthetic-{digest}"


def default_database_url() -> str:
    configured_url = os.environ.get("MEDINEXUS_DATABASE_URL")
    if configured_url:
        return configured_url
    database_path = Path(__file__).resolve().parents[1] / "data" / "medinexus.db"
    return f"sqlite:///{database_path.as_posix()}"

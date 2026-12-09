from __future__ import annotations

import pytest

from app.database import create_database_engine, create_schema


@pytest.fixture
def engine(tmp_path):
    database_path = tmp_path / "test_medinexus.db"
    test_engine = create_database_engine(f"sqlite:///{database_path.as_posix()}")
    create_schema(test_engine)
    yield test_engine
    test_engine.dispose()

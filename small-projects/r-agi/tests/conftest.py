"""Shared pytest fixtures for R-AGI."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.database import Database  # noqa: E402


@pytest.fixture()
def database(tmp_path: Path):
    db = Database(tmp_path / "r_agi_test.sqlite3")
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def brain(database: Database, tmp_path: Path):
    from core.brain import Brain

    return Brain(database, plot_dir=tmp_path / "plots")

import glob
import os
import subprocess

import pytest

from db import get_conn

PG_BIN = "/opt/homebrew/opt/postgresql@16/bin"
TEST_DB = "marketplace_test"
EXPERIMENT_INDEXES = "04_experiment_indexes.sql"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _pg(cmd, *args):
    subprocess.run([f"{PG_BIN}/{cmd}", *args], check=True)


@pytest.fixture(scope="session")
def test_db():
    """Fresh marketplace_test DB with whichever sql/0*.sql files exist applied."""
    _pg("dropdb", "--if-exists", TEST_DB)
    _pg("createdb", TEST_DB)
    for path in sorted(glob.glob(os.path.join(ROOT, "sql", "0*.sql"))):
        if os.path.basename(path) == EXPERIMENT_INDEXES:
            continue  # tests start from the PK/UNIQUE-only baseline
        _pg("psql", "-q", "-v", "ON_ERROR_STOP=1", "-d", TEST_DB, "-f", path)
    yield TEST_DB


@pytest.fixture
def conn(test_db):
    """Connection to the test DB, rolled back after each test."""
    c = get_conn(test_db)
    try:
        yield c
    finally:
        c.rollback()
        c.close()

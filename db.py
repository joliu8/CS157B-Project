"""Database connection helper."""
import os

import psycopg


def get_conn(dbname: str | None = None) -> psycopg.Connection:
    """Open a connection (autocommit off). Defaults to $PGDATABASE, else 'marketplace'."""
    dbname = dbname or os.environ.get("PGDATABASE") or "marketplace"
    return psycopg.connect(dbname=dbname)

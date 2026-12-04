"""Cached autocommit connection shared by the app pages."""
import os

import psycopg
import streamlit as st


@st.cache_resource
def _open(dbname: str) -> psycopg.Connection:
    return psycopg.connect(dbname=dbname, autocommit=True)


def get_app_conn() -> psycopg.Connection:
    """Autocommit connection; reopened if closed or broken."""
    dbname = os.environ.get("PGDATABASE") or "marketplace"
    conn = _open(dbname)
    if conn.closed or conn.broken:
        _open.clear()
        conn = _open(dbname)
    return conn

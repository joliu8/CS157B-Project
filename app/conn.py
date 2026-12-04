"""Cached autocommit connection shared by the app pages."""
import os

import psycopg
import streamlit as st


@st.cache_resource
def _open(dbname: str) -> psycopg.Connection:
    return psycopg.connect(dbname=dbname, autocommit=True)


def _alive(conn: psycopg.Connection) -> bool:
    if conn.closed or conn.broken:
        return False
    try:
        conn.execute("SELECT 1")
        return True
    except psycopg.Error:
        return False


def get_app_conn() -> psycopg.Connection:
    """Autocommit connection; pinged, and reopened if closed or broken."""
    dbname = os.environ.get("PGDATABASE") or "marketplace"
    conn = _open(dbname)
    if not _alive(conn):
        try:
            conn.close()
        except psycopg.Error:
            pass
        _open.clear()
        conn = _open(dbname)
    return conn

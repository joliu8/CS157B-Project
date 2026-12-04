"""Home page."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streamlit as st  # noqa: E402

from app.conn import get_app_conn  # noqa: E402
from app.data_access import table_counts  # noqa: E402

st.set_page_config(page_title="Marketplace", layout="wide")
st.title("E-commerce Marketplace: Query Optimization & Indexing")
st.write(
    "This project studies how PostgreSQL indexes change query performance on a "
    "realistic e-commerce schema. Use the Shop page to search products and place "
    "orders with live query timings, and the other pages to compare queries with "
    "and without indexes."
)

try:
    counts, ms = table_counts(get_app_conn())
    st.subheader("Table row counts")
    st.dataframe(
        [{"table": t, "rows": n} for t, n in counts.items()],
        hide_index=True,
    )
    st.caption(f"query took {ms:.1f} ms")
except Exception as e:  # keep the demo page alive if the DB is unreachable
    st.error(f"Could not read table counts: {e}")

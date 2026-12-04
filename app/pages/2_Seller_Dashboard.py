"""Seller dashboard: sales overview, monthly revenue, top products."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from app.conn import get_app_conn  # noqa: E402
from app.data_access import (  # noqa: E402
    seller_monthly_revenue, seller_overview, seller_top_products, top_sellers,
)

st.set_page_config(page_title="Seller Dashboard", layout="wide")
st.title("Seller Dashboard")


@st.cache_data(ttl=300, show_spinner="Loading sellers...")
def _seller_list(dbname, n=100):
    """Cached: ranking sellers aggregates every sale.  Returns (rows, ms)."""
    return top_sellers(get_app_conn(), n)  # dbname only keys the cache


try:
    sellers, list_ms = _seller_list(os.environ.get("PGDATABASE") or "marketplace")
except Exception as e:
    st.error(f"Database error: {e}")
    st.stop()

if not sellers:
    st.info("No sellers available.")
    st.stop()

by_id = {s["seller_id"]: s for s in sellers}
sid = st.selectbox("Seller", list(by_id),
                   format_func=lambda i: f"{by_id[i]['seller_name']} (#{i})")
st.caption(f"seller list query took {list_ms:.1f} ms (cached for 5 minutes)")

conn = get_app_conn()

# ---- overview ----
try:
    ov, ms = seller_overview(conn, sid)
    if ov is None:
        st.info("Seller not found.")
        st.stop()
    c1, c2, c3 = st.columns(3)
    c1.metric("Orders", f"{ov['order_count']:,}")
    c2.metric("Units sold", f"{ov['units_sold']:,}")
    c3.metric("Revenue", f"${ov['revenue']:,.2f}")
    st.caption(f"query took {ms:.1f} ms")
except Exception as e:
    st.error(f"Could not load overview: {e}")

# ---- monthly revenue ----
st.subheader("Monthly revenue")
try:
    months, ms = seller_monthly_revenue(conn, sid)
    if months:
        df = pd.DataFrame(
            {"revenue": [float(m["revenue"]) for m in months]},
            index=pd.Index([m["month"] for m in months], name="month"))
        st.line_chart(df)
    else:
        st.write("No sales yet.")
    st.caption(f"query took {ms:.1f} ms")
except Exception as e:
    st.error(f"Could not load monthly revenue: {e}")

# ---- top products ----
st.subheader("Top products")
try:
    top, ms = seller_top_products(conn, sid)
    if top:
        st.dataframe(top, hide_index=True, width="stretch")
    else:
        st.write("No sales yet.")
    st.caption(f"query took {ms:.1f} ms")
except Exception as e:
    st.error(f"Could not load top products: {e}")

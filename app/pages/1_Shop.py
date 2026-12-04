"""Shop page: search, filter, view reviews, place orders."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import streamlit as st  # noqa: E402

from app.conn import get_app_conn  # noqa: E402
from app.data_access import (  # noqa: E402
    list_categories, place_order, price_bounds, product_reviews,
    search_products, sample_customers,
)

st.set_page_config(page_title="Shop", layout="wide")
st.title("Shop")

try:
    conn = get_app_conn()
    cats, _ = list_categories(conn)
    (lo, hi), _ = price_bounds(conn)
    if lo is not None:  # slider works in floats; the query binds numeric
        lo, hi = float(lo), float(hi)
    customers, _ = sample_customers(conn)
except Exception as e:
    st.error(f"Database error: {e}")
    st.stop()

# ---- sidebar filters ----
cat_names = {c["category_id"]: f"{c['name']} ({c['parent_name']})" if c["parent_name"]
             else c["name"] for c in cats}
with st.sidebar.form("filters"):
    keyword = st.text_input("Keyword")
    cat_id = st.selectbox("Category", [None] + list(cat_names),
                          format_func=lambda k: "All" if k is None else cat_names[k])
    if lo is not None and hi is not None and lo < hi:
        price_range = st.slider("Price", lo, hi, (lo, hi), step=0.01)
    else:
        price_range = (None, None)
        st.caption("Price filter unavailable")
    st.form_submit_button("Search")

if price_range == (lo, hi):  # full range selected: no price filter
    price_range = (None, None)
try:
    products, ms = search_products(conn, keyword, cat_id, price_range[0],
                                   price_range[1], limit=50)
except Exception as e:
    st.error(f"Search failed: {e}")
    st.stop()

st.subheader(f"Results ({len(products)} shown)")
st.dataframe(products, hide_index=True, width="stretch")
st.caption(f"query took {ms:.1f} ms")

if not products:
    st.info("No products match these filters.")
    st.stop()

# ---- product detail ----
by_id = {p["product_id"]: p for p in products}
pid = st.selectbox(
    "Product", list(by_id),
    format_func=lambda i: f"{by_id[i]['name']} (#{i}, ${by_id[i]['price']}, stock {by_id[i]['stock']})",
)
prod = by_id[pid]

st.subheader("Reviews")
try:
    reviews, rms = product_reviews(conn, pid)
    if reviews:
        st.dataframe(reviews, hide_index=True, width="stretch")
    else:
        st.write("No reviews yet.")
    st.caption(f"query took {rms:.1f} ms")
except Exception as e:
    st.error(f"Could not load reviews: {e}")

# ---- order form ----
st.subheader("Place an order")
msg = st.session_state.pop("order_msg", None)
if msg:
    kind, text = msg
    (st.success if kind == "ok" else st.error)(text)

if not customers:
    st.info("No customers available.")
else:
    with st.form("order"):
        cust = st.selectbox(
            "Customer", [c["customer_id"] for c in customers],
            format_func=lambda i: next(
                f"{c['full_name']} ({c['email']})" for c in customers if c["customer_id"] == i),
        )
        qty = st.number_input("Quantity", min_value=1, value=1, step=1)
        submitted = st.form_submit_button("Place order")
    if submitted:
        order_id, err, oms = place_order(
            conn, cust, [{"product_id": pid, "quantity": int(qty)}])
        if err:
            st.session_state["order_msg"] = ("err", f"Order failed: {err} (query took {oms:.1f} ms)")
        else:
            st.session_state["order_msg"] = (
                "ok", f"Order #{order_id} placed for {prod['name']} x{int(qty)} (query took {oms:.1f} ms)")
        st.rerun()

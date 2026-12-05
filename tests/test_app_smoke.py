import os

import psycopg
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def scratch_rows(test_db):
    """Committed minimal rows, removed afterwards."""
    with psycopg.connect(dbname=test_db, autocommit=True) as c:
        sid = c.execute("INSERT INTO sellers (name, email) VALUES ('S','smoke_s@x.com') RETURNING seller_id").fetchone()[0]
        parent = c.execute("INSERT INTO categories (name) VALUES ('smoke_parent') RETURNING category_id").fetchone()[0]
        leaf = c.execute("INSERT INTO categories (name, parent_id) VALUES ('smoke_leaf', %s) RETURNING category_id", (parent,)).fetchone()[0]
        c.execute("INSERT INTO products (seller_id, category_id, name, price, stock) VALUES (%s,%s,'Smoke lamp',5,3),(%s,%s,'Smoke desk',9,3)", (sid, leaf, sid, leaf))
        cust = c.execute("INSERT INTO customers (email, full_name) VALUES ('smoke_c@x.com','Smoke C') RETURNING customer_id").fetchone()[0]
        oid = c.execute("INSERT INTO orders (customer_id, order_date, status) VALUES (%s, '2024-02-10', 'delivered') RETURNING order_id", (cust,)).fetchone()[0]
        c.execute("INSERT INTO order_items (order_id, product_id, quantity, unit_price) SELECT %s, product_id, 2, price FROM products", (oid,))
        yield
        c.execute("DELETE FROM order_items")
        c.execute("DELETE FROM orders")
        c.execute("DELETE FROM reviews")
        c.execute("DELETE FROM products")
        c.execute("DELETE FROM customers")
        c.execute("DELETE FROM categories WHERE parent_id IS NOT NULL")
        c.execute("DELETE FROM categories")
        c.execute("DELETE FROM sellers")


@pytest.mark.parametrize("page", ["app/Home.py", "app/pages/1_Shop.py",
                                  "app/pages/2_Seller_Dashboard.py",
                                  "app/pages/3_Performance_Lab.py"])
@pytest.mark.parametrize("seeded", [False, True])
def test_pages_run_without_exception(test_db, monkeypatch, request, page, seeded):
    monkeypatch.setenv("PGDATABASE", test_db)
    st.cache_data.clear()  # the dashboard caches its seller list
    if seeded:
        request.getfixturevalue("scratch_rows")
    at = AppTest.from_file(os.path.join(ROOT, page), default_timeout=30).run()
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    expected = {"app/Home.py": "Marketplace", "app/pages/1_Shop.py": "Shop",
                "app/pages/2_Seller_Dashboard.py": "Seller Dashboard",
                "app/pages/3_Performance_Lab.py": "Performance Lab"}[page]
    assert expected in at.title[0].value
    if seeded:  # row counts / search results must have rendered
        assert len(at.dataframe) >= 1

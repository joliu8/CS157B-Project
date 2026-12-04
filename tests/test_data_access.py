import psycopg
import pytest

from app import data_access as da


def _seed(conn, product_names, stock=5):
    """Insert a seller, leaf category and products; return product ids."""
    with conn.cursor() as cur:
        cur.execute("INSERT INTO sellers (name, email) VALUES ('S', 'da_s@x.com') RETURNING seller_id")
        sid = cur.fetchone()[0]
        cur.execute("INSERT INTO categories (name) VALUES ('da_cat') RETURNING category_id")
        cid = cur.fetchone()[0]
        ids = []
        for n in product_names:
            cur.execute(
                "INSERT INTO products (seller_id, category_id, name, price, stock) "
                "VALUES (%s, %s, %s, 10, %s) RETURNING product_id", (sid, cid, n, stock))
            ids.append(cur.fetchone()[0])
    return ids


def test_search_escapes_wildcards(conn):
    _seed(conn, ["Sale 100% cotton shirt", "Sale 1000 item", "Plain 100x"])
    rows, ms = da.search_products(conn, "100%")
    assert [r["name"] for r in rows] == ["Sale 100% cotton shirt"]
    assert ms >= 0


def test_search_escapes_underscore_and_backslash(conn):
    _seed(conn, ["a_b widget", "axb widget", "back\\slash"])
    assert [r["name"] for r in da.search_products(conn, "a_b")[0]] == ["a_b widget"]
    assert [r["name"] for r in da.search_products(conn, "k\\s")[0]] == ["back\\slash"]


def test_search_blank_keyword_means_no_filter(conn):
    _seed(conn, ["one", "two"])
    assert len(da.search_products(conn, "   ")[0]) == 2
    assert len(da.search_products(conn, None)[0]) == 2


def test_search_quote_safe(conn):
    _seed(conn, ["Widget"])
    rows, _ = da.search_products(conn, "o'brien")
    assert rows == []


def test_place_order_error_message(conn):
    pid, = _seed(conn, ["Widget"], stock=2)
    cust = _customer(conn)
    order_id, err, ms = da.place_order(conn, cust, [{"product_id": pid, "quantity": 99}])
    assert order_id is None
    assert "insufficient stock" in err
    assert ms >= 0


def _customer(conn):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO customers (email, full_name) VALUES ('da_c@x.com', 'C') RETURNING customer_id")
        return cur.fetchone()[0]


def test_place_order_success_decrements_stock(conn):
    pid, = _seed(conn, ["Widget"], stock=5)
    cust = _customer(conn)
    order_id, err, _ = da.place_order(conn, cust, [{"product_id": pid, "quantity": 2}])
    assert err is None and order_id is not None
    with conn.cursor() as cur:
        cur.execute("SELECT stock FROM products WHERE product_id = %s", (pid,))
        assert cur.fetchone()[0] == 3


def test_place_order_unknown_product_returns_error(conn):
    cust = _customer(conn)
    order_id, err, _ = da.place_order(conn, cust, [{"product_id": -1, "quantity": 1}])
    assert order_id is None and err


def test_price_range_uses_cat_price_index(conn):
    from decimal import Decimal
    _seed(conn, ["Widget"])
    with conn.cursor() as cur:
        cur.execute("CREATE INDEX idx_products_cat_price ON products (category_id, price)")
        cur.execute("SELECT category_id FROM categories WHERE name = 'da_cat'")
        cid = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO products (seller_id, category_id, name, price, stock) "
            "SELECT seller_id, category_id, 'bulk ' || g, 1 + (g % 500), 1 "
            "FROM products, generate_series(1, 5000) g WHERE name = 'Widget'")
        cur.execute("INSERT INTO categories (name) SELECT 'da_other' || g FROM generate_series(1, 20) g")
        cur.execute("ANALYZE products")
        cur.execute("SET LOCAL enable_seqscan = off")
        sql, params = da.build_search(None, cid, 5.5, 20.25)
        assert all(isinstance(p, Decimal) for p in params if not isinstance(p, int))
        cur.execute("EXPLAIN " + sql, params)
        plan = "\n".join(r[0] for r in cur.fetchall())
    assert "double precision" not in plan
    assert "idx_products_cat_price" in plan, plan
    assert "price >=" in plan and "price <=" in plan.split("Filter")[0]


# ---- run_live (Performance Lab) ----

E1_INDEX = "idx_orders_customer_date"
E3_INDEX = "idx_products_name_trgm"


def _index_names(conn):
    return {r[0] for r in conn.execute(
        "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")}


def _seed_orders_with_index(conn):
    """One customer with a few orders, plus E1's best index."""
    cid = conn.execute(
        "INSERT INTO customers (email, full_name) VALUES ('live_c@x.com', 'Live C') "
        "RETURNING customer_id").fetchone()[0]
    conn.execute(
        "INSERT INTO orders (customer_id, order_date, status) "
        "SELECT %s, now() - make_interval(days => g), 'delivered' FROM generate_series(1, 5) g",
        (cid,))
    conn.execute("CREATE INDEX idx_orders_customer_date ON orders (customer_id, order_date DESC)")


def test_run_live_restores_index(conn):
    _seed_orders_with_index(conn)
    res = da.run_live(conn, "E1", use_index=False, seed=157)
    assert res["use_index"] is False
    assert res["seed"] == 157
    assert res["execution_ms"] >= 0
    assert res["plan_text"] and res["params"]
    assert E1_INDEX in _index_names(conn)


def test_run_live_restores_on_error(conn, monkeypatch):
    _seed_orders_with_index(conn)

    def boom(*a, **k):
        raise psycopg.errors.QueryCanceled("boom")

    monkeypatch.setattr(da, "explain", boom)
    with pytest.raises(psycopg.Error):
        da.run_live(conn, "E1", use_index=False, seed=157)
    assert E1_INDEX in _index_names(conn)
    # the connection is still usable after the failure
    assert conn.execute("SELECT 1").fetchone()[0] == 1


def test_run_live_same_seed_same_params(conn):
    _seed_orders_with_index(conn)
    a = da.run_live(conn, "E1", use_index=True, seed=7)
    b = da.run_live(conn, "E1", use_index=False, seed=7)
    assert a["params"] == b["params"]
    assert da.run_live(conn, "E1", use_index=True)["seed"] is not None


def test_run_live_rejects_unknown_experiment(conn):
    with pytest.raises(ValueError):
        da.run_live(conn, "E4", use_index=True)


def test_run_live_toggle_changes_e3_plan(conn):
    """Without the trigram index E3 must seq-scan; with it, use the index.

    A rare word makes the index obviously cheaper, so no planner settings are forced.
    """
    sid = conn.execute("INSERT INTO sellers (name, email) VALUES ('S', 'live_s@x.com') "
                       "RETURNING seller_id").fetchone()[0]
    cat = conn.execute("INSERT INTO categories (name) VALUES ('live_cat') "
                       "RETURNING category_id").fetchone()[0]
    conn.execute(
        "INSERT INTO products (seller_id, category_id, name, price, stock) "
        "SELECT %s, %s, md5(g::text) || md5((g * 7)::text), 10, 1 FROM generate_series(1, 20000) g",
        (sid, cat))
    conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    conn.execute("CREATE INDEX idx_products_name_trgm ON products USING gin (name gin_trgm_ops)")
    conn.execute("ANALYZE products")
    off = da.run_live(conn, "E3", use_index=False, seed=157)
    on = da.run_live(conn, "E3", use_index=True, seed=157)
    assert "Seq Scan" in off["plan_text"]
    assert E3_INDEX not in off["plan_text"]
    assert E3_INDEX in on["plan_text"]
    assert E3_INDEX in _index_names(conn)


def test_queries_wait_for_run_live(conn, monkeypatch):
    """A query from another thread must not run inside run_live's transaction."""
    import threading
    _seed_orders_with_index(conn)
    entered, release = threading.Event(), threading.Event()
    real = da.explain

    def blocking(*a, **k):
        entered.set()
        assert release.wait(10)
        return real(*a, **k)

    monkeypatch.setattr(da, "explain", blocking)
    done = threading.Event()
    t1 = threading.Thread(
        target=lambda: da.run_live(conn, "E1", use_index=False, seed=157))
    t2 = threading.Thread(target=lambda: (da._run(conn, "SELECT 1"), done.set()))
    t1.start()
    assert entered.wait(10)
    t2.start()
    assert not done.wait(0.5)  # blocked while run_live holds the connection
    release.set()
    t1.join(10)
    t2.join(10)
    assert done.is_set()


def _sales_fixture(conn):
    from datetime import datetime
    with conn.cursor() as cur:
        cur.execute("INSERT INTO sellers (name, email) VALUES ('Sales S', 'sales_s@x.com') RETURNING seller_id")
        sid = cur.fetchone()[0]
        cur.execute("INSERT INTO categories (name) VALUES ('sales_cat') RETURNING category_id")
        cid = cur.fetchone()[0]
        pids = []
        for n, price in (("Alpha", 10), ("Beta", 4)):
            cur.execute(
                "INSERT INTO products (seller_id, category_id, name, price, stock) "
                "VALUES (%s, %s, %s, %s, 100) RETURNING product_id", (sid, cid, n, price))
            pids.append(cur.fetchone()[0])
        cur.execute("INSERT INTO customers (email, full_name) VALUES ('sales_c@x.com', 'C') RETURNING customer_id")
        cust = cur.fetchone()[0]
        orders = [(datetime(2024, 1, 5), "delivered", [(pids[0], 2, 10), (pids[1], 1, 4)]),
                  (datetime(2024, 1, 20), "paid", [(pids[0], 1, 10)]),
                  (datetime(2024, 3, 2), "delivered", [(pids[1], 5, 4)]),
                  (datetime(2024, 3, 9), "cancelled", [(pids[0], 50, 10)])]
        for when, status, items in orders:
            cur.execute("INSERT INTO orders (customer_id, order_date, status) "
                        "VALUES (%s, %s, %s) RETURNING order_id", (cust, when, status))
            oid = cur.fetchone()[0]
            for pid, qty, price in items:
                cur.execute("INSERT INTO order_items (order_id, product_id, quantity, unit_price) "
                            "VALUES (%s, %s, %s, %s)", (oid, pid, qty, price))
    return sid, pids


def test_seller_overview_matches_view(conn):
    sid, _ = _sales_fixture(conn)
    with conn.cursor() as cur:
        cur.execute("SELECT seller_id, seller_name, order_count, units_sold, revenue "
                    "FROM v_seller_sales WHERE seller_id = %s", (sid,))
        v = cur.fetchone()
    ov, ms = da.seller_overview(conn, sid)
    assert (ov["seller_id"], ov["seller_name"], ov["order_count"],
            ov["units_sold"], ov["revenue"]) == v
    assert ov["order_count"] == 3 and ov["units_sold"] == 9 and ov["revenue"] == 54
    assert ms >= 0
    assert da.seller_overview(conn, -1)[0] is None


def test_seller_monthly_revenue_matches_overview_and_skips_cancelled(conn):
    from datetime import datetime
    sid, _ = _sales_fixture(conn)
    ov, _ = da.seller_overview(conn, sid)
    months, _ = da.seller_monthly_revenue(conn, sid)
    assert [m["month"] for m in months] == [datetime(2024, 1, 1), datetime(2024, 3, 1)]
    assert [m["revenue"] for m in months] == [34, 20]
    assert [m["units"] for m in months] == [4, 5]
    assert sum(m["revenue"] for m in months) == ov["revenue"]


def test_seller_top_products_skips_cancelled(conn):
    sid, pids = _sales_fixture(conn)
    top, _ = da.seller_top_products(conn, sid)
    assert [(t["product_id"], t["name"], t["units"], t["revenue"]) for t in top] == [
        (pids[0], "Alpha", 3, 30), (pids[1], "Beta", 6, 24)]
    assert da.seller_top_products(conn, sid, limit=1)[0][0]["name"] == "Alpha"


def test_top_sellers_ranks_by_revenue(conn):
    sid, _ = _sales_fixture(conn)
    rows, ms = da.top_sellers(conn, n=5)
    assert rows[0]["seller_id"] == sid and rows[0]["revenue"] == 54
    assert set(rows[0]) == {"seller_id", "seller_name", "revenue"}

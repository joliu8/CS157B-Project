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

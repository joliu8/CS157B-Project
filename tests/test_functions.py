from decimal import Decimal

import psycopg
import pytest
from psycopg.types.json import Jsonb


@pytest.fixture
def world(conn):
    cust = conn.execute(
        "INSERT INTO customers(email, full_name) VALUES ('c@x.com','C') RETURNING customer_id"
    ).fetchone()[0]
    seller = conn.execute(
        "INSERT INTO sellers(name, email) VALUES ('S','s@x.com') RETURNING seller_id"
    ).fetchone()[0]
    cat = conn.execute(
        "INSERT INTO categories(name) VALUES ('Cat') RETURNING category_id").fetchone()[0]
    ids = []
    for name, price, stock in (("A", "10.50", 5), ("B", "3.00", 2)):
        ids.append(conn.execute(
            "INSERT INTO products(seller_id, category_id, name, price, stock) "
            "VALUES (%s,%s,%s,%s,%s) RETURNING product_id",
            (seller, cat, name, price, stock)).fetchone()[0])
    return {"cust": cust, "seller": seller, "a": ids[0], "b": ids[1]}


def _place(conn, cust, items):
    return conn.execute("SELECT place_order(%s, %s)", (cust, Jsonb(items))).fetchone()[0]


def _stock(conn, pid):
    return conn.execute("SELECT stock FROM products WHERE product_id=%s", (pid,)).fetchone()[0]


def _order_count(conn):
    return conn.execute("SELECT count(*) FROM orders").fetchone()[0]


def test_place_order_decrements_stock(conn, world):
    oid = _place(conn, world["cust"], [{"product_id": world["a"], "quantity": 3}])
    assert _stock(conn, world["a"]) == 2
    rows = conn.execute(
        "SELECT product_id, quantity, unit_price FROM order_items WHERE order_id=%s",
        (oid,)).fetchall()
    assert rows == [(world["a"], 3, Decimal("10.50"))]
    assert conn.execute("SELECT status FROM orders WHERE order_id=%s",
                        (oid,)).fetchone()[0] == "pending"


def test_place_order_insufficient_stock_rolls_back(conn, world):
    with pytest.raises(psycopg.errors.RaiseException, match="insufficient stock"):
        with conn.transaction():
            _place(conn, world["cust"], [{"product_id": world["a"], "quantity": 1},
                                         {"product_id": world["b"], "quantity": 3}])
    assert _stock(conn, world["a"]) == 5
    assert _stock(conn, world["b"]) == 2
    assert _order_count(conn) == 0


def test_place_order_unknown_product(conn, world):
    with pytest.raises(psycopg.errors.RaiseException, match="unknown product"):
        with conn.transaction():
            _place(conn, world["cust"], [{"product_id": 999999, "quantity": 1}])
    assert _order_count(conn) == 0
    assert _stock(conn, world["a"]) == 5


def test_place_order_empty_items(conn, world):
    with pytest.raises(psycopg.errors.RaiseException):
        with conn.transaction():
            _place(conn, world["cust"], [])
    assert _order_count(conn) == 0


def test_place_order_duplicate_product(conn, world):
    with pytest.raises(psycopg.errors.RaiseException, match="duplicate"):
        with conn.transaction():
            _place(conn, world["cust"], [{"product_id": world["a"], "quantity": 1},
                                         {"product_id": world["a"], "quantity": 1}])
    assert _order_count(conn) == 0
    assert _stock(conn, world["a"]) == 5


def test_place_order_non_positive_quantity(conn, world):
    with pytest.raises(psycopg.errors.RaiseException, match="quantity"):
        with conn.transaction():
            _place(conn, world["cust"], [{"product_id": world["a"], "quantity": 0}])
    assert _order_count(conn) == 0


def test_catalog_view_rating(conn, world):
    for i, rating in enumerate((4, 5)):
        cid = conn.execute(
            "INSERT INTO customers(email, full_name) VALUES (%s,'R') RETURNING customer_id",
            (f"r{i}@x.com",)).fetchone()[0]
        conn.execute("INSERT INTO reviews(product_id, customer_id, rating) VALUES (%s,%s,%s)",
                     (world["a"], cid, rating))
    row = conn.execute(
        "SELECT avg_rating, review_count, category_name, seller_name "
        "FROM v_product_catalog WHERE product_id=%s", (world["a"],)).fetchone()
    assert row == (Decimal("4.5"), 2, "Cat", "S")
    row = conn.execute("SELECT avg_rating, review_count FROM v_product_catalog "
                       "WHERE product_id=%s", (world["b"],)).fetchone()
    assert row == (None, 0)


def test_seller_sales_excludes_cancelled(conn, world):
    _place(conn, world["cust"], [{"product_id": world["a"], "quantity": 2}])
    oid = _place(conn, world["cust"], [{"product_id": world["b"], "quantity": 1}])
    conn.execute("UPDATE orders SET status='cancelled' WHERE order_id=%s", (oid,))
    row = conn.execute(
        "SELECT order_count, units_sold, revenue FROM v_seller_sales WHERE seller_id=%s",
        (world["seller"],)).fetchone()
    assert row == (1, 2, Decimal("21.00"))


def test_seller_sales_all_cancelled_shows_zeros(conn, world):
    s2 = conn.execute(
        "INSERT INTO sellers(name, email) VALUES ('S2','s2@x.com') RETURNING seller_id"
    ).fetchone()[0]
    cat = conn.execute("SELECT category_id FROM categories").fetchone()[0]
    p2 = conn.execute(
        "INSERT INTO products(seller_id, category_id, name, price, stock) "
        "VALUES (%s,%s,'P2',4.00,5) RETURNING product_id", (s2, cat)).fetchone()[0]
    oid = _place(conn, world["cust"], [{"product_id": p2, "quantity": 2}])
    conn.execute("UPDATE orders SET status='cancelled' WHERE order_id=%s", (oid,))
    row = conn.execute(
        "SELECT order_count, units_sold, revenue FROM v_seller_sales WHERE seller_id=%s",
        (s2,)).fetchone()
    assert row == (0, 0, Decimal("0"))

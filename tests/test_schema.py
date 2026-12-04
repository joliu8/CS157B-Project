import psycopg
import pytest

TABLES = {"customers", "sellers", "categories", "products", "orders",
          "order_items", "reviews"}


def _customer(conn, email="a@x.com"):
    return conn.execute(
        "INSERT INTO customers(email, full_name) VALUES (%s, 'A') RETURNING customer_id",
        (email,)).fetchone()[0]


def _product(conn, price=10):
    sid = conn.execute(
        "INSERT INTO sellers(name, email) VALUES ('S','s@x.com') RETURNING seller_id").fetchone()[0]
    cid = conn.execute(
        "INSERT INTO categories(name) VALUES ('C') RETURNING category_id").fetchone()[0]
    return conn.execute(
        "INSERT INTO products(seller_id, category_id, name, price, stock) "
        "VALUES (%s,%s,'P',%s,5) RETURNING product_id", (sid, cid, price)).fetchone()[0]


def test_tables_exist(conn):
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
    ).fetchall()
    assert TABLES <= {r[0] for r in rows}


def test_price_must_be_positive(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        _product(conn, price=0)


def test_rating_range(conn):
    pid = _product(conn)
    cid = _customer(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO reviews(product_id, customer_id, rating) VALUES (%s,%s,6)",
            (pid, cid))


def test_bad_status(conn):
    cid = _customer(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO orders(customer_id, order_date, status) VALUES (%s, now(), 'lost')",
            (cid,))


def test_duplicate_email(conn):
    _customer(conn, "dup@x.com")
    with pytest.raises(psycopg.errors.UniqueViolation):
        _customer(conn, "dup@x.com")


def test_fk_enforced(conn):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute(
            "INSERT INTO orders(customer_id, order_date, status) VALUES (-1, now(), 'paid')")

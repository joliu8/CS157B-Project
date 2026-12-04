"""Query helpers for the Streamlit app.

Every function returns (result, elapsed_ms); elapsed_ms is wall-clock time
around execute + fetch.  Work runs inside conn.transaction(): on a fresh
connection that commits or rolls back, and inside an already-open
transaction it becomes a savepoint.
"""
import random
import threading
import time
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from bench.queries import EXPERIMENTS
from bench.run_benchmarks import baseline_drop_statements, explain


# The app shares one connection across sessions; serialize every query on it
# so nothing runs inside another session's temporary index-drop transaction.
_conn_lock = threading.Lock()


def escape_like(keyword: str) -> str:
    """Escape LIKE metacharacters (backslash first) and wrap in %...%."""
    esc = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


def _run(conn, sql, params=None, one=False):
    """Execute a query, return (rows, elapsed_ms)."""
    with _conn_lock, conn.transaction():
        with conn.cursor(row_factory=dict_row) as cur:
            start = time.perf_counter()
            cur.execute(sql, params)
            rows = cur.fetchall()
            elapsed = (time.perf_counter() - start) * 1000
    return rows, elapsed


def build_search(keyword=None, category_id=None, min_price=None,
                 max_price=None, limit=50):
    """Return (sql, params) for the product search.  Prices bind as numeric."""
    where, params = [], []
    if keyword and keyword.strip():
        where.append("name ILIKE %s")
        params.append(escape_like(keyword.strip()))
    if category_id is not None:
        where.append("category_id = %s")
        params.append(category_id)
    if min_price is not None:
        where.append("price >= %s::numeric")
        params.append(Decimal(str(min_price)))
    if max_price is not None:
        where.append("price <= %s::numeric")
        params.append(Decimal(str(max_price)))
    sql = "SELECT * FROM v_product_catalog"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY name, product_id LIMIT %s"
    params.append(limit)
    return sql, params


def search_products(conn, keyword=None, category_id=None, min_price=None,
                    max_price=None, limit=50):
    sql, params = build_search(keyword, category_id, min_price, max_price, limit)
    return _run(conn, sql, params)


def list_categories(conn):
    """Leaf categories (those with no children), with their parent name."""
    return _run(conn, """
        SELECT c.category_id, c.name, p.name AS parent_name
        FROM categories c
        LEFT JOIN categories p ON p.category_id = c.parent_id
        WHERE NOT EXISTS (SELECT 1 FROM categories k WHERE k.parent_id = c.category_id)
        ORDER BY c.name""")


def price_bounds(conn):
    rows, ms = _run(conn, "SELECT min(price) AS lo, max(price) AS hi FROM products")
    r = rows[0]
    if r["lo"] is None:
        return (None, None), ms
    return (r["lo"], r["hi"]), ms


def product_reviews(conn, product_id, limit=20):
    return _run(conn, """
        SELECT r.rating, r.body, r.created_at, c.full_name AS reviewer
        FROM reviews r JOIN customers c USING (customer_id)
        WHERE r.product_id = %s
        ORDER BY r.created_at DESC, r.review_id DESC
        LIMIT %s""", (product_id, limit))


def sample_customers(conn, n=50):
    return _run(conn, """
        SELECT customer_id, full_name, email FROM customers
        ORDER BY customer_id LIMIT %s""", (n,))


def table_counts(conn):
    """Exact row counts per table: ({table: count}, elapsed_ms)."""
    tables = ["customers", "sellers", "categories", "products",
              "orders", "order_items", "reviews"]
    counts = {}
    start = time.perf_counter()
    with _conn_lock, conn.transaction():
        with conn.cursor() as cur:
            for t in tables:  # fixed identifiers, no user input
                cur.execute(f"SELECT count(*) FROM {t}")
                counts[t] = cur.fetchone()[0]
    return counts, (time.perf_counter() - start) * 1000


def place_order(conn, customer_id, items):
    """Returns (order_id | None, error | None, elapsed_ms)."""
    start = time.perf_counter()
    try:
        with _conn_lock, conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SELECT place_order(%s, %s::jsonb)",
                            (customer_id, psycopg.types.json.Jsonb(items)))
                order_id = cur.fetchone()[0]
        return order_id, None, (time.perf_counter() - start) * 1000
    except psycopg.Error as e:
        msg = (e.diag.message_primary if e.diag and e.diag.message_primary
               else str(e))
        return None, msg, (time.perf_counter() - start) * 1000


LIVE_EXPERIMENTS = ["E1", "E2", "E3", "E5_join", "E6"]


def run_live(conn, exp_id: str, use_index: bool, seed: int | None = None) -> dict:
    """Run one experiment query under EXPLAIN ANALYZE, with or without its indexes.

    With use_index=False every experiment index is dropped inside a transaction
    that is always rolled back, so the database is never left changed.  The
    parameter comes from `seed`, so the same seed gives the same parameter for
    both settings.  Returns execution_ms, plan_text, params, use_index and seed.
    """
    if exp_id not in LIVE_EXPERIMENTS:
        raise ValueError(f"experiment {exp_id!r} cannot be run live")
    exp = EXPERIMENTS[exp_id]
    if seed is None:
        seed = random.SystemRandom().randrange(1_000_000)
    with _conn_lock:
        params = exp.params(conn, random.Random(seed))
        with conn.transaction():
            conn.execute("SET LOCAL jit = off")
            conn.execute("SET LOCAL lock_timeout = '3s'")
            conn.execute("SET LOCAL statement_timeout = '60s'")
            if not use_index:
                for stmt in baseline_drop_statements():
                    conn.execute(stmt)
            res = explain(conn, exp.sql, params)
            raise psycopg.Rollback()
    return {"execution_ms": res["execution_ms"], "plan_text": res["plan_text"],
            "params": params, "use_index": use_index, "seed": seed}

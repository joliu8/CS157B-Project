"""Experiment definitions: query, parameter sampling and index variants."""
import random
from dataclasses import dataclass, field
from typing import Callable

import psycopg

from data.generate import NOUNS


@dataclass
class Variant:
    name: str
    create: list[str]  # DDL to reach this variant from the baseline
    drop: list[str]    # DDL to get back to the baseline


@dataclass
class Experiment:
    id: str
    title: str
    sql: str
    params: Callable[[psycopg.Connection, random.Random], tuple]
    variants: list[Variant]
    best: str
    # optional: like params but also returns a label for the kind of draw
    classed_params: Callable[[psycopg.Connection, random.Random], tuple[tuple, str]] | None = None
    # idempotent DDL run before the variants (e.g. a scratch table the variants index)
    setup: list[str] = field(default_factory=list)


# E1: order history

E1_SQL = """
select order_id, order_date, status
from orders
where customer_id = %s
order by order_date desc
limit 50
"""

HEAVY_BUYERS = 50


def e1_classed_params(conn: psycopg.Connection, rng: random.Random) -> tuple[tuple, str]:
    """Customer id drawn half from the heaviest buyers, half from typical ones."""
    counts = conn.execute(
        "select customer_id, count(*) n from orders "
        "group by customer_id order by n desc, customer_id"
    ).fetchall()
    heavy = [c for c, _ in counts[:HEAVY_BUYERS]]
    typical = [c for c, _ in counts[HEAVY_BUYERS:]] or heavy
    is_heavy = rng.random() < 0.5
    pool = heavy if is_heavy else typical
    return (rng.choice(pool),), "heavy" if is_heavy else "typical"


def e1_params(conn: psycopg.Connection, rng: random.Random) -> tuple:
    return e1_classed_params(conn, rng)[0]


# E2: composite index column order

E2_SQL = """
select product_id, name, price
from products
where category_id = %s and price between %s and %s
"""


def e2_classed_params(conn: psycopg.Connection, rng: random.Random) -> tuple[tuple, str]:
    return e2_params(conn, rng), "range"


def e2_params(conn: psycopg.Connection, rng: random.Random) -> tuple:
    """A leaf category and a price range spanning two of its real prices."""
    leaves = [r[0] for r in conn.execute(
        "select c.category_id from categories c "
        "where not exists (select 1 from categories k where k.parent_id = c.category_id) "
        "and exists (select 1 from products p where p.category_id = c.category_id) "
        "order by c.category_id"
    )]
    cat = rng.choice(leaves)
    prices = [r[0] for r in conn.execute(
        "select price from products where category_id = %s order by product_id", (cat,)
    )]
    a, b = rng.choice(prices), rng.choice(prices)
    return (cat, min(a, b), max(a, b))


# E3: keyword search

E3_SQL = """
select product_id, name, price
from products
where name ILIKE %s
"""

E3_WORDS = sorted(set(NOUNS) | {"Lamp"})


def e3_params(conn: psycopg.Connection, rng: random.Random) -> tuple:
    return (f"%{rng.choice(E3_WORDS)}%",)


# E4: equality lookup on a copy of customers' emails (no UNIQUE, so a hash index can stand alone)

E4_SQL = """
select customer_id, email
from customers_email_test
where email = %s
"""

E4_SETUP = [
    "CREATE TABLE IF NOT EXISTS customers_email_test AS SELECT customer_id, email FROM customers",
]


def e4_params(conn: psycopg.Connection, rng: random.Random) -> tuple:
    emails = [r[0] for r in conn.execute("select email from customers order by customer_id")]
    return (rng.choice(emails),)


EXPERIMENTS: dict[str, Experiment] = {
    "E1": Experiment(
        id="E1",
        title="Order history: customer filter + date sort",
        sql=E1_SQL,
        params=e1_params,
        variants=[
            Variant("none", [], [
                "DROP INDEX IF EXISTS idx_orders_customer",
                "DROP INDEX IF EXISTS idx_orders_customer_date",
            ]),
            Variant("btree_customer",
                    ["CREATE INDEX idx_orders_customer ON orders (customer_id)"],
                    ["DROP INDEX IF EXISTS idx_orders_customer"]),
            Variant("btree_customer_date",
                    ["CREATE INDEX idx_orders_customer_date ON orders (customer_id, order_date DESC)"],
                    ["DROP INDEX IF EXISTS idx_orders_customer_date"]),
        ],
        best="btree_customer_date",
        classed_params=e1_classed_params,
    ),
    "E2": Experiment(
        id="E2",
        title="Composite index column order: category + price range",
        sql=E2_SQL,
        params=e2_params,
        variants=[
            Variant("none", [], [
                "DROP INDEX IF EXISTS idx_products_cat_price",
                "DROP INDEX IF EXISTS idx_products_price_cat",
            ]),
            Variant("cat_price",
                    ["CREATE INDEX idx_products_cat_price ON products (category_id, price)"],
                    ["DROP INDEX IF EXISTS idx_products_cat_price"]),
            Variant("price_cat",
                    ["CREATE INDEX idx_products_price_cat ON products (price, category_id)"],
                    ["DROP INDEX IF EXISTS idx_products_price_cat"]),
        ],
        best="cat_price",
        classed_params=e2_classed_params,
    ),
    "E3": Experiment(
        id="E3",
        title="Keyword search: ILIKE '%word%' with B-tree vs pg_trgm GIN",
        sql=E3_SQL,
        params=e3_params,
        variants=[
            Variant("none", [], [
                "DROP INDEX IF EXISTS idx_products_name",
                "DROP INDEX IF EXISTS idx_products_name_trgm",
            ]),
            Variant("btree_name",
                    ["CREATE INDEX idx_products_name ON products (name)"],
                    ["DROP INDEX IF EXISTS idx_products_name"]),
            Variant("trgm_gin",
                    ["CREATE INDEX idx_products_name_trgm ON products USING gin (name gin_trgm_ops)"],
                    ["DROP INDEX IF EXISTS idx_products_name_trgm"]),
        ],
        best="trgm_gin",
    ),
    "E4": Experiment(
        id="E4",
        title="Equality lookup on email: hash vs B-tree",
        sql=E4_SQL,
        params=e4_params,
        variants=[
            Variant("none", [], [
                "DROP INDEX IF EXISTS idx_cet_email_btree",
                "DROP INDEX IF EXISTS idx_cet_email_hash",
            ]),
            Variant("btree_email",
                    ["CREATE INDEX idx_cet_email_btree ON customers_email_test (email)"],
                    ["DROP INDEX IF EXISTS idx_cet_email_btree"]),
            Variant("hash_email",
                    ["CREATE INDEX idx_cet_email_hash ON customers_email_test USING hash (email)"],
                    ["DROP INDEX IF EXISTS idx_cet_email_hash"]),
        ],
        best="btree_email",
        setup=E4_SETUP,
    ),
}

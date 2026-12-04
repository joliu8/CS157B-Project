"""Experiment definitions: query, parameter sampling and index variants."""
import random
from dataclasses import dataclass
from typing import Callable

import psycopg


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


# E1: order history

E1_SQL = """
select order_id, order_date, status
from orders
where customer_id = %s
order by order_date desc
limit 50
"""

HEAVY_BUYERS = 50


def e1_params(conn: psycopg.Connection, rng: random.Random) -> tuple:
    """Customer id drawn half from the heaviest buyers, half from typical ones."""
    counts = conn.execute(
        "select customer_id, count(*) n from orders "
        "group by customer_id order by n desc, customer_id"
    ).fetchall()
    heavy = [c for c, _ in counts[:HEAVY_BUYERS]]
    typical = [c for c, _ in counts[HEAVY_BUYERS:]] or heavy
    pool = heavy if rng.random() < 0.5 else typical
    return (rng.choice(pool),)


# E2: composite index column order

E2_SQL = """
select product_id, name, price
from products
where category_id = %s and price between %s and %s
"""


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
    ),
}

import csv
import subprocess
from collections import Counter

import pytest

from data.generate import generate, load
from db import get_conn
from tests.conftest import PG_BIN, ROOT

import glob
import os

SCALE = 0.01


@pytest.fixture(scope="module")
def gen(tmp_path_factory):
    out = tmp_path_factory.mktemp("gen")
    counts = generate(SCALE, 157, out)
    return out, counts


def rows(out, table):
    with open(out / f"{table}.csv", newline="") as f:
        return list(csv.DictReader(f))


def test_counts_scale(gen):
    _, counts = gen
    assert counts["orders"] == 3000
    assert counts["customers"] == 200


def test_deterministic(gen, tmp_path):
    out, _ = gen
    generate(SCALE, 157, tmp_path)
    assert (out / "orders.csv").read_bytes() == (tmp_path / "orders.csv").read_bytes()
    assert (out / "products.csv").read_bytes() == (tmp_path / "products.csv").read_bytes()


def test_status_mix(gen):
    out, _ = gen
    st = Counter(r["status"] for r in rows(out, "orders"))
    assert 0.75 <= st["delivered"] / sum(st.values()) <= 0.85


def test_popularity_skewed(gen):
    out, counts = gen
    c = Counter(r["product_id"] for r in rows(out, "order_items"))
    top = max(1, counts["products"] // 100)
    share = sum(n for _, n in c.most_common(top)) / sum(c.values())
    assert share >= 0.10


def test_keyword_hits(gen):
    out, counts = gen
    hits = sum("lamp" in r["name"].lower() for r in rows(out, "products"))
    assert 0.002 <= hits / counts["products"] <= 0.02


def test_unique_review_pairs(gen):
    out, _ = gen
    pairs = [(r["product_id"], r["customer_id"]) for r in rows(out, "reviews")]
    assert len(pairs) == len(set(pairs))


def test_unique_emails_and_categories(gen):
    out, counts = gen
    for t in ("customers", "sellers"):
        emails = [r["email"] for r in rows(out, t)]
        assert len(emails) == len(set(emails))
        assert all("@" in e for e in emails)
    assert 45 <= counts["categories"] <= 55


@pytest.fixture(scope="module")
def loaded(gen):
    """Scratch DB (not marketplace_test) with the generated data loaded."""
    name = "marketplace_test_load"
    subprocess.run([f"{PG_BIN}/dropdb", "--if-exists", name], check=True)
    subprocess.run([f"{PG_BIN}/createdb", name], check=True)
    for path in sorted(glob.glob(os.path.join(ROOT, "sql", "0*.sql"))):
        if os.path.basename(path) == "04_experiment_indexes.sql":
            continue
        subprocess.run([f"{PG_BIN}/psql", "-q", "-v", "ON_ERROR_STOP=1", "-d", name, "-f", path], check=True)
    c = get_conn(name)
    load(c, gen[0])
    c.commit()
    c.close()
    yield name
    subprocess.run([f"{PG_BIN}/dropdb", "--if-exists", name], check=True)


def test_load_respects_constraints(gen, loaded):
    _, counts = gen
    with get_conn(loaded) as c:
        for t, n in counts.items():
            assert c.execute(f"select count(*) from {t}").fetchone()[0] == n


def test_default_id_insert_after_load(loaded):
    with get_conn(loaded) as c:
        cust = c.execute("select customer_id from customers limit 1").fetchone()[0]
        c.execute("insert into orders (customer_id, order_date, status) values (%s, now(), 'pending')", (cust,))
        pid = c.execute("select product_id from products where stock > 10 limit 1").fetchone()[0]
        oid = c.execute("select place_order(%s, %s::jsonb)", (cust, f'[{{"product_id": {pid}, "quantity": 1}}]')).fetchone()[0]
        assert oid
        c.rollback()


def test_nouns_selective(gen):
    from data.generate import NOUNS
    names = [r["name"].lower() for r in rows(gen[0], "products")]
    for noun in NOUNS:
        assert sum(noun.lower() in n for n in names) / len(names) < 0.05, noun

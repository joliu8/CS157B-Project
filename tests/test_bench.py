import csv
import glob
import os
import random
import subprocess

import pytest

from bench import run_benchmarks as rb
from bench.queries import EXPERIMENTS
from data.generate import generate, load
from db import get_conn
from tests.conftest import PG_BIN, ROOT

SCRATCH = "marketplace_test_bench"


@pytest.fixture(scope="module")
def bench_db(tmp_path_factory):
    """Scratch DB at scale 0.01: enough rows for the planner to consider indexes."""
    out = tmp_path_factory.mktemp("bench_data")
    generate(0.01, 157, out)
    subprocess.run([f"{PG_BIN}/dropdb", "--if-exists", SCRATCH], check=True)
    subprocess.run([f"{PG_BIN}/createdb", SCRATCH], check=True)
    try:
        for path in sorted(glob.glob(os.path.join(ROOT, "sql", "0*.sql"))):
            if os.path.basename(path) == "04_experiment_indexes.sql":
                continue
            subprocess.run([f"{PG_BIN}/psql", "-q", "-v", "ON_ERROR_STOP=1", "-d", SCRATCH, "-f", path], check=True)
        c = get_conn(SCRATCH)
        load(c, out)
        c.commit()
        c.execute("ANALYZE")
        c.commit()
        c.close()
        yield SCRATCH
    finally:
        subprocess.run([f"{PG_BIN}/dropdb", "--if-exists", SCRATCH], check=True)


@pytest.fixture
def bconn(bench_db):
    c = get_conn(bench_db)
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def index_names(conn):
    return {r[0] for r in conn.execute("select indexname from pg_indexes where schemaname = 'public'")}


def test_explain_returns_time(bconn):
    res = rb.explain(bconn, "select 1", ())
    assert res["execution_ms"] >= 0
    assert set(res) >= {"execution_ms", "plan_text", "node_types", "shared_hit", "shared_read"}


def test_index_changes_plan(bconn):
    exp = EXPERIMENTS["E1"]
    rng = random.Random(157)
    params = exp.params(bconn, rng)
    bconn.rollback()
    bconn.autocommit = True
    bconn.execute("SET jit = off")

    rb.apply_variant(bconn, exp, "none")
    assert "Seq Scan" in rb.explain(bconn, exp.sql, params)["node_types"]

    rb.apply_variant(bconn, exp, "btree_customer_date")
    bconn.execute("SET enable_seqscan = off")
    types = rb.explain(bconn, exp.sql, params)["node_types"]
    assert {"Index Scan", "Index Only Scan", "Bitmap Index Scan"} & set(types)
    bconn.execute("RESET enable_seqscan")
    rb.apply_variant(bconn, exp, exp.best)


def test_restores_best_on_error(bench_db, monkeypatch, tmp_path):
    exp = EXPERIMENTS["E1"]
    best_idx = "idx_orders_customer_date"
    calls = {"n": 0}

    def boom(*a, **kw):
        calls["n"] += 1
        raise RuntimeError("boom")

    monkeypatch.setattr(rb, "explain", boom)
    c = get_conn(bench_db)
    try:
        with pytest.raises(RuntimeError):
            rb.run_experiment(c, exp, runs=2, warmups=1, plans_dir=tmp_path)
    finally:
        c.close()
    with get_conn(bench_db) as c2:
        names = index_names(c2)
    assert best_idx in names
    assert "idx_orders_customer" not in names


def test_params_are_seeded_and_nonempty(bconn):
    for eid in ("E1", "E2"):
        exp = EXPERIMENTS[eid]
        a = [exp.params(bconn, random.Random(1)) for _ in range(1)]
        b = [exp.params(bconn, random.Random(1)) for _ in range(1)]
        assert a == b
        rows = bconn.execute(exp.sql, a[0]).fetchall()
        assert rows


def test_summary_columns(bench_db, tmp_path):
    rb.main(["--only", "E1,E2", "--runs", "2", "--warmups", "1",
             "--db", bench_db, "--results-dir", str(tmp_path), "--scale-label", "T"])
    with open(tmp_path / "summary_T.csv", newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == ["experiment", "variant", "mean_ms", "median_ms", "speedup_vs_baseline"]
        rows = list(reader)
    assert {(r["experiment"], r["variant"]) for r in rows} >= {("E1", "none"), ("E2", "cat_price")}
    with open(tmp_path / "runs_T.csv", newline="") as f:
        assert csv.DictReader(f).fieldnames == ["experiment", "variant", "run", "execution_ms", "top_node", "param_class", "params"]
    assert (tmp_path / "summary_by_class_T.csv").exists()


def test_plans_runs_and_classes(bench_db, tmp_path):
    rb.main(["--only", "E1,E2", "--runs", "12", "--warmups", "1",
             "--db", bench_db, "--results-dir", str(tmp_path), "--scale-label", "T"])
    plans = tmp_path / "plans"
    e1 = (plans / "E1_btree_customer_date_heavy.txt").read_text()
    assert "Index Cond" in e1
    assert (plans / "E1_none_typical.txt").exists()
    assert "Index Cond" in (plans / "E2_cat_price.txt").read_text()
    with open(tmp_path / "runs_T.csv", newline="") as f:
        runs = list(csv.DictReader(f))
    assert {r["param_class"] for r in runs if r["experiment"] == "E1"} == {"heavy", "typical"}
    assert {r["param_class"] for r in runs if r["experiment"] == "E2"} == {"range"}
    assert all(r["params"] for r in runs)
    assert all("Scan" in r["top_node"] for r in runs)


def _plan_for(conn, exp_id, variant, seqscan_off=True):
    exp = EXPERIMENTS[exp_id]
    params = exp.params(conn, random.Random(157))
    conn.rollback()
    conn.autocommit = True
    conn.execute("SET jit = off")
    rb.apply_variant(conn, exp, variant)
    if seqscan_off:
        conn.execute("SET enable_seqscan = off")
    try:
        return rb.explain_text(conn, exp.sql, params), rb.explain(conn, exp.sql, params)["node_types"]
    finally:
        conn.execute("RESET enable_seqscan")
        rb.apply_variant(conn, exp, exp.best)


def test_btree_unused_for_infix(bconn):
    text, types = _plan_for(bconn, "E3", "btree_name")
    assert "Seq Scan" in types
    assert "idx_products_name" not in text


def test_trgm_used(bconn):
    text, types = _plan_for(bconn, "E3", "trgm_gin")
    assert "Bitmap Index Scan" in types
    assert "idx_products_name_trgm" in text


def test_hash_index_used(bconn):
    text, types = _plan_for(bconn, "E4", "hash_email")
    assert "Index Scan" in types
    assert "idx_cet_email_hash" in text


def test_index_sizes_and_merge(bench_db, tmp_path):
    args = ["--runs", "2", "--warmups", "1", "--db", bench_db,
            "--results-dir", str(tmp_path), "--scale-label", "T"]
    rb.main(["--only", "E1"] + args)
    rb.main(["--only", "E3,E4"] + args)
    with open(tmp_path / "summary_T.csv", newline="") as f:
        exps = {r["experiment"] for r in csv.DictReader(f)}
    assert exps == {"E1", "E3", "E4"}
    with open(tmp_path / "index_sizes.csv", newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == ["experiment", "variant", "index_name", "size_bytes"]
        sizes = {(r["experiment"], r["variant"]): int(r["size_bytes"]) for r in reader}
    assert sizes[("E3", "trgm_gin")] > 0
    assert sizes[("E4", "hash_email")] > 0
    assert ("E1", "btree_customer") in sizes


def test_e5_queries_agree(bconn):
    a = bconn.execute(EXPERIMENTS["E5_correlated"].sql).fetchall()
    b = bconn.execute(EXPERIMENTS["E5_join"].sql).fetchall()
    assert a and [r[0] for r in a] == [r[0] for r in b]
    assert [r[1] for r in a] == [r[1] for r in b]


E6_SCRATCH = "marketplace_test_e6"


@pytest.fixture(scope="module")
def e6_db(tmp_path_factory):
    """Own scratch DB at scale 0.05 so the planner sees a realistic table size."""
    out = tmp_path_factory.mktemp("e6_data")
    generate(0.05, 157, out)
    subprocess.run([f"{PG_BIN}/dropdb", "--if-exists", E6_SCRATCH], check=True)
    subprocess.run([f"{PG_BIN}/createdb", E6_SCRATCH], check=True)
    try:
        for path in sorted(glob.glob(os.path.join(ROOT, "sql", "0*.sql"))):
            if os.path.basename(path) == "04_experiment_indexes.sql":
                continue
            subprocess.run([f"{PG_BIN}/psql", "-q", "-v", "ON_ERROR_STOP=1", "-d", E6_SCRATCH, "-f", path], check=True)
        c = get_conn(E6_SCRATCH)
        load(c, out)
        c.commit()
        c.execute("ANALYZE")
        c.commit()
        c.close()
        yield E6_SCRATCH
    finally:
        subprocess.run([f"{PG_BIN}/dropdb", "--if-exists", E6_SCRATCH], check=True)


def test_e6_delivered_prefers_seqscan(e6_db):
    c = get_conn(e6_db)
    try:
        exp = EXPERIMENTS["E6"]
        c.autocommit = True
        c.execute("SET jit = off")
        rb.apply_variant(c, exp, "btree_status")
        text = rb.explain_text(c, exp.sql, ("delivered",))
        assert "Seq Scan" in text
        assert "idx_orders_status" in rb.explain_text(c, exp.sql, ("pending",))
        rb.apply_variant(c, exp, exp.best)
    finally:
        c.close()


def test_baseline_is_pk_only_and_demo_restored(bench_db, monkeypatch, tmp_path):
    exp = EXPERIMENTS["E1"]
    seen = {}
    real = rb.explain

    def spy(conn, sql, params):
        if "orders" not in seen:
            seen["orders"] = {r[0] for r in conn.execute(
                "select indexname from pg_indexes where schemaname = 'public' "
                "and tablename = 'orders'")}
        return real(conn, sql, params)

    c = get_conn(bench_db)
    try:
        # leave other experiments' demo indexes in place before the run
        c.autocommit = True
        rb.restore_demo(c)
        monkeypatch.setattr(rb, "explain", spy)
        rb.run_experiment(c, exp, runs=2, warmups=1, plans_dir=tmp_path)
        monkeypatch.setattr(rb, "explain", real)
        names = index_names(c)
    finally:
        c.close()
    assert seen["orders"] == {"orders_pkey"}  # first measured variant is "none"
    demo = {"idx_orders_customer_date", "idx_products_cat_price", "idx_products_name_trgm",
            "idx_orders_date_cov", "idx_order_items_product_cov", "idx_orders_pending"}
    assert demo <= names
    assert "idx_orders_customer" not in names and "idx_orders_status" not in names


def test_write_cost_rolls_back(bconn):
    demo = rb.WRITE_COST_DEMO_INDEXES
    ddl = {
        "idx_orders_customer_date": "orders (customer_id, order_date DESC)",
        "idx_orders_date_cov": "orders (order_date) INCLUDE (order_id, status)",
        "idx_orders_status": "orders (status)",
        "idx_orders_pending": "orders (status) WHERE status = 'pending'",
        "idx_order_items_product_cov": "order_items (product_id) INCLUDE (quantity, unit_price)",
    }
    bconn.autocommit = True
    for name in demo:
        bconn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {ddl[name]}")
    try:
        before = bconn.execute("select count(*) from orders").fetchone()[0]
        items_before = bconn.execute("select count(*) from order_items").fetchone()[0]
        observed = {}
        rows = rb.measure_write_cost(bconn, batch_orders=50, observed=observed)
        bconn.rollback()
        assert bconn.execute("select count(*) from orders").fetchone()[0] == before
        assert bconn.execute("select count(*) from order_items").fetchone()[0] == items_before
        assert [r["indexes"] for r in rows] == ["baseline", "demo"]
        assert all(r["rounds"] == 5 and r["min_ms_per_1k"] <= r["ms_per_1k_rows"] <= r["max_ms_per_1k"]
                   for r in rows)
        assert all(r["rows_inserted"] > 50 and r["total_ms"] > 0 for r in rows)
        assert not set(demo) & observed["baseline"]
        assert "orders_pkey" in observed["baseline"]
        assert set(demo) <= observed["demo"]
        assert set(demo) <= index_names(bconn)  # drops were rolled back
    finally:
        bconn.autocommit = True
        for name in demo:
            bconn.execute(f"DROP INDEX IF EXISTS {name}")


def test_storage_lists_indexes(bconn):
    rows = rb.measure_storage(bconn)
    tables = {r["object"] for r in rows if r["kind"] == "table"}
    assert tables == {"customers", "sellers", "categories", "products",
                      "orders", "order_items", "reviews"}
    assert all(r["bytes"] > 0 for r in rows)
    assert {r["object"] for r in rows if r["kind"] == "index"} >= {"orders_pkey", "order_items_pkey"}

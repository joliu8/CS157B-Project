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


def test_restores_best_on_error(bench_db, monkeypatch):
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
            rb.run_experiment(c, exp, runs=2, warmups=1)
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
        assert csv.DictReader(f).fieldnames == ["experiment", "variant", "run", "execution_ms", "top_node"]
    assert (tmp_path / "plans" / "E1_btree_customer_date.txt").exists()

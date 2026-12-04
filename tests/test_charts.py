import csv

from bench.make_charts import make_charts

EXPECTED = ["e1_times", "e2_times", "e3_times", "e4_times", "e5_times", "e6_times",
            "scalability", "index_sizes", "write_cost"]


def _write(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def _fixture(d):
    sm = ["experiment", "variant", "mean_ms", "median_ms", "speedup_vs_baseline"]
    rows = [
        ("E1", "none", 9, 9, 1), ("E1", "btree_customer_date", 0.03, 0.03, 300),
        ("E2", "none", 5, 5, 1), ("E2", "cat_price", 0.2, 0.2, 25),
        ("E3", "none", 19, 19, 1), ("E3", "trgm_gin", 0.6, 0.6, 30),
        ("E4", "none", 1, 1, 1), ("E4", "btree_email", 0.02, 0.02, 50),
        ("E5_correlated", "none", 9000, 9000, 1), ("E5_correlated", "covering", 400, 400, 20),
        ("E5_join", "none", 80, 80, 1), ("E5_join", "covering", 50, 50, 1.6),
        ("E6", "none", 20, 20, 1), ("E6", "partial_pending", 15, 15, 1.3),
    ]
    _write(d / "summary_M.csv", sm, rows)
    _write(d / "summary_S.csv", sm, [(e, v, m * .1, m * .1, s) for e, v, _, m, s in rows[:6]])
    _write(d / "summary_by_class_M.csv",
           ["experiment", "variant", "param_class", "mean_ms", "median_ms"],
           [("E6", "none", "delivered", 27, 27), ("E6", "none", "pending", 16, 16),
            ("E6", "partial_pending", "delivered", 27, 27),
            ("E6", "partial_pending", "pending", 1.4, 1.4)])
    _write(d / "scale_rows.csv", ["scale_label", "orders", "products"],
           [("S", 30000, 5000), ("M", 300000, 50000)])
    _write(d / "index_sizes.csv", ["experiment", "variant", "index_name", "size_bytes"],
           [("E1", "btree_customer_date", "idx_a", 9000000), ("E6", "partial_pending", "idx_b", 57344)])
    _write(d / "write_cost.csv", ["indexes", "rows_inserted", "total_ms", "ms_per_1k_rows", "min_ms_per_1k",
            "max_ms_per_1k", "rounds"],
           [("baseline", 20000, 370, 18.5, 17, 20, 5), ("demo", 20000, 470, 23.5, 22, 26, 5)])


def test_make_charts_writes_pngs(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    _fixture(results)
    make_charts(results)
    for name in EXPECTED:
        png = results / "figures" / f"{name}.png"
        assert png.exists() and png.stat().st_size > 1000, name

"""Benchmark harness: runs each experiment's query under every index variant."""
import argparse
import csv
import json
import random
import re
import statistics
from pathlib import Path

import psycopg

from bench.queries import EXPERIMENTS, Experiment
from db import get_conn

RESULTS_DIR = Path(__file__).resolve().parent.parent / "results"
RUN_FIELDS = ["experiment", "variant", "run", "execution_ms", "top_node", "param_class", "params"]
CLASS_FIELDS = ["experiment", "variant", "param_class", "mean_ms", "median_ms"]
SIZE_FIELDS = ["experiment", "variant", "index_name", "size_bytes"]
SUMMARY_FIELDS = ["experiment", "variant", "mean_ms", "median_ms", "speedup_vs_baseline"]


def _nodes(plan: dict):
    yield plan
    for child in plan.get("Plans", []):
        yield from _nodes(child)


def _format_plan(plan: dict, depth: int = 0) -> str:
    line = "  " * depth + ("-> " if depth else "") + plan["Node Type"]
    if "Index Name" in plan:
        line += f" using {plan['Index Name']}"
    if "Relation Name" in plan:
        line += f" on {plan['Relation Name']}"
    line += f"  (actual time={plan.get('Actual Total Time')} rows={plan.get('Actual Rows')})"
    return "\n".join([line] + [_format_plan(c, depth + 1) for c in plan.get("Plans", [])])


def explain(conn: psycopg.Connection, sql: str, params: tuple) -> dict:
    """Run EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) and summarise the result."""
    row = conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0]
    doc = row if isinstance(row, list) else json.loads(row)
    top = doc[0]
    plan = top["Plan"]
    return {
        "execution_ms": float(top["Execution Time"]),
        "plan_text": _format_plan(plan) + f"\nExecution Time: {top['Execution Time']} ms",
        "node_types": [n["Node Type"] for n in _nodes(plan)],
        "shared_hit": plan.get("Shared Hit Blocks", 0),
        "shared_read": plan.get("Shared Read Blocks", 0),
    }


def explain_text(conn: psycopg.Connection, sql: str, params: tuple) -> str:
    """Standard EXPLAIN (ANALYZE, BUFFERS) text output."""
    rows = conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql, params).fetchall()
    return "\n".join(r[0] for r in rows)


def _scan_node(node_types: list[str]) -> str:
    """First scan node in the plan (Seq Scan, Index Scan, Bitmap Heap Scan, ...)."""
    return next((n for n in node_types if "Scan" in n), node_types[0])


def _tables(exp: Experiment) -> set[str]:
    """Tables touched by the experiment's index DDL (all variants)."""
    found = set()
    for v in exp.variants:
        for stmt in v.create:
            found.add(stmt.split(" ON ")[1].split()[0])
    return found


def apply_variant(conn: psycopg.Connection, exp: Experiment, name: str) -> None:
    """Drop every variant's indexes, create the named one, then ANALYZE."""
    target = next(v for v in exp.variants if v.name == name)
    for stmt in exp.setup:
        conn.execute(stmt)
    for v in exp.variants:
        for stmt in v.drop:
            conn.execute(stmt)
    for stmt in target.create:
        conn.execute(stmt)
    for table in sorted(_tables(exp)):
        conn.execute(f"ANALYZE {table}")


def index_sizes(conn: psycopg.Connection, exp: Experiment, name: str) -> list[dict]:
    """Size in bytes of each index the named variant creates."""
    target = next(v for v in exp.variants if v.name == name)
    out = []
    for stmt in target.create:
        idx = re.search(r"CREATE INDEX (\w+)", stmt).group(1)
        size = conn.execute("select pg_relation_size(%s::regclass)", (idx,)).fetchone()[0]
        out.append({"experiment": exp.id, "variant": name, "index_name": idx, "size_bytes": size})
    return out


def run_experiment(conn: psycopg.Connection, exp: Experiment, runs: int = 30,
                   warmups: int = 3, seed: int = 157,
                   plans_dir: Path | None = None,
                   sizes: list[dict] | None = None) -> list[dict]:
    """Measure every variant of exp; the best variant is restored afterwards."""
    plans_dir = Path(plans_dir) if plans_dir else RESULTS_DIR / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    conn.rollback()
    prev_autocommit = conn.autocommit
    conn.autocommit = True
    rows: list[dict] = []
    try:
        conn.execute("SET jit = off")
        rng = random.Random(seed)
        for stmt in exp.setup:
            conn.execute(stmt)
        classed = exp.classed_params or (lambda c, r: (exp.params(c, r), "all"))
        # same parameter sequence for every variant so they are comparable
        draws = [classed(conn, rng) for _ in range(warmups + runs)]
        classes = {cls for _, cls in draws[warmups:]}
        for variant in exp.variants:
            apply_variant(conn, exp, variant.name)
            if sizes is not None:
                sizes.extend(index_sizes(conn, exp, variant.name))
            for p, _ in draws[:warmups]:
                explain(conn, exp.sql, p)
            sample: dict[str, tuple] = {}
            for i, (p, cls) in enumerate(draws[warmups:], start=1):
                res = explain(conn, exp.sql, p)
                sample.setdefault(cls, p)
                rows.append({
                    "experiment": exp.id,
                    "variant": variant.name,
                    "run": i,
                    "execution_ms": res["execution_ms"],
                    "top_node": _scan_node(res["node_types"]),
                    "param_class": cls,
                    "params": str(p),
                })
            for cls, p in sample.items():
                suffix = f"_{cls}" if len(classes) > 1 else ""
                (plans_dir / f"{exp.id}_{variant.name}{suffix}.txt").write_text(
                    f"-- params: {p}\n" + explain_text(conn, exp.sql, p) + "\n")
    finally:
        try:
            conn.rollback()
            conn.autocommit = True
            apply_variant(conn, exp, exp.best)
        finally:
            conn.autocommit = prev_autocommit
    return rows


def summarize(rows: list[dict]) -> list[dict]:
    out = []
    for exp_id in dict.fromkeys(r["experiment"] for r in rows):
        by_variant: dict[str, list[float]] = {}
        for r in rows:
            if r["experiment"] == exp_id:
                by_variant.setdefault(r["variant"], []).append(r["execution_ms"])
        base = statistics.mean(by_variant["none"]) if "none" in by_variant else None
        for variant, times in by_variant.items():
            mean = statistics.mean(times)
            out.append({
                "experiment": exp_id,
                "variant": variant,
                "mean_ms": round(mean, 3),
                "median_ms": round(statistics.median(times), 3),
                "speedup_vs_baseline": round(base / mean, 2) if base else "",
            })
    return out


def summarize_by_class(rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[float]] = {}
    for r in rows:
        groups.setdefault((r["experiment"], r["variant"], r["param_class"]), []).append(r["execution_ms"])
    return [{"experiment": e, "variant": v, "param_class": c,
             "mean_ms": round(statistics.mean(t), 3), "median_ms": round(statistics.median(t), 3)}
            for (e, v, c), t in groups.items()]


def _write_csv(path: Path, fields: list[str], rows: list[dict], ran: list[str] | None = None) -> None:
    """Write rows; with `ran`, keep existing rows of experiments not in `ran`."""
    if ran is not None and path.exists():
        with open(path, newline="") as f:
            kept = [r for r in csv.DictReader(f) if r["experiment"] not in ran]
        rows = sorted(kept + rows, key=lambda r: r["experiment"])
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only", help="comma-separated experiment ids, e.g. E1,E2")
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--warmups", type=int, default=3)
    ap.add_argument("--scale-label", default="M")
    ap.add_argument("--db", default=None)
    ap.add_argument("--results-dir", default=str(RESULTS_DIR))
    args = ap.parse_args(argv)

    ids = args.only.split(",") if args.only else list(EXPERIMENTS)
    unknown = [i for i in ids if i not in EXPERIMENTS]
    if unknown:
        ap.error(f"unknown experiment(s): {', '.join(unknown)}")

    results = Path(args.results_dir)
    results.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    sizes: list[dict] = []
    with get_conn(args.db) as conn:
        for i in ids:
            print(f"Running {i}: {EXPERIMENTS[i].title}")
            rows += run_experiment(conn, EXPERIMENTS[i], runs=args.runs,
                                   warmups=args.warmups, plans_dir=results / "plans", sizes=sizes)
    summary = summarize(rows)
    _write_csv(results / f"runs_{args.scale_label}.csv", RUN_FIELDS, rows, ids)
    _write_csv(results / f"summary_{args.scale_label}.csv", SUMMARY_FIELDS, summary, ids)
    _write_csv(results / f"summary_by_class_{args.scale_label}.csv", CLASS_FIELDS,
               summarize_by_class(rows), ids)
    _write_csv(results / "index_sizes.csv", SIZE_FIELDS, sizes, ids)
    for s in summary:
        print(s)


if __name__ == "__main__":
    main()

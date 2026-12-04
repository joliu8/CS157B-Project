"""Render result charts from results/*.csv into results/figures/*.png."""
import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

RESULTS_DIR = Path(__file__).resolve().parent.parent / "results"
DPI = 150
SHADES = ["0.92", "0.7", "0.45", "0.25"]
HATCHES = ["", "//", "xx", ".."]
BEST = {"E1": "btree_customer_date", "E2": "cat_price", "E3": "trgm_gin"}
SCALE_ROWS_COL = {"E1": "orders", "E2": "products", "E3": "products"}
TITLES = {
    "E1": "E1: order history lookup",
    "E2": "E2: category + price range",
    "E3": "E3: product name substring search",
    "E4": "E4: customer email lookup, hash vs B-tree",
    "E5": "E5: top-sellers report, covering index",
    "E6": "E6: orders by status, partial index",
}


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _style(i: int) -> dict:
    return dict(color=SHADES[i % len(SHADES)], hatch=HATCHES[i % len(HATCHES)],
                edgecolor="black", linewidth=0.8)


def _fmt(v: float) -> str:
    return f"{v:.3g}" if v < 1000 else f"{v:,.0f}"


def _logy_if_wide(ax, values) -> None:
    pos = [v for v in values if v > 0]
    if pos and max(pos) / min(pos) > 100:
        ax.set_yscale("log")
        ax.set_ylabel(ax.get_ylabel() + " (log scale)")


def _label_bars(ax, bars, values) -> None:
    for b, v in zip(bars, values):
        ax.annotate(f"{_fmt(v)} ms", (b.get_x() + b.get_width() / 2, v),
                    xytext=(0, 3), textcoords="offset points",
                    ha="center", va="bottom", fontsize=8)


def _save(fig, out: Path, name: str) -> Path:
    path = out / name
    fig.tight_layout()
    fig.savefig(path, dpi=DPI)
    plt.close(fig)
    return path


def _simple_bars(labels, values, title, out, name, xlabel="Variant"):
    fig, ax = plt.subplots(figsize=(7, 4.5))
    bars = ax.bar(range(len(labels)), values,
                  **{k: v for k, v in _style(0).items() if k == "edgecolor"})
    for i, b in enumerate(bars):
        b.set_facecolor(SHADES[i % len(SHADES)])
        b.set_hatch(HATCHES[i % len(HATCHES)])
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=15, ha="right")
    ax.set_xlabel(xlabel)
    ax.set_ylabel("Median execution time (ms)")
    ax.set_title(title)
    _logy_if_wide(ax, values)
    ax.margins(y=0.15)
    _label_bars(ax, bars, values)
    return _save(fig, out, name)


def _grouped_bars(groups, series, values, title, out, name, xlabel, legend_title):
    """values[(group, series)] -> ms."""
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    width = 0.8 / len(series)
    allv = []
    for j, s in enumerate(series):
        xs = [i + (j - (len(series) - 1) / 2) * width for i in range(len(groups))]
        vs = [values[(g, s)] for g in groups]
        allv += vs
        bars = ax.bar(xs, vs, width, label=s, **_style(j))
        _label_bars(ax, bars, vs)
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels(groups)
    ax.set_xlabel(xlabel)
    ax.set_ylabel("Median execution time (ms)")
    ax.set_title(title)
    _logy_if_wide(ax, allv)
    ax.margins(y=0.15)
    ax.legend(title=legend_title, fontsize=8)
    return _save(fig, out, name)


def times_charts(results: Path, out: Path) -> list[Path]:
    summary = read_csv(results / "summary_M.csv")
    by_class = read_csv(results / "summary_by_class_M.csv")
    med = {(r["experiment"], r["variant"]): float(r["median_ms"]) for r in summary}
    paths = []
    for exp in ("E1", "E2", "E3", "E4"):
        rows = [(r["variant"], float(r["median_ms"])) for r in summary
                if r["experiment"] == exp]
        paths.append(_simple_bars([v for v, _ in rows], [m for _, m in rows],
                                  TITLES[exp] + ", scale M", out, f"{exp.lower()}_times.png"))
    queries = {"E5_correlated": "correlated subquery", "E5_join": "join rewrite"}
    values = {(label, v): med[(e, v)] for e, label in queries.items()
              for v in ("none", "covering")}
    paths.append(_grouped_bars(list(queries.values()), ["none", "covering"], values,
                               TITLES["E5"] + ", scale M", out, "e5_times.png",
                               "Query form", "Index"))
    e6 = [r for r in by_class if r["experiment"] == "E6"]
    variants = list(dict.fromkeys(r["variant"] for r in e6))
    statuses = list(dict.fromkeys(r["param_class"] for r in e6))
    values = {(r["param_class"], r["variant"]): float(r["median_ms"]) for r in e6}
    paths.append(_grouped_bars(statuses, variants, values, TITLES["E6"] + ", scale M", out,
                               "e6_times.png", "Order status filter", "Variant"))
    return paths


def scalability_chart(results: Path, out: Path) -> Path:
    rows = {r["scale_label"]: r for r in read_csv(results / "scale_rows.csv")}
    summaries = {}
    for label in rows:
        f = results / f"summary_{label}.csv"
        if f.exists():
            summaries[label] = {(r["experiment"], r["variant"]): float(r["median_ms"])
                                for r in read_csv(f)}
    labels = sorted(summaries, key=lambda k: int(rows[k]["orders"]))
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.2))
    for ax, exp in zip(axes, ("E1", "E2", "E3")):
        col = SCALE_ROWS_COL[exp]
        xs = [int(rows[k][col]) for k in labels]
        for variant, marker, ls in (("none", "o", "--"), (BEST[exp], "s", "-")):
            ys = [summaries[k][(exp, variant)] for k in labels]
            ax.plot(xs, ys, marker=marker, linestyle=ls, color="black",
                    mfc="white" if variant == "none" else "black",
                    label="no index" if variant == "none" else variant)
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xticks(xs)
        none = [summaries[k][(exp, "none")] for k in labels]
        best = [summaries[k][(exp, BEST[exp])] for k in labels]
        ax.set_xticklabels(
            [f"{x:,} ({k})\nnone {_fmt(a)} ms\nbest {_fmt(b)} ms"
             for x, k, a, b in zip(xs, labels, none, best)], fontsize=7)
        ax.minorticks_off()
        ax.set_xlabel(f"{col} rows (scale)")
        ax.set_ylabel("Median execution time (ms, log)")
        ax.set_title(exp)
        ax.margins(x=0.2, y=0.2)
        ax.legend(fontsize=8)
    fig.suptitle("Scalability: median query time vs table size, no index vs best index")
    return _save(fig, out, "scalability.png")


EXP_STYLES = [("0.95", ""), ("0.75", "//"), ("0.55", "\\\\"), ("0.35", "xx"),
              ("0.85", ".."), ("0.2", "++")]


def index_sizes_chart(results: Path, out: Path) -> Path:
    seen, rows = set(), []
    for r in read_csv(results / "index_sizes.csv"):
        if r["index_name"] in seen:
            continue
        seen.add(r["index_name"])
        rows.append((r["experiment"].split("_")[0], r["index_name"],
                     int(r["size_bytes"]) / 1024))
    rows.reverse()
    exps = sorted({e for e, _, _ in rows})
    fig, ax = plt.subplots(figsize=(8.5, 0.4 * len(rows) + 2.2))
    bars = ax.barh([n for _, n, _ in rows], [s for _, _, s in rows], edgecolor="black")
    for b, (e, _, size) in zip(bars, rows):
        shade, hatch = EXP_STYLES[exps.index(e) % len(EXP_STYLES)]
        b.set_facecolor(shade)
        b.set_hatch(hatch)
        ax.annotate(f"{size:,.0f} KB", (size, b.get_y() + b.get_height() / 2),
                    xytext=(3, 0), textcoords="offset points", va="center", fontsize=8)
    handles = [plt.Rectangle((0, 0), 1, 1, facecolor=EXP_STYLES[i % len(EXP_STYLES)][0],
                             hatch=EXP_STYLES[i % len(EXP_STYLES)][1], edgecolor="black")
               for i in range(len(exps))]
    ax.legend(handles, exps, title="Experiment", loc="upper right", fontsize=8)
    ax.set_xscale("log")
    ax.set_xlabel("Index size (KB, log scale)")
    ax.set_ylabel("Index")
    ax.set_title("Index sizes at scale M")
    ax.margins(x=0.2)
    return _save(fig, out, "index_sizes.png")


def write_cost_chart(results: Path, out: Path) -> Path:
    rows = read_csv(results / "write_cost.csv")
    labels = [r["indexes"] for r in rows]
    med = [float(r["ms_per_1k_rows"]) for r in rows]
    lo = [m - float(r["min_ms_per_1k"]) for m, r in zip(med, rows)]
    hi = [float(r["max_ms_per_1k"]) - m for m, r in zip(med, rows)]
    n = rows[0]["rows_inserted"]
    rounds = rows[0]["rounds"]
    fig, ax = plt.subplots(figsize=(6, 4.8))
    bars = ax.bar(labels, med, yerr=[lo, hi], capsize=6, edgecolor="black", width=0.5)
    for i, b in enumerate(bars):
        b.set_facecolor(SHADES[i % len(SHADES)])
        b.set_hatch(HATCHES[i % len(HATCHES)])
        ax.text(b.get_x() + b.get_width() / 2, med[i] / 2, f"median\n{med[i]:.1f} ms",
                ha="center", va="center", fontsize=9,
                bbox=dict(facecolor="white", edgecolor="none", pad=2))
    by = dict(zip(labels, med))
    if "baseline" in by and "demo" in by:
        ratio = by["demo"] / by["baseline"]
        note = (f"demo indexes cost {ratio:.2f}x the baseline insert time" if ratio > 1
                else "demo not slower than baseline in this run (within noise)")
    else:
        note = ""
    ax.set_xlabel(f"Index set ({int(n):,} rows inserted per batch)")
    ax.set_ylabel("Insert time (ms per 1,000 rows)")
    ax.set_title(f"Write cost: median of {rounds} rounds, bars show min to max\n{note}",
                 fontsize=10)
    ax.margins(y=0.2)
    return _save(fig, out, "write_cost.png")


def make_charts(results: Path, out: Path | None = None) -> list[Path]:
    results = Path(results)
    out = Path(out) if out else results / "figures"
    out.mkdir(parents=True, exist_ok=True)
    paths = times_charts(results, out)
    if (results / "scale_rows.csv").exists():
        paths.append(scalability_chart(results, out))
    paths.append(index_sizes_chart(results, out))
    paths.append(write_cost_chart(results, out))
    return paths


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results-dir", default=str(RESULTS_DIR))
    ap.add_argument("--out-dir", default=None)
    args = ap.parse_args(argv)
    for p in make_charts(Path(args.results_dir), args.out_dir):
        print(p)


if __name__ == "__main__":
    main()

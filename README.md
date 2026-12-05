# E-commerce Marketplace: Query Optimization & Indexing

CS 157B final project. The full write-up is in [report/report.md](report/report.md).

## Project objective

Measure how PostgreSQL indexes change query performance on a synthetic e-commerce
marketplace database. The project has a normalized (3NF) schema with views and a stored
function, a seeded data generator, six controlled before/after experiments (B-tree,
composite, trigram GIN, hash, covering and partial indexes) measured with
`EXPLAIN (ANALYZE)`, storage and write-cost measurements, a scalability comparison, and a
Streamlit app (Shop, Seller Dashboard, Performance Lab) that shows the effect of indexes live.

## Software requirements

- macOS or Linux with a shell (bash)
- PostgreSQL 16 with the `pg_trgm` contrib extension (the `postgresql@16` Homebrew
  package includes it). macOS with Homebrew PostgreSQL 16 is the supported setup. The
  path `/opt/homebrew/opt/postgresql@16/bin` is hardcoded in three places: the PATH line
  in `setup.sh`, the PATH line in `bench/scalability.sh`, and `PG_BIN` in
  `tests/conftest.py` (which `tests/test_bench.py` imports). On other installs, edit all three.
- Python 3.12 or newer
- Python packages from `requirements.txt` (psycopg 3, Faker, pandas, matplotlib, Streamlit, pytest)

## Database setup

Start PostgreSQL (for example `brew services start postgresql@16`), then from the repo root:

```bash
python3 -m venv .venv                      # Python 3.12+
.venv/bin/pip install -r requirements.txt
./setup.sh                                 # creates database "marketplace" at scale M
```

`setup.sh` creates the database, applies `sql/01_schema.sql`, `sql/02_views.sql`,
`sql/03_functions.sql` and `sql/04_experiment_indexes.sql`, then generates and loads the
data with seed 157.

```
./setup.sh [--scale N] [--reset] [--indexes-only]
```

| Option | Meaning |
|---|---|
| `--scale N` | S = 0.1 (about 30k orders), M = 1.0 (about 300k orders, the default; used by the app and the report), L = 3.33 (about 999k orders) |
| `--reset` | drop and recreate the database; without it, `setup.sh` stops if the database already exists |
| `--indexes-only` | only (re)apply the demo indexes in `sql/04_experiment_indexes.sql` and run `ANALYZE` |

The target database is `$PGDATABASE` (default `marketplace`), for example
`PGDATABASE=marketplace_demo ./setup.sh --scale 0.1`. The app, tests and benchmarks use the
same variable, so export it once if you use a different name.

Sample data: `data/sample/` holds the first 1,000 rows of each table as CSV. The full
dataset is regenerated from the seed by `setup.sh`.

## How to execute

All commands run from the repo root.

**Tests** (they use their own scratch databases `marketplace_test`, `marketplace_test_bench` and
`marketplace_test_e6`, which they drop and recreate):

```bash
.venv/bin/pytest -q
```

**Benchmarks:**

```bash
.venv/bin/python -m bench.run_benchmarks                 # all experiments E1-E6 plus extras
.venv/bin/python -m bench.run_benchmarks --only E1,E2 --results-dir /tmp/bench_out   # a subset (no extras)
```

Warning: without `--results-dir`, a run writes into `results/` and overwrites the committed
CSVs and plans that the report cites. Point `--results-dir` somewhere else when experimenting.

Options: `--only IDS`, `--runs N` (default 30), `--warmups N` (default 3),
`--scale-label LABEL` (default M; names the output files), `--db NAME` (default `$PGDATABASE`),
`--no-extras`, `--results-dir DIR` (default `results/`).

- Each experiment drops the demo indexes, measures the no-index baseline, then each index
  variant (3 warm-ups, then 30 measured runs with seeded parameters, `jit = off`), and
  restores the demo indexes afterwards.
- The storage and write-cost extras (`storage.csv`, `write_cost.csv`) run only on a full
  run without `--only`.
- A full run at scale M takes roughly 10-15 minutes, mostly because the unindexed
  `E5_correlated` query takes about 92 s per run (1 warm-up plus 5 runs is about 9 minutes
  by itself). Use `--only` or `--runs` to shorten it. All timings here are approximate.
- Output goes to `results/`: `runs_*.csv`, `summary_*.csv`, `summary_by_class_*.csv`,
  `index_sizes.csv`, `storage.csv`, `write_cost.csv` and one plan text file per variant in
  `results/plans/`.
- The committed `results/` came from `bench/scalability.sh` at scales S, M and L with
  seed 157. The app and the report use scale M.
- `customers_email_test` is a helper table created by the benchmark for experiment E4 (hash
  vs B-tree on email). It is not part of the application schema.

**Scalability** (E1-E3 at S and L, then a full run at M; it resets `$PGDATABASE` several
times; it takes roughly 20-30 minutes including the data loads):

```bash
bench/scalability.sh
```

**Charts** (reads `results/*.csv`, writes `results/figures/*.png`). The charts need the
scale-M summaries from a full benchmark run (`summary_M.csv`, `summary_by_class_M.csv`,
`index_sizes.csv`, `write_cost.csv`); the committed `results/` already has them, so this
command works as is, and fails with a missing-file error on a results directory from an
`--only` run:

```bash
.venv/bin/python -m bench.make_charts [--results-dir DIR] [--out-dir DIR]
```

**App** (uses `$PGDATABASE`, default `marketplace`):

```bash
.venv/bin/streamlit run app/Home.py
```

Open http://localhost:8501. Pages: Home (table row counts), Shop (search, product reviews, place
orders, with query timings), Seller Dashboard, and Performance Lab (toggle an index on or
off and compare plans and timings live).

## Repo map

```
setup.sh              create, load and index the database
db.py                 connection helper
sql/                  01 schema, 02 views, 03 functions, 04 experiment indexes
data/generate.py      seeded data generator; data/sample/ holds a small CSV sample
bench/                benchmark runner, query definitions, charts, scalability script
app/                  Streamlit app (Home.py and pages/)
tests/                pytest suite
results/              benchmark CSVs, query plans, charts
report/               project report, ER diagram, screenshots
docs/                 ER diagram notes
CONTRIBUTIONS.md      contribution statement
```

## Team member responsibilities

This is a solo project. Joyce Liu did all of the work: schema design, data generation,
benchmarks and analysis, the Streamlit app, tests and the report. See
[CONTRIBUTIONS.md](CONTRIBUTIONS.md).

## Future enhancements

- Re-run the experiments on other hardware and with a cold cache.
- Compare other index types (BRIN, GiST) and partitioning.
- Add concurrent-load benchmarks to study lock contention and index maintenance cost.
- Add authentication and a customer-facing order history to the app.
- Try a PostgreSQL major-version comparison.

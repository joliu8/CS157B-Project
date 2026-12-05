---
title: "E-commerce Marketplace: Query Optimization & Indexing"
subtitle: "CS 157B Final Project Report"
author: "Joyce Liu"
date: "December 2026"
geometry: margin=1in
fontsize: 11pt
---

# 1. Overview

This project builds a small online marketplace database in PostgreSQL 16 and uses it to
measure how indexes and query rewrites change query performance. The database holds
customers, sellers, a category tree, products, orders, order lines and reviews. A seeded
Python generator fills it with skewed synthetic data (300,000 orders and 899,577 order
lines at the default scale), and a benchmark harness runs six controlled experiments, each
comparing a realistic shop query with and without a candidate index.

A Streamlit app on top has a Shop page (search, filters, reviews, placing orders through a
stored function), a Seller Dashboard, and a Performance Lab that runs an experiment query
with its index on or off and shows time and plan side by side.

The four advanced topics covered are **B+-tree indexing**, **hash indexing**, **query
optimization and execution plans**, and **performance benchmarking**.

Everything is reproducible: `./setup.sh` loads the database, `python -m
bench.run_benchmarks` regenerates the CSVs and plans, `bench/scalability.sh` runs the S/M/L
comparison and `python -m bench.make_charts` draws the figures. All benchmark numbers are
copied from the files in `results/`; the base row counts and category tree come from
`data/generate.py`, and the few facts taken from read-only queries on the live database
(sections 7.7 and 13) or from the app (section 8) are marked where they appear.

# 2. Problem statement

An online shop runs the same few queries all day: order history, a category page with a
price filter, keyword search, login by email, a "top sellers" report and lists of orders by
status. With only primary keys each becomes a full table scan as tables grow. Indexes fix
that, but they take space, slow down inserts, and are not always used. I wanted measured
answers to which index helps each query and why, whether column order, index type and
query form matter, when the planner ignores an index, and what indexes cost as tables grow.

# 3. Database design

## 3.1 Schema and ER diagram

The schema (`sql/01_schema.sql`) has seven tables. All primary keys are
`BIGINT GENERATED ALWAYS AS IDENTITY`, except `order_items`, whose key is the composite
`(order_id, product_id)`.

<p align="center"><img src="er_diagram.png" width="50%" alt="ER diagram (source: `report/er_diagram.mmd`, same as `docs/e"></p>

<p align="center"><em>ER diagram (source: `report/er_diagram.mmd`, same as `docs/er_diagram.md`).</em></p>

Constraints enforce business rules in the database: `price > 0`, `stock >= 0`,
`quantity > 0`, `rating BETWEEN 1 AND 5`, a `CHECK` on the five order statuses, `UNIQUE`
emails and category names, and `UNIQUE (product_id, customer_id)` on reviews. Foreign keys
use `ON DELETE RESTRICT`. `categories.parent_id` gives a two-level tree (8 parents and
42 leaves, 50 in total, from `CATEGORIES` in `data/generate.py`). The **baseline schema has only the indexes created for PRIMARY
KEY and UNIQUE constraints**; all experiment indexes live in
`sql/04_experiment_indexes.sql`, so "without index" is the default state.

On top sit two views and a function. `v_product_catalog` joins products with seller,
category and rating summary (the Shop page queries it); `v_seller_sales` gives per-seller
orders, units and revenue without cancelled orders. `place_order(customer_id, items JSONB)`
validates the items, inserts the order, locks the product rows with `SELECT ... FOR UPDATE`
in `product_id` order (so concurrent orders cannot deadlock), checks stock, copies the
current price into `order_items.unit_price` and decrements stock; any failure rolls the
whole order back.

## 3.2 Normalization

Every table is in 3NF: each non-key attribute depends on the whole key and only on the key,
and customer, seller and category facts live in their own tables, so there are no
transitive dependencies. There is no `sellers.rating_avg` column; ratings are derived from
`reviews` in a view, which avoids an update anomaly. `order_items.unit_price` is not a
redundant copy of `products.price`: it is the price at the time of purchase, a fact about
the order line that must not change when the product's price does, so it depends on
`(order_id, product_id)`.

## 3.3 Data

`data/generate.py` writes CSVs with a fixed seed (157) and loads them with `COPY`, then runs
`ANALYZE`. A `--scale` flag multiplies the base counts (`BASE` in `data/generate.py`). At
the default scale M there are
20,000 customers, 1,000 sellers, 50 categories, 50,000 products, 300,000 orders, 899,577
order lines and 100,000 reviews.

The data is skewed on purpose so the planner has realistic decisions to make: product
popularity is Zipf-like (a few bestsellers dominate `order_items`), customer activity is
skewed (some heavy buyers, many occasional ones), order status is about 80% delivered,
8% shipped, 5% paid, 2% pending and 5% cancelled, prices are log-normal per category, and
order dates span three years. Product names are built from adjective + noun + category word
lists, with "Lamp" as a deliberately rare noun so that a search for "lamp" returns a few
hundred rows.

# 4. System architecture

`setup.sh` creates the database (it refuses to touch an existing one without `--reset`),
loads the SQL files and data at `--scale`, and applies the demo indexes. `bench/queries.py`
defines each experiment as data (SQL, parameter sampler, index variants with their create
and drop DDL), and `bench/run_benchmarks.py` runs them and writes the per-run CSV, the
summaries, index sizes, storage, write cost and one text plan per variant. The app uses one
shared autocommit connection and runs all SQL through `app/data_access.py` with bound
parameters; search text is escaped for `%`, `_` and `\` so it matches literally. After
setup and after every benchmark run the database is in the **demo state**, with the best
index of each experiment installed, so the Shop page behaves like a tuned shop.

The Performance Lab's "index off" mode runs `BEGIN; DROP INDEX ...; EXPLAIN ANALYZE
<query>; ROLLBACK`, so the database is never left changed; an in-process lock keeps other
pages' queries out of that temporary drop.

<p align="center"><img src="screenshots/shop_search_lamp.png" width="48%" alt="Shop page: searching lamp uses the trigram index through `"></p>

<p align="center"><em>Shop page: searching "lamp" uses the trigram index through `v_product_catalog`. The home page (`screenshots/home.png`) shows live row counts.</em></p>

# 5. Techniques and how they improve the system

**B+-tree indexes.** PostgreSQL's default index keeps sorted keys in linked leaf pages
under a shallow tree, so a lookup is a few page reads and a range is one descent plus a
walk along the leaves. A composite index `(a, b)` is sorted by `a` then `b`, so it serves
equality on `a` plus a range or ordering on `b`. `INCLUDE` adds non-key columns to the
leaves so a query can run as an **index-only scan**. B-trees serve E1, E2, E4, E5 and E6 here; they make order history 333x faster (9.863 → 0.030 ms), which is what keeps the Shop and order pages interactive.

**Hash indexes** store a hash of the key in buckets: an equality lookup reads one bucket
page with no tree to descend, but they cannot answer ranges, `ORDER BY` or prefixes, or
enforce `UNIQUE` (E4). Here hash was the fastest equality probe (3.6 µs vs 13.4 µs), but it was not adopted because it cannot enforce UNIQUE. Two supporting types also appear: **GIN trigram** indexes
(`pg_trgm`, E3) index every three-character substring so `ILIKE '%word%'` can use an
index, and **partial indexes** (E6) cover only rows matching a predicate.

**Query optimization and execution plans.** The cost-based planner picks the cheapest plan
from table statistics, so `ANALYZE` after each index change matters. `EXPLAIN (ANALYZE,
BUFFERS)` shows the chosen plan, actual rows and time per node, and pages touched; every
result below is explained from its plan. The two levers measured are adding the right
index and rewriting the query (E5). **Performance benchmarking** (section 6)
backs every index in the demo state with repeated measurements, including its costs.

# 6. Benchmark method

- **Settings:** `jit = off` (JIT adds variable start-up time), `statement_timeout = 600s`,
  parallel workers at the default.
- **Timing:** `Execution Time` from `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`, in
  milliseconds (ms). It excludes network and client time.
- **Runs:** 3 warm-ups, then **30 timed runs** per variant, warm cache (the saved plans
  show only shared-buffer hits). E5 uses 1 warm-up and 5 runs, because the unindexed
  correlated query takes about 90 s per run.
- **Parameters:** each timed run uses a different parameter drawn once per experiment with
  seed 157, so every variant sees the identical list. E1 draws half its customers from the
  50 heaviest buyers ("heavy" vs "typical"); E6 draws "delivered" or "pending" equally.
  Per-class results are in `summary_by_class_M.csv`.
- **Baseline isolation:** before each experiment every candidate index of every experiment
  is dropped (only PK/UNIQUE remain), the variant's index is created and the tables are
  `ANALYZE`d. The demo indexes are restored in a `finally` block afterwards.
- **Machine:** one Apple Silicon laptop, PostgreSQL 16 (Homebrew), default configuration.
  Absolute times depend on the machine; ratios and plans are the point.

Unless noted, results are at scale M. "Speedup" is baseline mean divided by variant mean,
taken from `summary_M.csv`, which divides unrounded means; for times under 0.1 ms,
dividing the rounded table values can give a different ratio. Bar charts for every
experiment are in `results/figures/` (`e1_times.png` to `e6_times.png`, `write_cost.png`,
`index_sizes.png`); only the scalability chart is reproduced here.
Plan excerpts come from one extra `EXPLAIN (ANALYZE, BUFFERS)` run made after the timed runs, so their times differ slightly from the table means.

# 7. Results

## 7.1 E1: Order history (B+-tree, index that also sorts)

Query: `select order_id, order_date, status from orders where customer_id = $1 order by
order_date desc limit 50`.

| Variant | Mean (ms) | Median (ms) | Speedup |
|---|---:|---:|---:|
| none | 9.863 | 9.782 | 1.0 |
| btree `orders(customer_id)` | 0.130 | 0.037 | 75.99 |
| btree `orders(customer_id, order_date DESC)` | 0.030 | 0.030 | 333.97 |

Chart: `results/figures/e1_times.png`.

By class (mean ms, none / single-column / composite): heavy buyers 9.855 / 0.268 / 0.032,
typical customers 9.870 / 0.024 / 0.027.

Plans for one heavy customer (586 orders): none, single-column, composite.

```
none:  Limit -> Gather Merge -> Sort -> Parallel Seq Scan on orders
         Rows Removed by Filter: 149707 (loops=2)                           9.893 ms
cust:  Limit -> Sort (top-N heapsort) -> Bitmap Heap Scan (rows=586)
         -> Bitmap Index Scan using idx_orders_customer                     0.309 ms
cust_date: Limit -> Index Scan using idx_orders_customer_date (rows=50)     0.022 ms
```

**Why.** Without an index every lookup scans all 300,000 orders, so every customer costs
about 9.8 ms. The single-column index finds the customer's rows but must fetch all of them
and sort before `LIMIT 50`: cheap for a typical customer (0.024 ms), 0.268 ms for a heavy
buyer with hundreds of orders. The composite index keeps each customer's orders sorted by
date descending, so the plan has no Sort node: it reads the first 50 entries and stops. Its
heavy-buyer time (0.032 ms) is therefore close to its typical time, and it is the demo
index.

## 7.2 E2: Composite index column order

Query: `select product_id, name, price from products where category_id = $1 and price
between $2 and $3`.

| Variant | Mean (ms) | Median (ms) | Speedup |
|---|---:|---:|---:|
| none | 5.210 | 5.332 | 1.0 |
| btree `(category_id, price)` | 0.204 | 0.229 | 25.52 |
| btree `(price, category_id)` | 0.839 | 0.681 | 6.21 |

Chart: `results/figures/e2_times.png`.

Plans for one parameter set (category 29, price 182.20 to 193.36, 41 rows):

```
none:       Seq Scan on products  Rows Removed by Filter: 49959             4.331 ms
cat_price:  Bitmap Index Scan on idx_products_cat_price
            Index Cond: category_id = 29 AND price >= 182.20 AND price <= 193.36   0.024 ms
price_cat:  Bitmap Index Scan on idx_products_price_cat (same conditions)       0.049 ms
```

**Why.** Both indexes have the same columns and size (1,589,248 bytes each) and both show
all three conditions in the plan. The difference is how much of the index is read. With
`(category_id, price)` the matches are one contiguous slice. With `(price, category_id)`
the scan walks the whole price range across every category and checks `category_id` entry
by entry, which hurts more as the range widens, so its mean is about four times higher.
Equality columns first, range column last.

## 7.3 E3: Keyword search, B-tree vs trigram GIN

Query: `select product_id, name, price from products where name ILIKE '%word%'`.

| Variant | Mean (ms) | Median (ms) | Speedup |
|---|---:|---:|---:|
| none | 19.770 | 19.703 | 1.0 |
| btree `products(name)` | 19.758 | 19.688 | 1.0 |
| GIN `(name gin_trgm_ops)` | 0.660 | 0.589 | 29.96 |

Chart: `results/figures/e3_times.png`.

```
none / btree_name:  Seq Scan on products  Filter: name ~~* '%Clip%'
                    Rows Removed by Filter: 49427            19.346 / 19.394 ms
trgm_gin:           Bitmap Heap Scan on products (rows=573)
                      -> Bitmap Index Scan on idx_products_name_trgm   0.433 ms
```

**Why.** A B-tree is sorted from the first character, and a leading `%` gives it no
starting point, so the planner ignores it: plan and time match having no index, and the
1.8 MB B-tree is pure cost. The trigram index looks up the three-letter pieces of the
search word ("cli", "lip"), intersects their posting lists and rechecks only those rows.
The Shop page's search uses it.

## 7.4 E4: Equality lookup, hash vs B-tree

`customers.email` already has a UNIQUE B-tree, and a hash index cannot enforce
uniqueness, so E4 runs on a benchmark-only copy, `customers_email_test(customer_id, email)`,
created by the experiment's setup DDL with no constraints. The three variants are no index,
a B-tree on `email`, and a hash index on `email`.

Times are in microseconds (µs; 1 ms = 1,000 µs), as means and medians of the 30 runs in
`runs_M.csv`:

| Variant | Mean (µs) | Median (µs) | Speedup | Index size (bytes) |
|---|---:|---:|---:|---:|
| none | 1,038.6 | 1,042.5 | 1.0 | |
| btree `email` | 13.4 | 13.5 | 77.31 | 1,196,032 |
| hash `email` | 3.6 | 4.0 | 291.19 | 1,064,960 |

Chart: `results/figures/e4_times.png`. Plans for one email:

```
none:   Seq Scan on customers_email_test  Rows Removed by Filter: 19999  Buffers: 192   1.008 ms
btree:  Index Scan using idx_cet_email_btree   Buffers: shared hit=4                       0.008 ms
hash:   Index Scan using idx_cet_email_hash    Buffers: shared hit=2                       0.003 ms
```

**Why.** The B-tree descends the tree and then reads the heap page (4 buffers); the hash
index reads one bucket page and the heap page (2). So hash really is faster for this one
operation and about 11% smaller. But the gap is about 10 µs per lookup, near the
resolution of `EXPLAIN ANALYZE`, while the B-tree also gives uniqueness, ranges and
ordering. On the real `customers` table I kept the UNIQUE B-tree: a 13 µs login lookup is
not a bottleneck, and uniqueness matters more.

## 7.5 E5: Top sellers, query rewrite and covering indexes

The report is "top 10 sellers by revenue over the last 90 days", excluding cancelled
orders, with the window measured back from the newest order.

The **correlated** form selects each seller and computes its revenue in a scalar
subquery that joins `products`, `order_items` and `orders` filtered by
`p.seller_id = s.seller_id`, status and the date window. The **join** form joins the three
tables once with the same filters, then `GROUP BY p.seller_id`, `ORDER BY revenue DESC
LIMIT 10`. The exact SQL is in `bench/queries.py`.

The "covering" variant adds two indexes: `orders(order_date) INCLUDE (order_id, status)` and
`order_items(product_id) INCLUDE (quantity, unit_price)`. Only the first one actually
covers the query (see below). Five timed runs each.

| Query form | Index | Mean (ms) | Median (ms) | Speedup (same form) |
|---|---|---:|---:|---:|
| correlated | none | 92,430.352 | 92,523.589 | 1.0 |
| correlated | covering | 4,728.957 | 4,725.215 | 19.55 |
| join | none | 80.001 | 79.830 | 1.0 |
| join | covering | 52.435 | 52.146 | 1.53 |

Chart (log scale): `results/figures/e5_times.png`.

Key lines of the saved plans:

```
correlated, none:  SubPlan -> Aggregate (loops=1000) -> Hash Join
    -> Seq Scan on order_items (rows=899577 loops=1000)
    -> Seq Scan on products p  Filter: seller_id = s.seller_id (loops=1000)   99582.944 ms
correlated, covering:  Bitmap Heap Scan on order_items oi  Heap Blocks: exact=846019
    -> Bitmap Index Scan on idx_order_items_product_cov (loops=50000);
    Seq Scan on products p (loops=1000) remains                               4743.672 ms
join, covering:  Parallel Hash Join -> Parallel Seq Scan on order_items
    -> Parallel Index Only Scan using idx_orders_date_cov on orders
       Heap Fetches: 0  Buffers: shared hit=152                                52.204 ms
```

**Why.** The correlated form runs its subquery once per seller, 1,000 times. Without
indexes each run scans all 899,577 order lines and 50,000 products (11,490,066 buffers in
total). The index on `order_items(product_id)` turns the per-product lookup into an index
probe (19.55x), but the query still takes 4.7 s because `products` is scanned once per
seller (there is no index on `products.seller_id`). That order_items index is not actually
covering: it lacks `order_id`, which the join to `orders` needs, so the probe is a Bitmap
Heap Scan that still visits 846,019 heap blocks. A plain `order_items(product_id)` index
would give the same plan, so the speedup comes from having any index on `product_id`, and
the `INCLUDE (quantity, unit_price)` columns only add size. A truly covering index would
need `INCLUDE (order_id, quantity, unit_price)`. The rewrite is the real fix: the join
form reads each table once, hash-joins and groups in 80.001 ms with no extra index, about
1,155 times faster than the unindexed correlated form (92,430.352 / 80.001, by mean).

On the join form, the truly covering `orders(order_date) INCLUDE (order_id, status)` reads
the last 90 days of orders from the index alone (152 buffers instead of a 2,504-buffer
sequential scan, no heap fetches) and answers `max(order_date)` from the end of the index.
The order_items index is unused there: the plan scans that table in parallel because it
needs most of it. Rewrite first, index second, and check which index earns its space.

## 7.6 E6: Selectivity and a partial index

Query: `select * from orders where status = $1`, with 'delivered' (about 80% of rows) or
'pending' (about 2%). The overall row in `summary_M.csv` mixes the two statuses, so the meaningful numbers are
per class (`summary_by_class_M.csv`, times in ms):

| Variant | delivered mean | delivered median | pending mean | pending median | Size (bytes) |
|---|---:|---:|---:|---:|---:|
| none | 28.070 | 27.777 | 16.896 | 16.863 | |
| btree `orders(status)` | 27.943 | 27.709 | 1.586 | 1.598 | 2,129,920 |
| partial, `WHERE status = 'pending'` | 27.646 | 27.629 | 1.476 | 1.402 | 57,344 |

Chart: `results/figures/e6_times.png`.

```
delivered, any variant: Seq Scan on orders (rows=239820) Rows Removed by Filter: 60180
pending, none:          Seq Scan on orders (rows=5970)                      16.926 ms
pending, partial:       Bitmap Index Scan on idx_orders_pending (rows=5970)   1.603 ms
```

**Why.** For `delivered`, 239,820 of 300,000 rows match; going through an index would
still visit nearly every page, so the planner correctly chooses a sequential scan and all
three variants take about 28 ms. For `pending` (5,970 rows) the index wins by about 10.7x
(full, 16.896 / 1.586) and 11.4x (partial, 16.896 / 1.476). The partial index gets the same
gain at 57,344 bytes (about 57 kB) instead of 2,129,920 bytes (about 2.1 MB), 37 times
smaller, so it is the demo index.

## 7.7 An optimization in the app itself

The price slider yields Python floats, typed as `double precision`; comparing the `numeric`
column with one casts the column, so the index cannot use the price condition. The app
binds prices as `Decimal` with `::numeric` (`build_search` in `app/data_access.py`). A
read-only `EXPLAIN` (estimates only) on the live M database:

```
float8:  Index Cond: (category_id = 29)  rows=1185   Filter: ((price)::double precision >= ...)
numeric: Index Cond: ((category_id = 29) AND (price >= 182.2) AND (price <= 193.36))  rows=8
```

# 8. Performance Lab and Seller Dashboard

The Performance Lab runs E1, E2, E3, E5 (join form) and E6 live with the index on or off,
reusing one random parameter so both runs compare the same query (E4 and correlated E5
are shown from stored results). The Seller Dashboard ranks sellers from `v_seller_sales`
(cached for five minutes) and shows one seller's totals, monthly revenue and top products.

<p align="center"><img src="screenshots/perf_lab_e3_on_off.png" width="50%" alt="Performance Lab, E3 with the same keyword (Hanger): index "></p>

<p align="center"><em>Performance Lab, E3 with the same keyword ("Hanger"): index off 40.57 ms (Seq Scan), index on 1.71 ms (trigram Bitmap Index Scan). Single live runs are noisier than the 30-run benchmark.</em></p>

<p align="center"><img src="screenshots/seller_dashboard.png" width="40%" alt="Seller Dashboard for the top seller by revenue (totals and m"></p>

<p align="center"><em>Seller Dashboard for the top seller by revenue (totals and monthly revenue; the page continues with a top products table).</em></p>

# 9. Storage and write cost

## 9.1 Storage

At scale M the seven tables take 96,788,480 bytes (about 96.8 MB) and their PK/UNIQUE
indexes 45,072,384 bytes. The six demo indexes add 65,183,744 bytes (about 65.2 MB), which
is 67% of the table data. Sizes from `storage.csv` and `index_sizes.csv`
(1 MB = 10^6 bytes; chart in `results/figures/index_sizes.png`):

| Index | Bytes | Approx. |
|---|---:|---:|
| `idx_order_items_product_cov` (E5) | 36,503,552 | 36.5 MB |
| `idx_orders_date_cov` (E5) | 14,475,264 | 14.5 MB |
| `idx_orders_customer_date` (E1) | 9,486,336 | 9.5 MB |
| `idx_products_name_trgm` (E3) | 3,072,000 | 3.1 MB |
| `idx_products_cat_price` (E2) | 1,589,248 | 1.6 MB |
| `idx_orders_pending` (E6, partial) | 57,344 | 0.06 MB |

The E5 covering indexes are by far the largest (51.0 MB together; the order_items one
alone is bigger than the 28.4 MB `order_items` primary key) and gave the join form only
1.53x. In a real shop I would keep `idx_orders_date_cov` and replace the order_items one
with a plain `order_items(product_id)` index: its `INCLUDE` columns do not make it covering
(it lacks `order_id`), so they cost space without changing any plan. The
composite E1 index is 3.7 times the size of the single-column `idx_orders_customer`
(2,547,712 bytes, not kept): B-trees deduplicate
repeated keys (PostgreSQL 13 and later), so `customer_id` alone (about 15 orders per
customer) compresses well, while `(customer_id, order_date)` keys are almost all distinct.
The E3 B-tree on `name` (1,777,664 bytes) and the full E6 status index (2,129,920 bytes)
were not kept.

## 9.2 Write cost

`write_cost.csv` times inserting a fixed batch of 5,000 orders with three items each
(20,000 rows in total) in two modes: baseline (the demo indexes on `orders` and
`order_items` dropped) and demo (all of them present). Each insert runs in a transaction
that is rolled back, so nothing is kept. Five rounds alternate which mode goes first.

| Indexes | Rows | Median total (ms) | Median ms per 1k rows | Min | Max |
|---|---:|---:|---:|---:|---:|
| baseline | 20,000 | 277.055 | 13.853 | 12.905 | 23.509 |
| demo | 20,000 | 365.333 | 18.267 | 16.985 | 19.401 |

With the demo indexes, inserts are about 1.32x slower per 1,000 rows (18.267 / 13.853):
each order updates three more indexes (the partial one only for pending orders) and each
order line one more. For a read-heavy shop that is a good trade, but it is why indexes that
do not pay for themselves should go.

# 10. Scalability

E1, E2 and E3 were also run at scale S (0.1) and L (3.33) by `bench/scalability.sh`, which
reloads the database at each scale and finishes back at M. Row counts are from
`scale_rows.csv`; times are medians in ms from `summary_S.csv`, `summary_M.csv` and
`summary_L.csv`.

| Exp. | Variant | S | M | L |
|---|---|---:|---:|---:|
| | orders rows | 30,000 | 300,000 | 999,000 |
| E1 | none | 1.336 | 9.782 | 23.209 |
| E1 | btree_customer_date | 0.018 | 0.030 | 0.034 |
| | products rows | 5,000 | 50,000 | 166,500 |
| E2 | none | 0.522 | 5.332 | 11.482 |
| E2 | cat_price | 0.018 | 0.229 | 0.974 |
| E3 | none | 1.952 | 19.703 | 28.572 |
| E3 | trgm_gin | 0.057 | 0.589 | 2.000 |

<p align="center"><img src="../results/figures/scalability.png" width="78%" alt="Median time vs table size, no index vs best index (log scale"></p>

<p align="center"><em>Median time vs table size, no index vs best index (log scale)</em></p>

From M to L the rows grow 3.33 times but the unindexed medians grow only 2.4 times (E1),
2.2 times (E2) and 1.45 times (E3), so the L times look faster per row than S and M (see
below). The E1 index time barely
moves (0.018 to 0.034 ms on a 33 times larger table) because the lookup costs the tree
height plus 50 rows, and orders per customer do not change with scale. E2 and E3 index
times do grow because the generator scales products but not categories or word lists, so
each category and keyword has more matching rows to fetch. The best index stays more than
10 times faster at every scale.

One oddity: unindexed E3 at L split into two groups, 20 of 30 runs at 26.7 to 29.1 ms and
10 at 67.7 to 76.6 ms (mean 41.706, median 28.572 ms). The unused B-tree variant splits the
same way (21 runs at 26.5 to 29.4 ms, 9 at 67.2 to 76.8 ms), and the slow runs are not tied
to particular keywords. Per product row, the slow group (about 0.41 µs) matches S and M
(about 0.39 µs), so the fast group (about 0.17 µs) is the unusual one. The run log records
only the node type, not whether the scan ran in parallel or how many workers launched, and
the L plans were not saved, so I cannot tell why. The fast group, and with it the L
medians, may reflect parallel workers or a faster CPU state; absolute L times should be
compared with caution.

# 11. Lessons learned

- **Read the plan before believing a number.** The unused B-tree in E3, the sequential scan
  for `delivered` in E6 and the unused order_items index in the E5 join were all obvious in
  the plan and invisible in the timing.
- **Isolate the baseline.** An early run left one experiment's indexes in place during the
  next, so some "no index" numbers were not. The harness now drops every candidate first.
- **Rewriting beat indexing.** The best index on the correlated E5 query gave 19.55x; the
  rewrite alone gave about 1,155x.
- **Check that a "covering" index covers.** The E5 order_items index left out `order_id`, so
  its plan still read 846,019 heap blocks; its `INCLUDE` columns added size and no speed.
- **Column order and types matter.** `(price, category_id)` was about 4x slower than
  `(category_id, price)` on means, and binding the price as a float silently disabled part
  of the index in the app.
- **Indexes cost something:** 65.2 MB at M and 1.32x slower inserts, and the largest index
  was the least useful.

# 12. Limitations

The data is synthetic, so its skew is designed rather than observed. All timings are
warm-cache and single-user on one laptop with default settings; cold-cache and concurrent
behavior were not measured. E5 has only 5 runs per variant, and E4's times are a few
microseconds, near the resolution of `EXPLAIN ANALYZE`. `Execution Time` excludes planning
and client time (the app shows wall-clock time separately). There are no significance
tests, and the scalability runs cover only E1 to E3, with L growing products but not
categories or vocabulary. Plans were saved only for the final M run, so the S and L plans
cannot be inspected.

# 13. Future work

- Add an index on `products(seller_id)` and re-measure the correlated E5 form and the
  Seller Dashboard queries, which both filter products by seller.
- Measure under concurrent load (for example with `pgbench` custom scripts) and with a
  cold cache, and tune `shared_buffers` and `work_mem`.
- Try a BRIN index on `orders(order_date)` as a much smaller alternative to the 14.5 MB
  covering B-tree, since orders are stored in date order (`pg_stats` reports a correlation
  of 1 for `order_date`).
- Turn `v_seller_sales` into a materialized view with a scheduled refresh, since the
  dashboard's seller list aggregates every sale.

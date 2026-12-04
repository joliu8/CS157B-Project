"""Seeded, skewed data generator and COPY loader for the marketplace schema.

    python -m data.generate --scale 1.0 --seed 157 [--out data/generated] [--load] [--sample]
"""
import argparse
import bisect
import csv
import itertools
import random
from datetime import datetime, timedelta
from pathlib import Path

from faker import Faker

BASE = {"customers": 20_000, "sellers": 1_000, "products": 50_000,
        "orders": 300_000, "reviews": 100_000}
ANCHOR = datetime(2026, 12, 1)  # fixed "now" so output is reproducible
SPAN_DAYS = 3 * 365

COLUMNS = {
    "customers": ["customer_id", "email", "full_name", "city", "state", "created_at"],
    "sellers": ["seller_id", "name", "email", "city", "state", "created_at"],
    "categories": ["category_id", "name", "parent_id"],
    "products": ["product_id", "seller_id", "category_id", "name", "description",
                 "price", "stock", "created_at"],
    "orders": ["order_id", "customer_id", "order_date", "status"],
    "order_items": ["order_id", "product_id", "quantity", "unit_price"],
    "reviews": ["review_id", "product_id", "customer_id", "rating", "body", "created_at"],
}
FK_ORDER = ["customers", "sellers", "categories", "products", "orders", "order_items", "reviews"]
SERIAL = {"customers": "customer_id", "sellers": "seller_id", "categories": "category_id",
          "products": "product_id", "orders": "order_id", "reviews": "review_id"}

# 8 parents, 42 leaves (+8 = 50 categories). Leaf name doubles as the product "category word".
CATEGORIES = {
    "Home & Living": ["Chandelier", "Sofa", "Rug", "Curtain", "Mirror"],
    "Kitchen": ["Blender", "Cookware", "Knife Set", "Kettle", "Toaster"],
    "Electronics": ["Headphones", "Speaker", "Charger", "Monitor", "Keyboard"],
    "Sports & Outdoors": ["Backpack", "Tent", "Yoga Mat", "Bicycle Helmet", "Water Bottle"],
    "Fashion": ["Jacket", "Sneakers", "Watch", "Sunglasses", "Scarf"],
    "Books & Media": ["Notebook", "Planner", "Board Game", "Puzzle", "Poster"],
    "Beauty & Health": ["Moisturizer", "Shampoo", "Toothbrush", "Candle", "Diffuser", "Massager"],
    "Garden & Tools": ["Drill", "Toolbox", "Planter", "Hose", "Lantern", "Gloves"],
}
ADJECTIVES = ["Compact", "Deluxe", "Classic", "Modern", "Rustic", "Portable", "Premium",
              "Ergonomic", "Vintage", "Eco", "Smart", "Foldable", "Sleek", "Heavy-Duty",
              "Minimal", "Wireless", "Handmade", "Ultra", "Pro", "Cozy"]
NOUNS = ["Kit", "Pack", "Bundle", "Edition", "Series", "Collection", "Station", "Organizer",
         "Holder", "Stand", "Case", "Cover", "Tray", "Basket", "Rack", "Panel", "Frame",
         "Mount", "Dock", "Pad", "Box", "Cabinet", "Shelf", "Hanger", "Cushion", "Pillow",
         "Blanket", "Drawer", "Crate", "Bin", "Pouch", "Wallet", "Sleeve", "Strap", "Clip",
         "Hook", "Bracket", "Adapter", "Cable", "Stylus", "Cradle", "Canopy", "Awning",
         "Trolley", "Cart", "Caddy", "Dispenser", "Sprayer", "Filter", "Cartridge", "Mat",
         "Liner", "Wrap", "Tote", "Satchel", "Pendant", "Bookend", "Coaster", "Trivet",
         "Ladle", "Whisk", "Colander", "Grater", "Canister", "Pitcher", "Tumbler", "Carafe",
         "Hammock", "Lounger", "Stool", "Bench", "Ottoman", "Hamper", "Easel", "Tripod",
         "Gimbal", "Remote", "Beacon", "Compass", "Pedometer", "Thermos"]
LAMP_RATE = 0.01  # "Lamp" is a rare noun so the keyword matches a few hundred rows at M
DESC_WORDS = ("durable lightweight versatile everyday reliable stylish practical sturdy "
              "efficient comfortable elegant compact easy quality design built finish "
              "perfect gift home office travel daily use").split()
REVIEW_BODIES = ["Great value, would buy again.", "Works as described.", "Arrived late but fine.",
                 "Not what I expected.", "Excellent quality!", "Broke after a month.",
                 "Solid product for the price.", "Love it, highly recommend.",
                 "Decent, nothing special.", "Packaging was damaged but product is OK."]
STATUSES = ["delivered", "shipped", "paid", "pending", "cancelled"]
STATUS_W = [80, 8, 5, 2, 5]


def _ts(d: datetime) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S")


def _zipf_cum(n: int, s: float) -> list[float]:
    return list(itertools.accumulate(1.0 / (i ** s) for i in range(1, n + 1)))


def _distinct_picks(rng, ids, cum, k):
    """k distinct ids drawn with the given cumulative weights."""
    chosen = set()
    while len(chosen) < k:
        chosen.update(rng.choices(ids, cum_weights=cum, k=k - len(chosen)))
    return sorted(chosen)


def _write(out_dir: Path, table: str, rows) -> int:
    n = 0
    with open(out_dir / f"{table}.csv", "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(COLUMNS[table])
        for r in rows:
            w.writerow(r)
            n += 1
    return n


def generate(scale: float, seed: int, out_dir: Path) -> dict[str, int]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    fake = Faker("en_US")
    fake.seed_instance(seed)
    n = {k: max(1, round(v * scale)) for k, v in BASE.items()}
    counts = {}

    def rand_date(lo_days=SPAN_DAYS):
        return ANCHOR - timedelta(seconds=rng.randrange(lo_days * 86400))

    # customers / sellers
    def people(count, name_fn, prefix, name_first):
        for i in range(1, count + 1):
            name = name_fn()
            slug = "".join(c for c in name.lower() if c.isalnum())[:20]
            email = f"{slug}.{i}@{prefix}.example.com"
            yield [i, *(name_first and [name, email] or [email, name]), fake.city(),
                   fake.state_abbr(), _ts(rand_date(SPAN_DAYS + 365))]

    counts["customers"] = _write(out_dir, "customers", people(n["customers"], fake.name, "mail", False))
    counts["sellers"] = _write(out_dir, "sellers", people(n["sellers"], fake.company, "shop", True))

    # categories (parents first, then leaves)
    cats, leaves, cid = [], [], 0
    for parent in CATEGORIES:
        cid += 1
        cats.append([cid, parent, ""])
    for pid, (parent, kids) in enumerate(CATEGORIES.items(), start=1):
        for kid in kids:
            cid += 1
            cats.append([cid, kid, pid])
            leaves.append((cid, kid))
    counts["categories"] = _write(out_dir, "categories", cats)

    # products: seller skewed, per-category log-normal prices
    leaf_mu = {c: rng.uniform(2.3, 5.0) for c, _ in leaves}
    seller_ids = list(range(1, n["sellers"] + 1))
    seller_cum = _zipf_cum(len(seller_ids), 0.5)
    prices = {}

    def products():
        for pid in range(1, n["products"] + 1):
            cat, word = leaves[rng.randrange(len(leaves))]
            price = min(9999.99, max(0.99, round(rng.lognormvariate(leaf_mu[cat], 0.6), 2)))
            prices[pid] = f"{price:.2f}"
            stock = rng.randint(51, 500) if rng.random() < 0.9 else rng.randint(0, 50)
            name = f"{rng.choice(ADJECTIVES)} {"Lamp" if rng.random() < LAMP_RATE else rng.choice(NOUNS)} {word}"
            desc = " ".join(rng.choices(DESC_WORDS, k=rng.randint(8, 16))).capitalize() + "."
            yield [pid, rng.choices(seller_ids, cum_weights=seller_cum)[0], cat, name, desc,
                   prices[pid], stock, _ts(rand_date(SPAN_DAYS + 365))]

    counts["products"] = _write(out_dir, "products", products())

    # orders + order_items: Zipf product popularity (random rank permutation), skewed customers
    prod_ids = list(range(1, n["products"] + 1))
    rng.shuffle(prod_ids)
    prod_cum = _zipf_cum(len(prod_ids), 0.8)
    cust_ids = list(range(1, n["customers"] + 1))
    rng.shuffle(cust_ids)
    cust_cum = _zipf_cum(len(cust_ids), 0.6)
    max_items = min(5, len(prod_ids))
    seconds = sorted(rng.randrange(SPAN_DAYS * 86400) for _ in range(n["orders"]))
    keep_p = min(1.0, 1.6 * n["reviews"] / (3.0 * n["orders"]))
    candidates = {}  # (product, customer) -> order date, plausible reviewers
    items = []

    def orders():
        for oid, sec in enumerate(seconds, start=1):
            cust = rng.choices(cust_ids, cum_weights=cust_cum)[0]
            date = ANCHOR - timedelta(seconds=SPAN_DAYS * 86400 - sec)
            status = rng.choices(STATUSES, weights=STATUS_W)[0]
            k = rng.choices(range(1, 6), weights=[10, 20, 40, 20, 10])[0] if max_items == 5 \
                else rng.randint(1, max_items)
            for p in _distinct_picks(rng, prod_ids, prod_cum, k):
                items.append([oid, p, rng.choices([1, 2, 3], weights=[80, 15, 5])[0], prices[p]])
                if status == "delivered" and rng.random() < keep_p:
                    candidates.setdefault((p, cust), date)
            yield [oid, cust, _ts(date), status]

    counts["orders"] = _write(out_dir, "orders", orders())
    counts["order_items"] = _write(out_dir, "order_items", items)
    del items

    # reviews: prefer (product, customer) pairs from delivered orders; top up randomly
    pairs = sorted(candidates.items())
    rng.shuffle(pairs)
    pairs = pairs[:n["reviews"]]
    chosen = {pc for pc, _ in pairs}
    max_pairs = len(prod_ids) * len(cust_ids)
    target = min(n["reviews"], max_pairs)
    while len(pairs) < target:
        pc = (rng.choice(prod_ids), rng.choice(cust_ids))
        if pc not in chosen:
            chosen.add(pc)
            pairs.append((pc, rand_date()))
    rating_w = [5, 5, 12, 30, 48]

    def reviews():
        for rid, ((p, c), d) in enumerate(pairs, start=1):
            yield [rid, p, c, rng.choices([1, 2, 3, 4, 5], weights=rating_w)[0],
                   rng.choice(REVIEW_BODIES), _ts(min(ANCHOR, d + timedelta(days=rng.randint(1, 30))))]

    counts["reviews"] = _write(out_dir, "reviews", reviews())
    return counts


def load(conn, out_dir: Path) -> None:
    """COPY all CSVs in FK order, resync identity sequences, ANALYZE. Caller commits."""
    out_dir = Path(out_dir)
    with conn.cursor() as cur:
        for t in FK_ORDER:
            cols = ", ".join(COLUMNS[t])
            with open(out_dir / f"{t}.csv", "rb") as f, \
                    cur.copy(f"COPY {t} ({cols}) FROM STDIN (FORMAT csv, HEADER true)") as cp:
                while chunk := f.read(1 << 20):
                    cp.write(chunk)
        for t, col in SERIAL.items():
            cur.execute(f"SELECT setval(pg_get_serial_sequence('{t}', '{col}'), "
                        f"(SELECT max({col}) FROM {t}))")
        for t in FK_ORDER:
            cur.execute(f"ANALYZE {t}")


def write_sample(out_dir: Path, sample_dir: Path, n: int = 1000) -> None:
    sample_dir.mkdir(parents=True, exist_ok=True)
    for t in FK_ORDER:
        with open(out_dir / f"{t}.csv") as src, open(sample_dir / f"{t}.csv", "w") as dst:
            for line in itertools.islice(src, n + 1):  # header + n rows
                dst.write(line)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=157)
    ap.add_argument("--out", type=Path, default=Path("data/generated"))
    ap.add_argument("--load", action="store_true")
    ap.add_argument("--sample", action="store_true")
    a = ap.parse_args()
    counts = generate(a.scale, a.seed, a.out)
    print("generated:", counts)
    if a.sample:
        write_sample(a.out, Path("data/sample"))
        print("wrote data/sample/")
    if a.load:
        from db import get_conn
        with get_conn() as conn:
            load(conn, a.out)
        with get_conn() as conn:
            for t in FK_ORDER:
                print(f"{t:12s} {conn.execute(f'select count(*) from {t}').fetchone()[0]:>10,}")


if __name__ == "__main__":
    main()

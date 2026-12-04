"""Performance Lab: run an experiment query with and without its index."""
import csv
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import psycopg  # noqa: E402
import streamlit as st  # noqa: E402

from app.conn import get_app_conn  # noqa: E402
from app.data_access import LIVE_EXPERIMENTS, run_live  # noqa: E402
from bench.queries import EXPERIMENTS  # noqa: E402

RESULTS = os.path.join(ROOT, "results")
FIGURES = os.path.join(RESULTS, "figures")

EXPLAIN = {
    "E1": "Latest 50 orders for one customer. The (customer, date DESC) index finds them already sorted.",
    "E2": "Products in one category within a price range. The (category, price) index narrows on both columns.",
    "E3": "Keyword search with ILIKE '%word%'. A B-tree cannot help; a trigram GIN index can.",
    "E5_join": "Top 10 sellers by revenue over the last 90 days (join + GROUP BY). A covering index avoids heap reads.",
    "E6": "Orders with a given status. A partial index on 'pending' is tiny and fast for the rare status.",
}
FIGURE_FOR = {"E5_join": "e5_times.png"}
NOT_LIVE_NOTE = ("E4 and E5_correlated are not run live: E4 uses a benchmark-only table, and "
                 "E5_correlated takes about 90 seconds without its index. Their results are below.")


def read_csv(name):
    path = os.path.join(RESULTS, name)
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def human_size(n):
    n = float(n)
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{n / 1024:.1f} KB"


def show_image(name):
    path = os.path.join(FIGURES, name)
    if os.path.exists(path):
        st.image(path, width="stretch")
    else:
        st.caption(f"Chart {name} not found.")


st.set_page_config(page_title="Performance Lab", layout="wide")
st.title("Performance Lab")

try:
    conn = get_app_conn()
except psycopg.Error as e:
    st.error(f"Database error: {e}")
    st.stop()

# ---- live run ----
exp_id = st.selectbox("Experiment", LIVE_EXPERIMENTS,
                      format_func=lambda k: f"{k}: {EXPERIMENTS[k].title}")
st.write(EXPLAIN[exp_id])
st.caption(NOT_LIVE_NOTE)

if "seed" not in st.session_state:
    st.session_state["seed"] = random.SystemRandom().randrange(1_000_000)
if "runs" not in st.session_state:
    st.session_state["runs"] = {}  # experiment id -> last two runs, newest first

left, mid, right = st.columns([1, 1, 2])
use_index = left.toggle("Use index", value=True)
if mid.button("New random parameter"):
    st.session_state["seed"] = random.SystemRandom().randrange(1_000_000)
    st.session_state["runs"] = {}
run = right.button("Run", type="primary")

if run:
    try:
        res = run_live(conn, exp_id, use_index, seed=st.session_state["seed"])
        res["exp_id"] = exp_id
        history = st.session_state["runs"].get(exp_id, [])
        st.session_state["runs"][exp_id] = ([res] + history)[:2]
    except Exception as e:  # the run is rolled back; never show a traceback
        diag = getattr(e, "diag", None)
        msg = diag.message_primary if diag and diag.message_primary else str(e)
        st.error(f"Query failed: {msg}")

runs = st.session_state["runs"].get(exp_id, [])
if runs:
    cols = st.columns(2)
    for col, r, label in zip(cols, runs, ["Latest run", "Previous run"]):
        with col:
            st.subheader(label)
            st.metric(f"{r['exp_id']} execution time", f"{r['execution_ms']:.2f} ms")
            st.write("Index: **" + ("on" if r["use_index"] else "off") + "**")
            st.write(f"Parameter: `{r['params']}` (seed {r['seed']})")
            st.code(r["plan_text"], language="text")
else:
    st.info("Press Run to execute the query. Toggle the index and run again to compare.")

# ---- precomputed results ----
st.divider()
st.header("Benchmark results (scale M)")
shown = {"E5_join": ["E5_correlated", "E5_join"]}.get(exp_id, [exp_id])
show_image(FIGURE_FOR.get(exp_id, f"{exp_id.lower()}_times.png"))
source = "summary_by_class_M.csv" if exp_id == "E6" else "summary_M.csv"
rows = [r for r in read_csv(source) if r["experiment"] in shown]
if rows:
    st.dataframe(rows, hide_index=True, width="stretch")
else:
    st.caption("No summary rows found.")

with st.expander("Experiments not run live (E4, E5_correlated)"):
    show_image("e4_times.png")
    st.dataframe([r for r in read_csv("summary_M.csv") if r["experiment"] in ("E4", "E5_correlated")],
                 hide_index=True, width="stretch")

st.divider()
st.header("Storage")
storage = [{"object": r["object"], "kind": r["kind"], "size": human_size(r["bytes"])}
           for r in read_csv("storage.csv")]
if storage:
    st.dataframe(storage, hide_index=True, width="stretch")
c1, c2 = st.columns(2)
with c1:
    show_image("index_sizes.png")
with c2:
    show_image("write_cost.png")

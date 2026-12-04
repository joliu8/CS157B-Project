#!/usr/bin/env bash
# Usage: bench/scalability.sh
# Runs E1-E3 at scales S (0.1) and L (3.33), then restores scale M (1.0)
# and runs the full benchmark so the demo database ends up at M.
# Row counts per scale are recorded in results/scale_rows.csv.
# NOTE: resets the $PGDATABASE (default marketplace) database via setup.sh --reset.
set -euo pipefail

export PATH="/opt/homebrew/opt/postgresql@16/bin:$PATH"
cd "$(dirname "$0")/.."

DB="${PGDATABASE:-marketplace}"
ROWS=results/scale_rows.csv

# On any failure, put the database back at scale M so it is not left at S or L.
on_exit() {
  local status=$?
  trap - EXIT
  if [ "$status" -ne 0 ]; then
    echo "scalability run FAILED (exit $status); restoring $DB to scale 1.0" >&2
    ./setup.sh --reset --scale 1.0 \
      || echo "restore failed: run ./setup.sh --reset to rebuild $DB" >&2
    echo "$DB restored to scale M; results/ may be incomplete." >&2
  fi
  exit "$status"
}
trap on_exit EXIT
echo "scale_label,orders,products" > "$ROWS"

record_rows() {
  local label="$1"
  local orders products
  orders=$(psql -d "$DB" -Atc "select count(*) from orders")
  products=$(psql -d "$DB" -Atc "select count(*) from products")
  echo "$label,$orders,$products" >> "$ROWS"
}

run_scale() {
  local label="$1" scale="$2" only="$3"
  local t0 t1 t2
  t0=$(date +%s)
  echo "[$(date +%T)] load $label (scale $scale)"
  ./setup.sh --reset --scale "$scale"
  t1=$(date +%s)
  echo "[$(date +%T)] load $label took $((t1 - t0))s"
  record_rows "$label"
  if [ -n "$only" ]; then
    .venv/bin/python -m bench.run_benchmarks --only "$only" --scale-label "$label"
  else
    .venv/bin/python -m bench.run_benchmarks --scale-label "$label"
  fi
  t2=$(date +%s)
  echo "[$(date +%T)] benchmark $label took $((t2 - t1))s"
}

run_scale S 0.1 E1,E2,E3
run_scale L 3.33 E1,E2,E3
run_scale M 1.0 ""

# keep rows ordered S, M, L
{ head -1 "$ROWS"; tail -n +2 "$ROWS" | sort -t, -k2,2n; } > "$ROWS.tmp" && mv "$ROWS.tmp" "$ROWS"
echo "[$(date +%T)] scalability done"

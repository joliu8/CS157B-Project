#!/usr/bin/env bash
# Usage: ./setup.sh [--scale N] [--reset] [--indexes-only]
# Target database is $PGDATABASE (default: marketplace).
set -euo pipefail

export PATH="/opt/homebrew/opt/postgresql@16/bin:$PATH"
cd "$(dirname "$0")"

DB="${PGDATABASE:-marketplace}"
SCALE=1
RESET=0
INDEXES_ONLY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --scale) SCALE="${2:?--scale needs a value}"; shift 2 ;;
    --reset) RESET=1; shift ;;
    --indexes-only) INDEXES_ONLY=1; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

if ! pg_isready -q; then
  echo "PostgreSQL is not running. Start it: brew services start postgresql@16" >&2
  exit 1
fi

if [ "$INDEXES_ONLY" -eq 1 ]; then
  psql -q -v ON_ERROR_STOP=1 -d "$DB" -f sql/04_experiment_indexes.sql
  psql -q -v ON_ERROR_STOP=1 -d "$DB" -c "ANALYZE"
  echo "Experiment indexes applied to $DB."
  exit 0
fi

exists=$(psql -d postgres -Atc "select 1 from pg_database where datname = '$DB'")
if [ -n "$exists" ]; then
  if [ "$RESET" -eq 0 ]; then
    echo "Database '$DB' already exists, use --reset to drop and recreate it." >&2
    exit 1
  fi
  dropdb "$DB"
fi
createdb "$DB"

for f in sql/0*.sql; do
  [ -e "$f" ] || continue
  echo "Applying $f"
  psql -q -v ON_ERROR_STOP=1 -d "$DB" -f "$f"
done

PGDATABASE="$DB" .venv/bin/python -m data.generate --scale "$SCALE" --seed 157 --load

echo "Database '$DB' ready (scale=$SCALE)."

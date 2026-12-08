"""Write the small release assets derived from the outage database.

usage: python scripts/export.py DB OUTDIR [--all-months | --month YYYY-MM ...]

Always writes OUTDIR/outage_history.csv (one row per snapshot). Also writes one
gzipped SQLite file per month, OUTDIR/<db stem>-YYYY-MM.db.gz, holding only that
month's snapshots: by default the month of the latest snapshot, plus the previous
month during the first two days of a month so that it is finalized.
"""

import argparse
import csv
import datetime
import gzip
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from ingest import SCHEMA  # noqa: E402

# tables keyed to snapshot (copied by month) and shared lookup tables (copied as referenced)
CHILD_TABLES = {
    "outage": "snapshot_id IN (SELECT id FROM snapshot)",
    "cluster_member": "outage_id IN (SELECT id FROM outage)",
}
LOOKUP_TABLES = {"area": "id IN (SELECT area_id FROM outage)"}


def history(conn, out):
    with open(out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["timestamp", "outages", "affected customers"])
        writer.writerows(conn.execute(
            "SELECT retrieved_at, n_outages, n_customers FROM snapshot "
            "WHERE error IS NULL ORDER BY retrieved_at"))


def month_file(db, month, outdir):
    start = datetime.date.fromisoformat(month + "-01")
    end = (start + datetime.timedelta(days=32)).replace(day=1)
    target = Path(outdir) / f"{Path(db).stem}-{month}.db.gz"
    with tempfile.TemporaryDirectory() as tmp:
        part = os.path.join(tmp, "part.db")
        conn = sqlite3.connect(part)
        conn.execute("PRAGMA page_size = 4096")
        conn.executescript(SCHEMA)
        conn.execute("ATTACH DATABASE ? AS src", (db,))
        with conn:
            conn.execute(
                "INSERT INTO main.snapshot SELECT * FROM src.snapshot "
                "WHERE retrieved_at >= ? AND retrieved_at < ?",
                (start.isoformat(), end.isoformat()))
            for table, where in CHILD_TABLES.items():
                conn.execute(f"INSERT INTO main.{table} SELECT * FROM src.{table} "
                             f"WHERE {where.replace('FROM ', 'FROM main.')}")
            for table, where in LOOKUP_TABLES.items():
                conn.execute(f"INSERT INTO main.{table} SELECT * FROM src.{table} "
                             f"WHERE {where.replace('FROM ', 'FROM main.')}")
        n = conn.execute("SELECT count(*) FROM main.snapshot").fetchone()[0]
        conn.execute("DETACH DATABASE src")
        conn.execute("VACUUM")
        conn.close()
        if n == 0:
            print(f"{month}: no snapshots, skipped", file=sys.stderr)
            return None
        with open(part, "rb") as src, gzip.open(target, "wb", compresslevel=9) as dst:
            shutil.copyfileobj(src, dst)
    print(f"{month}: {n} snapshots -> {target.name} ({target.stat().st_size / 1e6:.1f} MB)",
          file=sys.stderr)
    return target


def default_months(conn):
    latest = conn.execute("SELECT max(retrieved_at) FROM snapshot").fetchone()[0]
    when = datetime.datetime.fromisoformat(latest)
    months = [when.strftime("%Y-%m")]
    if when.day <= 2:
        months.append((when.replace(day=1) - datetime.timedelta(days=1)).strftime("%Y-%m"))
    return months


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("db")
    parser.add_argument("outdir")
    parser.add_argument("--month", action="append", default=[])
    parser.add_argument("--all-months", action="store_true")
    args = parser.parse_args()
    os.makedirs(args.outdir, exist_ok=True)
    conn = sqlite3.connect(args.db)
    history(conn, os.path.join(args.outdir, "outage_history.csv"))
    if args.all_months:
        months = [r[0] for r in conn.execute(
            "SELECT DISTINCT substr(retrieved_at, 1, 7) FROM snapshot ORDER BY 1")]
    else:
        months = args.month or default_months(conn)
    conn.close()
    for month in months:
        month_file(args.db, month, args.outdir)


if __name__ == "__main__":
    main()

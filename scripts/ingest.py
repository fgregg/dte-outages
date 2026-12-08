"""Append DTE Kubra outage snapshots to a SQLite database.

usage: python scripts/ingest.py dte_outages.db (dte_YYYYMMDDHHMMSS.json | DIR) [...]

Each file is one snapshot of `kubra <instance> <view> --raw` output, a JSON list of
outage records. The snapshot time is taken from the file name (UTC). Re-ingesting a
snapshot that is already in the database is a no-op, so this is safe to rerun.
"""

import datetime
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshot (
    id INTEGER PRIMARY KEY,
    retrieved_at TEXT NOT NULL UNIQUE,      -- UTC, ISO 8601
    n_records INTEGER,                      -- map records (individual outages + clusters)
    n_outages INTEGER,                      -- sum of n_out
    n_customers INTEGER,                    -- sum of cust_a.val
    error TEXT                              -- set when the snapshot could not be parsed
);
CREATE TABLE IF NOT EXISTS outage (
    id INTEGER PRIMARY KEY,
    snapshot_id INTEGER NOT NULL REFERENCES snapshot(id),
    kubra_id TEXT,              -- position within the map tile; NOT stable across snapshots
    title TEXT,
    cluster INTEGER,            -- 1 when Kubra merged several outages into one point
    n_out INTEGER,
    cust_a INTEGER,             -- customers affected (approximate when cust_a_mask is set)
    cust_a_mask INTEGER,        -- Kubra masks small counts, e.g. 4 shown as "<5"
    start_time TEXT,
    etr TEXT,                   -- estimated time of restoration
    etr_confidence TEXT,
    inc_id TEXT,
    crew_status TEXT,
    crew_icon INTEGER,
    comments TEXT,
    cause TEXT,                 -- cause.orig, e.g. EQUIPMENT FAILURE
    cause_label TEXT,           -- cause["EN-US"]
    last_file_update TEXT,
    lat REAL,                   -- decoded from point
    lon REAL,
    point TEXT,                 -- Google encoded polyline, as served
    area_id INTEGER REFERENCES area(id),  -- outage polygon, if any
    tile TEXT,                  -- source tile path, after /public/
    extra TEXT                  -- JSON of any desc fields not captured above
);
-- outage polygons repeat unchanged across snapshots, so each distinct one is stored once
CREATE TABLE IF NOT EXISTS area (
    id INTEGER PRIMARY KEY,
    sha1 TEXT NOT NULL UNIQUE,
    polylines TEXT NOT NULL     -- JSON list of Google encoded polylines (rings), as served
);
CREATE VIEW IF NOT EXISTS outage_with_area AS
    SELECT outage.*, area.polylines AS area
    FROM outage LEFT JOIN area ON area.id = outage.area_id;
CREATE TABLE IF NOT EXISTS cluster_member (
    outage_id INTEGER NOT NULL REFERENCES outage(id),
    start_time TEXT,
    cust_a INTEGER,
    cust_a_mask INTEGER,
    etr TEXT,
    cause TEXT,
    cause_label TEXT,
    crew_icon INTEGER,
    last_file_update TEXT
);
CREATE INDEX IF NOT EXISTS outage_snapshot_idx ON outage(snapshot_id);
CREATE INDEX IF NOT EXISTS cluster_member_outage_idx ON cluster_member(outage_id);
"""

KNOWN = {"n_out", "cust_a", "inc_id", "crew_status", "cluster", "etr", "etr_confidence",
         "comments", "cause", "crew_icon", "start_time", "lastFileUpdate", "outages"}
STAMP = re.compile(r"(\d{14})\.json$")


def decode_point(encoded):
    """First coordinate of a Google encoded polyline, as (lat, lon)."""
    values, index = [], 0
    while index < len(encoded) and len(values) < 2:
        shift = result = 0
        while True:
            b = ord(encoded[index]) - 63
            index += 1
            result |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        values.append(~(result >> 1) if result & 1 else result >> 1)
    return values[0] / 1e5, values[1] / 1e5


def cause_parts(cause):
    if isinstance(cause, dict):
        return cause.get("orig"), cause.get("EN-US")
    return cause, None


def flag(value):
    return None if value is None else int(bool(value))


def area_id(conn, rings):
    if not rings:
        return None
    text = json.dumps(rings, separators=(",", ":"))
    digest = hashlib.sha1(text.encode()).hexdigest()
    row = conn.execute("SELECT id FROM area WHERE sha1 = ?", (digest,)).fetchone()
    if row:
        return row[0]
    return conn.execute("INSERT INTO area (sha1, polylines) VALUES (?, ?)", (digest, text)).lastrowid


def ingest(conn, path):
    match = STAMP.search(path.name)
    if not match:
        print(f"skipping {path}: no timestamp in name", file=sys.stderr)
        return False
    retrieved_at = (datetime.datetime.strptime(match.group(1), "%Y%m%d%H%M%S")
                    .replace(tzinfo=datetime.timezone.utc).isoformat())
    if conn.execute("SELECT 1 FROM snapshot WHERE retrieved_at = ?", (retrieved_at,)).fetchone():
        return False

    try:
        records = json.loads(path.read_text())
        if not isinstance(records, list):
            raise ValueError(f"expected a list, got {type(records).__name__}")
    except (ValueError, UnicodeDecodeError) as error:
        conn.execute("INSERT INTO snapshot (retrieved_at, error) VALUES (?, ?)",
                     (retrieved_at, str(error)[:500]))
        return True

    snapshot_id = conn.execute(
        "INSERT INTO snapshot (retrieved_at, n_records, n_outages, n_customers) VALUES (?, ?, ?, ?)",
        (retrieved_at, len(records),
         sum((r.get("desc") or {}).get("n_out") or 0 for r in records),
         sum(((r.get("desc") or {}).get("cust_a") or {}).get("val") or 0 for r in records)),
    ).lastrowid

    for record in records:
        desc = record.get("desc") or {}
        geom = record.get("geom") or {}
        points = geom.get("p") or []
        lat = lon = None
        if points:
            lat, lon = decode_point(points[0])
        cust_a = desc.get("cust_a") or {}
        cause, cause_label = cause_parts(desc.get("cause"))
        source = record.get("source") or ""
        extra = {k: v for k, v in desc.items() if k not in KNOWN}
        outage_id = conn.execute(
            """INSERT INTO outage (snapshot_id, kubra_id, title, cluster, n_out, cust_a, cust_a_mask,
                   start_time, etr, etr_confidence, inc_id, crew_status, crew_icon, comments, cause,
                   cause_label, last_file_update, lat, lon, point, area_id, tile, extra)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (snapshot_id, record.get("id"), record.get("title"), flag(desc.get("cluster")),
             desc.get("n_out"), cust_a.get("val"), cust_a.get("mask"),
             desc.get("start_time"), desc.get("etr"), desc.get("etr_confidence"),
             desc.get("inc_id"), desc.get("crew_status"), flag(desc.get("crew_icon")),
             desc.get("comments"), cause, cause_label, desc.get("lastFileUpdate"),
             lat, lon, points[0] if points else None,
             area_id(conn, geom.get("a")),
             source.split("/public/", 1)[-1] if source else None,
             json.dumps(extra) if extra else None),
        ).lastrowid
        for member in desc.get("outages") or []:
            m_cust = member.get("cust_a") or {}
            m_cause, m_label = cause_parts(member.get("cause"))
            conn.execute(
                """INSERT INTO cluster_member (outage_id, start_time, cust_a, cust_a_mask, etr, cause,
                       cause_label, crew_icon, last_file_update) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (outage_id, member.get("start_time"), m_cust.get("val"), m_cust.get("mask"),
                 member.get("etr"), m_cause, m_label, flag(member.get("crew_icon")),
                 member.get("lastFileUpdate")),
            )
    return True


def main():
    conn = sqlite3.connect(sys.argv[1])
    conn.executescript(SCHEMA)
    paths = []
    for name in sys.argv[2:]:
        path = Path(name)
        paths.extend(sorted(path.glob("dte_*.json")) if path.is_dir() else [path])
    added = 0
    for path in sorted(paths, key=lambda p: p.name):
        with conn:
            added += ingest(conn, path)
    print(f"added {added} snapshot(s)", file=sys.stderr)


if __name__ == "__main__":
    main()

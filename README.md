# dte-outages

An hourly archive of DTE Energy's public outage map (served by Kubra), since July 28, 2023.

## Data

Everything is in the [`hourly` release](https://github.com/fgregg/dte-outages/releases/tag/hourly):

| Asset | What it is |
|---|---|
| `dte_outages.db.zip` | The full archive as a SQLite database, updated every run |
| `dte_outages-YYYY-MM.db.gz` | One month of the same database (past months are frozen) |
| `outage_history.csv` | One row per snapshot: time, outages, affected customers |
| `latest.json` | The most recent raw snapshot, as returned by `kubra --raw` |

### Tables

- **`snapshot`**: one row per scrape (`retrieved_at`, UTC), with totals. `error` is set when a scrape could not be parsed.
- **`outage`**: one row per map record per snapshot: customers affected (`cust_a`; small counts are masked, see `cust_a_mask`), `start_time`, `etr` (estimated restoration), `cause`, crew status, and location (`lat`/`lon`, decoded from `point`).
  - `cluster = 1` marks a point where the map merged several outages. Its members are in **`cluster_member`**.
  - Outage polygons are stored once each in **`area`** (`outage.area_id`). The view **`outage_with_area`** joins them back.
- `kubra_id` is a position within a map tile and is **not** stable across snapshots. To follow one outage over time, use `start_time` plus location.

For faster queries by time, add an index after downloading:

```sh
sqlite3 dte_outages.db "CREATE INDEX outage_start_idx ON outage(start_time)"
```

The JSON snapshot files committed to this repository before December 2026 are kept for reference. They are all included in the database.

## How it runs

`.github/workflows/scrape.yml` downloads the database from the release, appends a new snapshot (`scripts/ingest.py`), rebuilds the small assets (`scripts/export.py`) and uploads everything again.

GitHub silently drops many scheduled workflow runs, so the workflow is triggered hourly by a Cloudflare Worker (`cloudflare/`). The same Worker triggers [consumer-energy-outages](https://github.com/fgregg/consumer-energy-outages).

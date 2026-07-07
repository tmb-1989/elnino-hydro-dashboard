"""Backfill Kariba reservoir data from Wayback Machine snapshots of the ZRA page.

The live page shows only the current month, and turbine discharge only for the
current year — but archive.org has been snapshotting it since 2019. Each
snapshot recovers ~a month of daily turbine discharge plus levels for that
month across three years.

One-off backfill (re-run occasionally to catch newly archived months):
    python3 -m ingest.zra_wayback
"""
import time

import pandas as pd
import requests

from config import USER_AGENT
from ingest.zra import RESERVOIR_URL, parse_reservoir_html
from storage import load_series, save_series

CDX_URL = "http://web.archive.org/cdx/search/cdx"
SNAPSHOT_URL = "https://web.archive.org/web/{ts}id_/" + RESERVOIR_URL
SERIES = "kariba_reservoir_zra"


def list_snapshots() -> list:
    """One snapshot timestamp per calendar month (the latest in each month)."""
    resp = requests.get(
        CDX_URL,
        params={
            "url": RESERVOIR_URL.replace("https://", ""),
            "output": "json",
            "filter": "statuscode:200",
        },
        headers={"User-Agent": USER_AGENT},
        timeout=120,
    )
    resp.raise_for_status()
    rows = resp.json()
    stamps = sorted(r[1] for r in rows[1:])
    by_month = {}
    for ts in stamps:
        by_month[ts[:6]] = ts  # sorted, so the last one per month wins
    return sorted(by_month.values())


def _merge_partial_rows(frames) -> pd.DataFrame:
    """Column-wise merge: for each date take the last non-null value per field.

    Needed because snapshots overlap and cover different column subsets (a
    wayback row may have level but no turbine value that a live scrape has).
    """
    df = pd.concat(frames, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    merged = df.sort_values("date").groupby("date").last().reset_index()
    return merged


def backfill(sleep_s=1.5) -> pd.DataFrame:
    stamps = list_snapshots()
    print(f"{len(stamps)} monthly snapshots to fetch "
          f"({stamps[0][:6]} -> {stamps[-1][:6]})")
    frames, failed = [], []
    for ts in stamps:
        try:
            resp = requests.get(
                SNAPSHOT_URL.format(ts=ts),
                headers={"User-Agent": USER_AGENT},
                timeout=90,
            )
            resp.raise_for_status()
            wide = parse_reservoir_html(resp.text)
            frames.append(wide)
            span = f"{wide['date'].min().date()} -> {wide['date'].max().date()}"
            td = (
                wide["turbine_discharge_m3s"].notna().sum()
                if "turbine_discharge_m3s" in wide.columns
                else 0
            )
            print(f"  {ts[:8]}: {len(wide)} rows ({span}), {td} turbine obs")
        except Exception as exc:
            failed.append(ts)
            print(f"  {ts[:8]}: FAILED ({str(exc)[:80]})")
        time.sleep(sleep_s)

    existing = load_series(SERIES)
    if not existing.empty:
        frames.append(existing)  # appended last so live data wins on conflict
    merged = _merge_partial_rows(frames)
    saved = save_series(merged, SERIES)
    td = saved.dropna(subset=["turbine_discharge_m3s"])
    print(
        f"\nmerged: {len(saved)} daily rows {saved['date'].min().date()} -> "
        f"{saved['date'].max().date()}; turbine discharge on {len(td)} days "
        f"({td['date'].min().date()} -> {td['date'].max().date()})"
    )
    if failed:
        print(f"failed snapshots: {[f[:8] for f in failed]}")
    return saved


if __name__ == "__main__":
    backfill()

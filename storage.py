"""Tidy time-series storage: one parquet file per series, append + dedup."""
from datetime import datetime, timezone

import pandas as pd

from config import RAW, SERIES


def save_series(df: pd.DataFrame, name: str, key_cols=("date",)) -> pd.DataFrame:
    """Append `df` to data/series/<name>.parquet, deduplicating on key_cols.

    Later observations win (so a revised value replaces the old one).
    Returns the full merged frame.
    """
    path = SERIES / f"{name}.parquet"
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"])
    if path.exists():
        old = pd.read_parquet(path)
        df = pd.concat([old, df], ignore_index=True)
    df = (
        df.sort_values("date")
        .drop_duplicates(subset=list(key_cols), keep="last")
        .reset_index(drop=True)
    )
    df.to_parquet(path, index=False)
    return df


def load_series(name: str) -> pd.DataFrame:
    path = SERIES / f"{name}.parquet"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


def snapshot_raw(content: bytes, source: str, ext: str) -> str:
    """Keep a timestamped copy of raw source payloads for provenance."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = RAW / f"{source}_{stamp}.{ext}"
    path.write_bytes(content)
    return str(path)


def status() -> pd.DataFrame:
    """Last observation date and row count per stored series."""
    rows = []
    for path in sorted(SERIES.glob("*.parquet")):
        df = pd.read_parquet(path)
        rows.append(
            {
                "series": path.stem,
                "rows": len(df),
                "first": df["date"].min(),
                "last": df["date"].max(),
            }
        )
    return pd.DataFrame(rows)

"""NASA GSFC Global Water Monitor (G-REALM successor) 10-day lake altimetry.

Public bulk archive (~320MB, all ~570 lakes, updated ~weekly):
  https://earth.gsfc.nasa.gov/gwm/zip/lake.10.tar.gz

Per-lake files `lake<ID>.10d.2.txt`: header, then whitespace rows where
col 3 = YYYYMMDD, col 15 = height in EGM2008 datum (m above MSL,
9999.99 = missing), col 7 = estimated error, col 14 = ice flag.

The archive is cached under data/cache/ and only re-downloaded when older
than MAX_AGE_DAYS; target-lake files are kept extracted in data/cache/gwm/.
"""
import gzip
import tarfile
import time
from datetime import datetime

import pandas as pd
import requests

from config import DATA, USER_AGENT
from storage import save_series

ARCHIVE_URL = "https://earth.gsfc.nasa.gov/gwm/zip/lake.10.tar.gz"
CACHE = DATA / "cache"
GWM_DIR = CACHE / "gwm"
MAX_AGE_DAYS = 7

# watchlist id -> GWM lake id (from WATER-MONITOR.LakesReservoirs.10day.xlsx).
# Itezhi-Tezhi is not in GWM (too small for the nadir altimeter product);
# it is covered via DAHITI instead.
GWM_IDS = {
    "kariba": "000394",
    "cahora_bassa": "000414",
    "mweru": "000416",
    "malawi": "000317",
    "tanganyika": "000315",
}


def _fresh(path, max_age_days=MAX_AGE_DAYS):
    return path.exists() and (time.time() - path.stat().st_mtime) < max_age_days * 86400


def _valid_gzip(path):
    """True if `path` is a complete, readable gzip archive (not a truncated download)."""
    if not path.exists():
        return False
    try:
        with gzip.open(path, "rb") as fh:
            while fh.read(1 << 20):
                pass
        return True
    except (OSError, EOFError):
        return False


def refresh_cache(force=False):
    """Ensure fresh per-lake files in data/cache/gwm/ (downloads archive if stale)."""
    GWM_DIR.mkdir(parents=True, exist_ok=True)
    wanted = {lid: GWM_DIR / f"lake{gid}.10d.2.txt" for lid, gid in GWM_IDS.items()}
    if not force and all(_fresh(p) for p in wanted.values()):
        return wanted

    archive = CACHE / "lake.10.tar.gz"
    # A prior download that timed out mid-stream leaves a truncated archive whose
    # mtime is recent, so _fresh() alone would trust it for MAX_AGE_DAYS. Download
    # to a temp path, verify it is a complete gzip, and only then swap it in.
    if force or not _fresh(archive) or not _valid_gzip(archive):
        tmp = archive.with_suffix(archive.suffix + ".tmp")
        with requests.get(
            ARCHIVE_URL, headers={"User-Agent": USER_AGENT}, stream=True, timeout=1800
        ) as resp:
            resp.raise_for_status()
            with open(tmp, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=1 << 20):
                    fh.write(chunk)
        if not _valid_gzip(tmp):
            tmp.unlink(missing_ok=True)
            raise IOError("GWM archive failed gzip integrity check after download")
        tmp.replace(archive)

    with tarfile.open(archive, "r:gz") as tar:
        names = set(tar.getnames())
        for lid, path in wanted.items():
            member = path.name
            if member in names:
                path.write_bytes(tar.extractfile(member).read())
            else:
                print(f"  gwm: {member} not in archive ({lid})")
    return wanted


def parse_lake_file(path) -> pd.DataFrame:
    rows = []
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) != 16 or not parts[0][0].isalpha() or parts[0] == "Column":
            continue
        if parts[2] == "99999999":
            continue
        level = float(parts[14])
        if level > 9000:
            continue
        rows.append(
            {
                "date": datetime.strptime(parts[2], "%Y%m%d"),
                "level_m": level,
                "error_m": float(parts[6]) if float(parts[6]) < 99 else None,
                "mission": parts[0],
                "ice_flag": int(parts[13]),
            }
        )
    return pd.DataFrame(rows)


def run(force=False):
    paths = refresh_cache(force=force)
    out = {}
    for lid, path in paths.items():
        if not path.exists():
            out[lid] = "missing"
            continue
        df = parse_lake_file(path)
        if df.empty:
            out[lid] = "no valid rows"
            continue
        saved = save_series(df, f"altimetry_gwm_{lid}")
        last = saved.iloc[-1]
        out[lid] = f"{len(saved)} rows, last {last['date'].date()} = {last['level_m']:.2f}m"
    return out


if __name__ == "__main__":
    print(run())

"""CPC ENSO indices: weekly Nino SSTs and the seasonal ONI.

Sources (plain text, no auth):
  https://www.cpc.ncep.noaa.gov/data/indices/wksst9120.for  (weekly, 1990 normals)
  https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt  (3-month running ONI)
"""
import re
from datetime import datetime

import pandas as pd
import requests

from config import USER_AGENT
from storage import save_series, snapshot_raw

WEEKLY_URL = "https://www.cpc.ncep.noaa.gov/data/indices/wksst9120.for"
ONI_URL = "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt"

# ONI season code -> center month
_SEASONS = {
    "DJF": 1, "JFM": 2, "FMA": 3, "MAM": 4, "AMJ": 5, "MJJ": 6,
    "JJA": 7, "JAS": 8, "ASO": 9, "SON": 10, "OND": 11, "NDJ": 12,
}

_WEEK_RE = re.compile(r"^\s*(\d{2}[A-Z]{3}\d{4})")
_NUM_RE = re.compile(r"-?\d+\.\d")


def fetch_nino_weekly() -> pd.DataFrame:
    resp = requests.get(WEEKLY_URL, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    snapshot_raw(resp.content, "cpc_nino_weekly", "txt")
    rows = []
    for line in resp.text.splitlines():
        m = _WEEK_RE.match(line)
        if not m:
            continue
        nums = _NUM_RE.findall(line[m.end():])
        if len(nums) != 8:
            continue
        date = datetime.strptime(m.group(1).title(), "%d%b%Y")
        vals = [float(x) for x in nums]
        rows.append(
            {
                "date": date,
                "nino12_sst": vals[0], "nino12_anom": vals[1],
                "nino3_sst": vals[2], "nino3_anom": vals[3],
                "nino34_sst": vals[4], "nino34_anom": vals[5],
                "nino4_sst": vals[6], "nino4_anom": vals[7],
            }
        )
    df = pd.DataFrame(rows)
    return save_series(df, "enso_nino_weekly")


def fetch_oni() -> pd.DataFrame:
    resp = requests.get(ONI_URL, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    snapshot_raw(resp.content, "cpc_oni", "txt")
    rows = []
    for line in resp.text.splitlines():
        parts = line.split()
        if len(parts) != 4 or parts[0] not in _SEASONS:
            continue
        year = int(parts[1])
        rows.append(
            {
                "date": datetime(year, _SEASONS[parts[0]], 1),
                "season": parts[0],
                "sst_total": float(parts[2]),
                "oni_anom": float(parts[3]),
            }
        )
    df = pd.DataFrame(rows)
    return save_series(df, "enso_oni")


def run():
    weekly = fetch_nino_weekly()
    oni = fetch_oni()
    latest = weekly.iloc[-1]
    return {
        "nino_weekly_rows": len(weekly),
        "oni_rows": len(oni),
        "latest_week": str(latest["date"].date()),
        "latest_nino34_anom": latest["nino34_anom"],
    }


if __name__ == "__main__":
    print(run())

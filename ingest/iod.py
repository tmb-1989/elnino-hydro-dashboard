"""Indian Ocean Dipole Mode Index (DMI) from NOAA PSL.

Source (plain text, no auth), monthly back to 1870:
  https://psl.noaa.gov/gcos_wgsp/Timeseries/Data/dmi.had.long.data

DMI = SST anomaly (50-70E, 10S-10N) minus SST anomaly (90-110E, 10S-0),
computed on HadISST1.1. Positive DMI = warm west / cool east = wet East
African short rains.

Why this series matters: for the Oct-Dec short rains over the Horn and the
Kenyan ASAL the IOD is a STRONGER predictor than ENSO. The 2019 extreme
positive event produced regional flooding; the 2020-22 negative-IOD and
La Nina overlap produced five consecutive failed seasons. Zones scored on
ENSO alone will miss both.

LATENCY WARNING — read before trusting this in-season:
  HadISST1.1 publishes ~2 to 2.5 months behind. As of Aug 2026 the freshest
  value is May 2026. That is ~100 days old, which EXCEEDS risk.py's
  STALE_DAYS = 75, so a naive wiring would gate this series out during
  Jul-Sep — precisely the months when the OND outlook is being formed.

  Two honest options, neither free:
    (a) allow a longer staleness budget for this series specifically. The DMI
        is a slow seasonal index and a 2-month-old value still carries real
        information about OND, but this is a genuine weakening.
    (b) compute a near-real-time DMI from NOAA OISST v2.1 over the same two
        boxes (~1 week lag). More work — netCDF via PSL THREDDS, roughly a
        day — and it is the proper fix.
  `run()` reports `lag_days` so the decision is made on the live number
  rather than on this comment.

Missing months are coded -9999.0 and dropped.

Pre-1950 HadISST coverage in the Indian Ocean is thin. The full record is
stored, but any z-scoring in the risk layer should consider a 1950 cutoff
rather than normalising against 19th-century values.
"""
from datetime import datetime

import pandas as pd
import requests

from config import USER_AGENT
from storage import save_series, snapshot_raw

DMI_URL = "https://psl.noaa.gov/gcos_wgsp/Timeseries/Data/dmi.had.long.data"
MISSING = -9999.0


def fetch_dmi() -> pd.DataFrame:
    resp = requests.get(DMI_URL, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    snapshot_raw(resp.content, "psl_dmi_had_long", "txt")

    rows = []
    for line in resp.text.splitlines():
        parts = line.split()
        # data lines are: <year> then exactly 12 monthly values
        if len(parts) != 13:
            continue
        try:
            year = int(parts[0])
            vals = [float(x) for x in parts[1:]]
        except ValueError:
            continue
        if not 1800 <= year <= 2100:
            continue
        for month, val in enumerate(vals, start=1):
            if val == MISSING:
                continue
            rows.append({"date": datetime(year, month, 1), "dmi": val})

    if not rows:
        raise ValueError(
            "no DMI rows parsed — PSL changed the fixed-width layout? "
            "check the raw snapshot in data/raw/"
        )
    df = pd.DataFrame(rows)
    return save_series(df, "iod_dmi")


def run():
    df = fetch_dmi()
    latest = df.iloc[-1]
    lag_days = (pd.Timestamp.now().normalize() - latest["date"]).days
    out = {
        "rows": len(df),
        "range": f"{df.iloc[0]['date'].date()} -> {latest['date'].date()}",
        "latest_dmi": round(float(latest["dmi"]), 3),
        "lag_days": lag_days,
    }
    if lag_days > 75:
        out["stale_vs_risk_py"] = (
            f"{lag_days}d exceeds STALE_DAYS=75 — this series would be "
            "dropped from the composite today; see module docstring"
        )
    return out


if __name__ == "__main__":
    print(run())

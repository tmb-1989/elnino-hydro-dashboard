"""Does the ENSO signal reach the southern African maize belts?

The premise for adding these zones was that the Zambezi headwaters are the
wrong place to look for an El Nino crop signal. The Kariba catchment sits
northwest, in Angola and NW Zambia, and is empirically insensitive: the three
strongest El Ninos on record delivered 87, 97 and 98 percent of its median
rainfall. The maize belts sit south and east, where the teleconnection is
expected to be stronger. 2015/16 is the case in point — Kariba catchment took
98 percent of normal while the South African crop failed outright.

That premise is a hypothesis, not a result. This module tests it the same way
eth_kiremt was tested before it was allowed to feed anything: correlate the
zone's season rainfall against the DJF ONI over the full CHIRPS record, and
score it against a control whose answer is already known.

TWO WINDOWS, because they answer different questions:
  season   Nov-Mar total. What the reservoir and the annual crop balance see.
  flower   Jan-Feb total. When maize tassels and fills grain. A dry spell here
           destroys yield in a season whose total looks adequate, which is
           what happened in February 2024.

CONTROL: the Kariba catchment (rain_kariba_daily). Its season correlation with
DJF ONI is about -0.49. A maize zone that scores meaningfully stronger than
that supports the premise. One that scores the same or weaker refutes it, and
the zone should not carry an ENSO-driven weight in any score.

Usage:  python3 validate_southern_zones.py
"""
import numpy as np
import pandas as pd

from ingest.chirps_zones import SOUTHERN_ZONES
from storage import load_series

FIRST_SEASON = 1981
CONTROL = "kariba"

WINDOWS = {
    "season": ((11, 1), (3, 31)),   # Nov y -> Mar y+1
    "flower": ((1, 1), (2, 28)),    # Jan-Feb y+1 only
}


def season_totals(series_name: str, window: str) -> pd.Series:
    daily = load_series(series_name)
    if daily.empty:
        return pd.Series(dtype=float)
    (m0, d0), (m1, d1) = WINDOWS[window]
    out = {}
    for y in range(FIRST_SEASON, 2026):
        y0 = y if m0 >= 11 else y + 1
        start = pd.Timestamp(y0, m0, d0)
        end = pd.Timestamp(y + 1, m1, d1)
        sel = daily[(daily["date"] >= start) & (daily["date"] <= end)]
        expected = (end - start).days * 0.9
        if len(sel) >= expected:
            out[y] = sel["precip_mm"].sum()
    return pd.Series(out, name=series_name)


def djf_oni() -> pd.Series:
    """DJF ONI indexed by season start year (DJF falls in year+1)."""
    oni = load_series("enso_oni")
    djf = oni[oni["season"] == "DJF"]
    return pd.Series(djf["oni_anom"].values,
                     index=djf["date"].dt.year.values - 1)


def score(series_name: str, label: str, oni: pd.Series) -> list:
    rows = []
    for window in WINDOWS:
        tot = season_totals(series_name, window)
        df = pd.concat([tot.rename("mm"), oni.rename("oni")], axis=1).dropna()
        if len(df) < 20:
            continue
        r = float(np.corrcoef(df["oni"], df["mm"])[0, 1])
        med = df["mm"].median()
        # El Nino composite: mean rainfall in DJF ONI >= +1.0 seasons
        strong = df[df["oni"] >= 1.0]
        rows.append({
            "zone": label,
            "window": window,
            "n": len(df),
            "corr_vs_ONI": round(r, 2),
            "median_mm": round(med),
            "n_elnino": len(strong),
            "elnino_pct_of_median": round(100 * strong["mm"].mean() / med),
        })
    return rows


def main():
    oni = djf_oni()
    rows = []
    for zone in SOUTHERN_ZONES:
        rows += score(f"rain_{zone}_daily", zone, oni)
    rows += score(f"rain_{CONTROL}_daily", f"{CONTROL} (CONTROL)", oni)
    df = pd.DataFrame(rows)
    print(df.to_string(index=False))
    print("\nreading: corr_vs_ONI is Pearson r of season rainfall on DJF ONI.")
    print("More negative = stronger El Nino drought signal. The control sits")
    print("near -0.49; a maize zone must beat that to justify the premise.")
    print("elnino_pct_of_median = mean rainfall in DJF ONI >= +1.0 seasons,")
    print("as a percent of that zone's own median. Below ~85 is a real hit.")


if __name__ == "__main__":
    main()

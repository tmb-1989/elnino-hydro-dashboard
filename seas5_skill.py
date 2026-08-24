"""Backtest SEAS5 rainfall forecast skill against observed CHIRPS.

For a given initialisation month, ECMWF's 1993-2016 hindcast gives 25
members per year. We score the ensemble median against CHIRPS basin totals
for the season months the init actually covers (leads 1-6).

Skill measures, all on n=24 seasons:
  corr        Pearson r, ensemble median vs observed
  tercile     % of years the forecast tercile matched the observed tercile
              (33% = chance; +/-10pp standard error at this sample size)
  dry-8       of the 8 driest observed seasons, how many the forecast also
              ranked in its driest 8 (2.7 = chance)
  spread      forecast median range vs observed range — a model with no
              signal collapses toward climatology and under-disperses

Usage:  python3 seas5_skill.py 7 10      # test July and October inits
"""
import calendar
import sys

import netCDF4
import numpy as np
import pandas as pd

from ingest.seas5 import CACHE, HINDCAST_YEARS, SEASON_MONTHS, _basin_mask, _retrieve
from storage import load_series

BASINS = ("kariba", "kafue")


def lead_months(init_month):
    """lead index (1-6) -> calendar month, restricted to the Nov-Mar season."""
    return [(k, (init_month + k) % 12 or 12) for k in range(1, 7)
            if ((init_month + k) % 12 or 12) in SEASON_MONTHS]


def hindcast_path(init_month):
    path = CACHE / f"hindcast_m{init_month:02d}.nc"
    if not path.exists():
        print(f"  fetching hindcast for init month {init_month:02d}...")
        _retrieve(path, HINDCAST_YEARS, init_month)
    return path


def score(init_month):
    covered = lead_months(init_month)
    ds = netCDF4.Dataset(hindcast_path(init_month))
    lats, lons = ds.variables["latitude"][:], ds.variables["longitude"][:]
    frt = ds.variables["forecast_reference_time"]
    years = [d.year for d in netCDF4.num2date(frt[:], frt.units)]
    tp = np.array(ds.variables["tprate"][:])  # (member, year, lead, lat, lon)

    rows = []
    for basin in BASINS:
        mask = _basin_mask(lats, lons, basin)
        fc = np.zeros(tp.shape[:2])
        for lead, month in covered:
            cell = tp[:, :, lead - 1, :, :][..., mask].mean(axis=-1)
            nd = calendar.monthrange(2001, month)[1]
            fc += cell * nd * 86400 * 1000.0
        fc_med = np.median(fc, axis=0)

        daily = load_series(f"rain_{basin}_daily")
        obs = []
        for y in years:
            tot = 0.0
            for _, m in covered:
                yy = y if m >= 11 else y + 1
                nd = calendar.monthrange(yy, m)[1]
                s = daily[(daily["date"] >= f"{yy}-{m:02d}-01")
                          & (daily["date"] <= f"{yy}-{m:02d}-{nd}")]
                tot += s["precip_mm"].sum()
            obs.append(tot)
        obs = np.array(obs)

        ft = pd.qcut(fc_med, 3, labels=False)
        ot = pd.qcut(obs, 3, labels=False)
        dry_obs = set(np.argsort(obs)[:8])
        dry_fc = set(np.argsort(fc_med)[:8])
        rows.append({
            "init": f"{calendar.month_abbr[init_month]}",
            "basin": basin,
            "months": "".join(calendar.month_abbr[m][0] for _, m in covered),
            "lead": f"{covered[0][0]}-{covered[-1][0]}",
            "corr": round(float(np.corrcoef(fc_med, obs)[0, 1]), 2),
            "tercile_hit": f"{(ft == ot).mean():.0%}",
            "dry8": f"{len(dry_obs & dry_fc)}/8",
            "fc_range_mm": int(fc_med.max() - fc_med.min()),
            "obs_range_mm": int(obs.max() - obs.min()),
        })
    ds.close()
    return rows


if __name__ == "__main__":
    inits = [int(a) for a in sys.argv[1:]] or [7, 10]
    out = []
    for m in inits:
        out.extend(score(m))
    df = pd.DataFrame(out)
    print(df.to_string(index=False))
    print("\nchance levels: tercile 33%, dry8 2.7/8. n=24 seasons "
          "(1993-2016), so tercile SE is ~10pp.")

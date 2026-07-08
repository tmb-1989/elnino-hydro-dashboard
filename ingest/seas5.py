"""ECMWF SEAS5 seasonal precipitation forecast via the Copernicus CDS API.

Needs ~/.cdsapirc:
    url: https://cds.climate.copernicus.eu/api
    key: <personal access token>
and the 'seasonal-monthly-single-levels' dataset licence accepted on the CDS
website (first request fails with a licence error otherwise).

For the latest available init month, pulls all 51 ensemble members' monthly
precipitation (leads 1-6) plus the 1993-2016 hindcast for the same init
month (cached per calendar month), averages both over each basin polygon,
and expresses each member's Nov-Mar total as a ratio to the hindcast
climatology for the same covered months. Early in the year only part of the
season is within lead range — `months_covered` records which.
"""
import calendar
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from config import DATA
from storage import load_series, save_series

AREA = [-8, 21, -19, 31]  # N, W, S, E — covers both catchments
CACHE = DATA / "cache" / "seas5"
DATASET = "seasonal-monthly-single-levels"
HINDCAST_YEARS = [str(y) for y in range(1993, 2017)]
SEASON_MONTHS = [11, 12, 1, 2, 3]  # Nov-Mar


def _client():
    import cdsapi
    return cdsapi.Client(quiet=True)


def _retrieve(path: Path, years, month: int):
    req = {
        "originating_centre": "ecmwf",
        "system": "51",
        "variable": "total_precipitation",
        "product_type": "monthly_mean",
        "year": years,
        "month": f"{month:02d}",
        "leadtime_month": ["1", "2", "3", "4", "5", "6"],
        "area": AREA,
        "data_format": "netcdf",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    _client().retrieve(DATASET, req, str(path))
    return path


def _basin_mask(lats, lons, basin: str):
    from shapely.geometry import Point, shape
    geom = shape(json.loads((DATA / "basins" / f"{basin}.geojson").read_text())["geometry"])
    mask = np.zeros((len(lats), len(lons)), dtype=bool)
    for i, la in enumerate(lats):
        for j, lo in enumerate(lons):
            mask[i, j] = geom.contains(Point(float(lo), float(la)))
    if not mask.any():
        raise ValueError(f"{basin}: no grid cells inside polygon")
    return mask


def _open_tp(path: Path):
    """Return (tprate array [member, lead, lat, lon] (or with year dim), dims info)."""
    import netCDF4
    ds = netCDF4.Dataset(path)
    var = None
    for name in ("tprate", "tp", "total_precipitation"):
        if name in ds.variables:
            var = ds.variables[name]
            break
    if var is None:
        raise ValueError(f"no precip variable in {path.name}: {list(ds.variables)}")
    lat_name = "latitude" if "latitude" in ds.variables else "lat"
    lon_name = "longitude" if "longitude" in ds.variables else "lon"
    return ds, var, ds.variables[lat_name][:], ds.variables[lon_name][:]


def _lead_valid_months(init_month: int):
    """lead index (0-based for leadtime_month 1..6) -> calendar month."""
    return {k: (init_month + k) % 12 or 12 for k in range(1, 7)}


def _basin_member_totals(path: Path, init_month: int, basin: str):
    """Per member (and per year, if hindcast): Nov-Mar total mm within leads.

    Returns (totals: ndarray[..., members], months_covered: list[int]).
    Precip is a mean rate (m/s); mm for a month = rate * seconds * 1000.
    """
    ds, var, lats, lons = _open_tp(path)
    mask = _basin_mask(lats, lons, basin)
    dims = var.dimensions
    data = np.array(var[:])  # squeeze handled below
    # normalise axis order to (..., lead, lat, lon) with member first-ish:
    # typical dims: ('number','forecastMonth','latitude','longitude') or with
    # ('indexing_time'/'forecast_reference_time') for multi-year hindcasts.
    lead_axis = None
    for cand in ("forecastMonth", "leadtime_month", "forecast_month"):
        if cand in dims:
            lead_axis = dims.index(cand)
            break
    if lead_axis is None:
        raise ValueError(f"no lead dimension in {dims}")
    lead_to_month = _lead_valid_months(init_month)
    covered = [
        (k, m) for k, m in lead_to_month.items() if m in SEASON_MONTHS
    ]
    parts = []
    for k, m in covered:
        sl = [slice(None)] * data.ndim
        sl[lead_axis] = k - 1
        field = data[tuple(sl)]  # (..., lat, lon)
        cell = field[..., mask].mean(axis=-1)  # basin mean rate, m/s
        year_for_month = 1  # placeholder; mm uses month length only
        ndays = calendar.monthrange(2027 if m < 6 else 2026, m)[1]
        parts.append(cell * ndays * 86400 * 1000.0)  # -> mm
    totals = np.sum(parts, axis=0)
    ds.close()
    return totals, [m for _, m in covered]


def latest_init() -> tuple:
    """Most recent init (year, month) likely to be published (~5th of month)."""
    now = datetime.now()
    if now.day >= 6:
        return now.year, now.month
    prev = now.month - 1 or 12
    return (now.year if prev != 12 else now.year - 1), prev


def run():
    year, month = latest_init()
    fcst_path = CACHE / f"fcst_{year}{month:02d}.nc"
    hind_path = CACHE / f"hindcast_m{month:02d}.nc"
    if not fcst_path.exists():
        try:
            _retrieve(fcst_path, [str(year)], month)
        except Exception as exc:
            # init month not yet published -> fall back one month
            month = month - 1 or 12
            year = year if month != 12 else year - 1
            fcst_path = CACHE / f"fcst_{year}{month:02d}.nc"
            hind_path = CACHE / f"hindcast_m{month:02d}.nc"
            if not fcst_path.exists():
                print(f"  falling back to {year}-{month:02d} init ({exc})")
                _retrieve(fcst_path, [str(year)], month)
    if not hind_path.exists():
        _retrieve(hind_path, HINDCAST_YEARS, month)

    out = {}
    init_date = datetime(year, month, 1)
    for basin in ("kariba", "kafue"):
        fcst, months = _basin_member_totals(fcst_path, month, basin)
        hind, _ = _basin_member_totals(hind_path, month, basin)
        fcst = fcst.reshape(-1)          # members
        hind_flat = hind.reshape(-1)     # hindcast years x members
        climo = float(hind_flat.mean())
        p33, p67 = np.percentile(hind_flat, [33.3, 66.7])
        rows = pd.DataFrame(
            {
                "date": init_date,
                "member": np.arange(len(fcst)),
                "fcst_mm": np.round(fcst, 1),
                "climo_mm": round(climo, 1),
                "ratio": np.round(fcst / climo, 3),
                # hindcast terciles as ratios, for below/above-normal shares
                "climo_p33_ratio": round(float(p33) / climo, 3),
                "climo_p67_ratio": round(float(p67) / climo, 3),
                "months_covered": ",".join(str(m) for m in months),
            }
        )
        save_series(rows, f"seas5_{basin}", key_cols=("date", "member"))
        out[basin] = (
            f"init {year}-{month:02d}, {len(fcst)} members, months {months}, "
            f"median {np.median(fcst / climo):.0%} of hindcast climo"
        )
    return out


if __name__ == "__main__":
    print(run())

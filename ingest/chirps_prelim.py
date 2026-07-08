"""CHIRPS preliminary pentads: low-latency tail for the basin rainfall series.

ClimateSERV (ingest/chirps.py) serves final CHIRPS only, ~5-6 weeks behind.
CHC publishes preliminary pentads within ~2-3 days of each pentad's end:
  https://data.chc.ucsb.edu/products/CHIRPS-2.0/prelim/global_pentad/tifs/

Each global 0.05-degree GeoTIFF is ~57MB, but GDAL /vsicurl/ windowed reads
fetch only our lat/lon box (~4s per pentad). Basin means use the same
HydroBASINS polygons as the final series, rasterised once to the CHIRPS grid
and cached. Prelim pentads are stored in a separate series
(rain_<basin>_prelim) and only ever displayed beyond the final series'
cutoff — final data always wins as it arrives.
"""
import calendar
import re
from datetime import datetime

import numpy as np
import pandas as pd
import requests

from config import DATA, USER_AGENT
from ingest.chirps import basin_geometry
from storage import load_series, save_series

LIST_URL = "https://data.chc.ucsb.edu/products/CHIRPS-2.0/prelim/global_pentad/tifs/"
VSICURL = "/vsicurl/" + LIST_URL
# W, S, E, N — covers both catchments
BBOX = (21.0, -19.0, 31.0, -8.0)
BASINS = ("kariba", "kafue")

_TIF_RE = re.compile(r"chirps-v2\.0\.(\d{4})\.(\d{2})\.(\d)\.tif")


def _pentad_span(year, month, p):
    """(start_date, n_days) for pentad p (1-6) of a month."""
    start_day = (p - 1) * 5 + 1
    if p < 6:
        ndays = 5
    else:
        ndays = calendar.monthrange(year, month)[1] - 25
    return datetime(year, month, start_day), ndays


def list_pentads():
    resp = requests.get(LIST_URL, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    out = []
    for m in _TIF_RE.finditer(resp.text):
        year, month, p = int(m[1]), int(m[2]), int(m[3])
        start, ndays = _pentad_span(year, month, p)
        out.append({"file": m[0], "start": start, "ndays": ndays})
    # listing repeats names (href + link text); dedup and sort
    seen, uniq = set(), []
    for e in sorted(out, key=lambda e: e["start"]):
        if e["file"] not in seen:
            seen.add(e["file"])
            uniq.append(e)
    return uniq


def _grid_and_masks(src):
    """Boolean basin masks on the windowed CHIRPS grid (cached)."""
    from rasterio.windows import from_bounds
    from shapely.geometry import Point, shape

    win = from_bounds(*BBOX, src.transform).round_offsets().round_lengths()
    masks = {}
    todo = []
    for basin in BASINS:
        path = DATA / "cache" / f"chirps_prelim_mask_{basin}.npy"
        if path.exists():
            masks[basin] = np.load(path)
        else:
            todo.append((basin, path))
    if todo:
        rows = np.arange(int(win.row_off), int(win.row_off + win.height))
        cols = np.arange(int(win.col_off), int(win.col_off + win.width))
        # cell centers
        xs = src.transform.c + (cols + 0.5) * src.transform.a
        ys = src.transform.f + (rows + 0.5) * src.transform.e
        for basin, path in todo:
            geom = shape(basin_geometry(basin))
            mask = np.zeros((len(ys), len(xs)), dtype=bool)
            for i, la in enumerate(ys):
                for j, lo in enumerate(xs):
                    mask[i, j] = geom.contains(Point(float(lo), float(la)))
            np.save(path, mask)
            masks[basin] = mask
    return win, masks


def fetch_pentad(entry, win, masks):
    import rasterio

    with rasterio.open(VSICURL + entry["file"]) as src:
        arr = src.read(1, window=win)
    arr = np.where(arr < -100, np.nan, arr)  # -9999 nodata guard
    out = {}
    for basin, mask in masks.items():
        m = mask[: arr.shape[0], : arr.shape[1]]
        out[basin] = float(np.nanmean(arr[m]))
    return out


def run():
    import rasterio

    finals = {b: load_series(f"rain_{b}_daily") for b in BASINS}
    cutoff = min(
        (df["date"].max() for df in finals.values() if not df.empty),
        default=None,
    )
    if cutoff is None:
        return {"status": "no final CHIRPS series yet — run ingest.chirps first"}
    pentads = [e for e in list_pentads() if e["start"] > cutoff]
    if not pentads:
        return {"status": f"final data current to {cutoff.date()}, no prelim needed"}

    with rasterio.open(VSICURL + pentads[-1]["file"]) as src:
        win, masks = _grid_and_masks(src)

    rows = {b: [] for b in BASINS}
    for entry in pentads:
        means = fetch_pentad(entry, win, masks)
        for basin, mm in means.items():
            rows[basin].append(
                {
                    "date": entry["start"],
                    "precip_mm": round(mm, 2),
                    "ndays": entry["ndays"],
                }
            )
    out = {}
    for basin in BASINS:
        df = pd.DataFrame(rows[basin])
        saved = save_series(df, f"rain_{basin}_prelim")
        last = df.iloc[-1]
        out[basin] = (
            f"{len(df)} prelim pentads past final cutoff {cutoff.date()}, "
            f"latest {last['date'].date()} = {last['precip_mm']}mm"
        )
    return out


if __name__ == "__main__":
    print(run())

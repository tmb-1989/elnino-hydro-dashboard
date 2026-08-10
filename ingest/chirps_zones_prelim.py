"""CHIRPS preliminary pentads for the East African crop zones.

Same source and method as ingest/chirps_prelim.py, different polygons. See
that module for the GeoTIFF layout and the /vsicurl/ windowed read.

WHY THIS MATTERS MORE HERE THAN FOR KARIBA: final CHIRPS runs 5 to 6 weeks
behind. The Ethiopian kiremt runs Jun-Sep, so in mid-August the final series
reaches only late June and covers about one third of the season. Without the
preliminary tail there is no in-season read on the harvest that the model is
currently calling. For the southern Africa basins the season runs Nov-Apr and
the reservoir level covers the gap; East Africa has no equivalent state
variable, so the rainfall tail is the only in-season observation.

The zone polygons are rectangles, so the masks are computed from the cell
centre coordinates directly. ingest/chirps_prelim.py runs point-in-polygon
per cell because its catchments are irregular; that is unnecessary here and
much slower over this larger window.

Preliminary values are stored in rain_<zone>_prelim and are only ever used
beyond the final series cutoff. Final data always wins as it arrives.
"""
import numpy as np
import pandas as pd

from ingest.chirps_prelim import VSICURL, list_pentads
from ingest.chirps_zones import ZONES
from storage import load_series, save_series

# W, S, E, N — one window covering all five zones
BBOX = (31.4, -11.0, 41.0, 15.0)

MAX_PLAUSIBLE_MM = 500.0


def _window_and_masks(src):
    """Read window over BBOX plus a boolean mask per zone."""
    from rasterio.windows import from_bounds

    win = from_bounds(*BBOX, src.transform).round_offsets().round_lengths()
    rows = np.arange(int(win.row_off), int(win.row_off + win.height))
    cols = np.arange(int(win.col_off), int(win.col_off + win.width))
    xs = src.transform.c + (cols + 0.5) * src.transform.a   # lon of centres
    ys = src.transform.f + (rows + 0.5) * src.transform.e   # lat of centres

    masks = {}
    for zone, (lon0, lat0, lon1, lat1) in ZONES.items():
        in_x = (xs >= lon0) & (xs <= lon1)
        in_y = (ys >= lat0) & (ys <= lat1)
        mask = in_y[:, None] & in_x[None, :]
        if not mask.any():
            raise ValueError(f"{zone}: no CHIRPS cells inside the box")
        masks[zone] = mask
    return win, masks


def fetch_pentad(entry, win, masks):
    import rasterio

    with rasterio.open(VSICURL + entry["file"]) as src:
        arr = src.read(1, window=win)
    arr = np.where(arr < -100, np.nan, arr)      # -9999 nodata guard
    out = {}
    for zone, mask in masks.items():
        m = mask[: arr.shape[0], : arr.shape[1]]
        value = float(np.nanmean(arr[m]))
        if not 0.0 <= value <= MAX_PLAUSIBLE_MM:
            raise ValueError(
                f"{zone} {entry['file']}: mean {value:.2f}mm is not physical")
        out[zone] = value
    return out


def run():
    import rasterio

    cutoffs = {}
    for zone in ZONES:
        final = load_series(f"rain_{zone}_daily")
        if final.empty:
            continue
        cutoffs[zone] = final["date"].max()
    if not cutoffs:
        return {"status": "no final zone series yet — run ingest.chirps_zones first"}

    oldest = min(cutoffs.values())
    pentads = [e for e in list_pentads() if e["start"] > oldest]
    if not pentads:
        return {"status": f"final data current to {oldest.date()}, no prelim needed"}

    with rasterio.open(VSICURL + pentads[-1]["file"]) as src:
        win, masks = _window_and_masks(src)

    rows = {z: [] for z in cutoffs}
    for entry in pentads:
        means = fetch_pentad(entry, win, masks)
        for zone, cutoff in cutoffs.items():
            if entry["start"] > cutoff:
                rows[zone].append({
                    "date": entry["start"],
                    "precip_mm": round(means[zone], 2),
                    "ndays": entry["ndays"],
                })

    out = {}
    for zone, records in rows.items():
        if not records:
            out[zone] = f"current to {cutoffs[zone].date()}, no prelim needed"
            continue
        saved = save_series(pd.DataFrame(records), f"rain_{zone}_prelim")
        last = records[-1]
        out[zone] = (
            f"{len(records)} prelim pentads past {cutoffs[zone].date()}, "
            f"latest {last['date'].date()} = {last['precip_mm']}mm")
    return out


if __name__ == "__main__":
    print(run())

"""CHIRPS preliminary DAILY rainfall for the East African crop zones.

Same source family as ingest/chirps_prelim.py, but the daily product rather
than the pentad product:
  https://data.chc.ucsb.edu/products/CHIRPS-2.0/prelim/global_daily/tifs/p05/

WHY DAILY AND NOT PENTADS: a pentad total cannot resolve a dry spell. 20 mm
in a pentad is either 4 mm on each of five days or 20 mm on one day followed
by four dry days. Those two cases mean opposite things for a crop at
flowering. The onset metric and the dry spell metric both need daily values,
so the pentad product cannot support them. Rows here are one day each, with
the same schema as the final series, so the two concatenate directly.

WHY THE TAIL MATTERS HERE MORE THAN FOR KARIBA: final CHIRPS runs 5 to 6
weeks behind. In mid-August it reaches only late June and covers about a
third of the Ethiopian kiremt. The southern Africa basins do not have this
problem, because the reservoir level carries the state of the system through
the gap. These zones have no equivalent state variable, so the preliminary
rainfall is the only in-season observation.

COST AND WHY THE FILES ARE DOWNLOADED WHOLE: the daily files are gzipped,
and gzip is not seekable, so a windowed read is impossible. Reading them as
/vsigzip//vsicurl/ also fails partway through — GDAL reports
"TIFFReadDirectory:Failed to read directory at offset 57600008", which is
the uncompressed size, so the streamed decompression does not complete.
Each file is therefore downloaded and decompressed locally. A daily file is
2.1 MB compressed against 57.6 MB for an uncompressed pentad file, so this
is cheap. The gap is bounded by the final CHIRPS lag, so a weekly run
fetches at most about 45 days, or roughly 95 MB.

The preliminary product uses fewer stations than the final product and its
values revise. Preliminary rows are only ever used beyond the final cutoff,
and ingest/chirps_zones.py re-fetches a 60 day trailing window so the final
values replace them as they arrive.
"""
import gzip
import re
import time
from datetime import datetime

import numpy as np
import pandas as pd
import requests

from config import USER_AGENT
from ingest.chirps_zones import ZONES
from storage import load_series, save_series

DAILY_ROOT = ("https://data.chc.ucsb.edu/products/CHIRPS-2.0/prelim/"
              "global_daily/tifs/p05/")

# W, S, E, N — one window covering every zone, derived so that adding a zone
# to ingest/chirps_zones.py cannot leave it outside the read window.
_PAD = 0.5
BBOX = (min(z[0] for z in ZONES.values()) - _PAD,
        min(z[1] for z in ZONES.values()) - _PAD,
        max(z[2] for z in ZONES.values()) + _PAD,
        max(z[3] for z in ZONES.values()) + _PAD)

MAX_PLAUSIBLE_MM = 500.0

RETRIES = 3
MIN_RAW_BYTES = 50_000_000   # an uncompressed global 0.05deg grid

# The Climate Hazards Center blocks an IP that requests files in rapid
# succession. It returns 403 for the WHOLE host once tripped, which takes
# ingest/chirps_prelim.py down with it. The block cleared on its own, but do
# not remove this delay. On a 403 the module stops rather than retries,
# because a retry against a rate limit extends the block.
REQUEST_DELAY_S = 3.0


class RateLimited(RuntimeError):
    """The host returned 403. Wait for the block to clear; do not retry."""

_TIF_RE = re.compile(r"chirps-v2\.0\.(\d{4})\.(\d{2})\.(\d{2})\.tif\.gz")


def list_days(year: int):
    """Available preliminary daily GeoTIFFs for `year`, oldest first."""
    url = f"{DAILY_ROOT}{year}/"
    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=60)
    if resp.status_code == 403:
        raise RateLimited(
            "data.chc.ucsb.edu returned 403. Wait for the block to clear.")
    resp.raise_for_status()
    seen, out = set(), []
    for m in _TIF_RE.finditer(resp.text):
        if m[0] in seen:
            continue
        seen.add(m[0])
        out.append({"file": url + m[0],
                    "date": datetime(int(m[1]), int(m[2]), int(m[3]))})
    return sorted(out, key=lambda e: e["date"])


def _window_and_masks(src):
    """Read window over BBOX plus a boolean mask per zone.

    The zones are rectangles, so the masks come straight from the cell centre
    coordinates. ingest/chirps_prelim.py tests each cell against an irregular
    catchment polygon; that is unnecessary here and far slower over this
    larger window.
    """
    from rasterio.windows import from_bounds

    win = from_bounds(*BBOX, src.transform).round_offsets().round_lengths()
    rows = np.arange(int(win.row_off), int(win.row_off + win.height))
    cols = np.arange(int(win.col_off), int(win.col_off + win.width))
    xs = src.transform.c + (cols + 0.5) * src.transform.a   # lon of centres
    ys = src.transform.f + (rows + 0.5) * src.transform.e   # lat of centres

    masks = {}
    for zone, (lon0, lat0, lon1, lat1) in ZONES.items():
        mask = ((ys >= lat0) & (ys <= lat1))[:, None] & \
               ((xs >= lon0) & (xs <= lon1))[None, :]
        if not mask.any():
            raise ValueError(f"{zone}: no CHIRPS cells inside the box")
        masks[zone] = mask
    return win, masks


def _memfile(url):
    """Download the gzipped GeoTIFF and decompress it in memory."""
    from rasterio.io import MemoryFile

    for attempt in range(RETRIES):
        try:
            resp = requests.get(url, headers={"User-Agent": USER_AGENT},
                                timeout=300)
            if resp.status_code == 403:
                raise RateLimited(
                    "data.chc.ucsb.edu returned 403 for the whole host. "
                    "Wait for the block to clear, then run this again.")
            resp.raise_for_status()
            raw = gzip.decompress(resp.content)
            if len(raw) < MIN_RAW_BYTES:
                raise ValueError(
                    f"decompressed to {len(raw)} bytes, expected at least "
                    f"{MIN_RAW_BYTES} — truncated download")
            return MemoryFile(raw)
        except RateLimited:
            raise
        except Exception as exc:      # noqa: BLE001 - transport, retry
            if attempt == RETRIES - 1:
                raise RuntimeError(f"{url}: {exc}") from exc
            time.sleep(2 * (attempt + 1))


def fetch_day(entry, win, masks):
    with _memfile(entry["file"]) as mem, mem.open() as src:
        arr = src.read(1, window=win)
    arr = np.where(arr < -100, np.nan, arr)      # -9999 nodata guard
    out = {}
    for zone, mask in masks.items():
        m = mask[: arr.shape[0], : arr.shape[1]]
        value = float(np.nanmean(arr[m]))
        if not 0.0 <= value <= MAX_PLAUSIBLE_MM:
            raise ValueError(
                f"{zone} {entry['date'].date()}: mean {value:.2f}mm "
                "is not physical")
        out[zone] = value
    return out


def run():
    cutoffs = {}
    for zone in ZONES:
        final = load_series(f"rain_{zone}_daily")
        if not final.empty:
            cutoffs[zone] = final["date"].max()
    if not cutoffs:
        return {"status": "no final zone series yet — run ingest.chirps_zones first"}

    oldest = min(cutoffs.values())
    days = []
    for year in range(oldest.year, datetime.now().year + 1):
        days.extend(e for e in list_days(year) if e["date"] > oldest)
    days.sort(key=lambda e: e["date"])
    if not days:
        return {"status": f"final data current to {oldest.date()}, no prelim needed"}

    with _memfile(days[-1]["file"]) as mem, mem.open() as src:
        win, masks = _window_and_masks(src)

    rows = {z: [] for z in cutoffs}
    for entry in days:
        means = fetch_day(entry, win, masks)
        time.sleep(REQUEST_DELAY_S)
        for zone, cutoff in cutoffs.items():
            if entry["date"] > cutoff:
                rows[zone].append({"date": entry["date"],
                                   "precip_mm": round(means[zone], 2)})

    out = {}
    for zone, records in rows.items():
        if not records:
            out[zone] = f"current to {cutoffs[zone].date()}, no prelim needed"
            continue
        save_series(pd.DataFrame(records), f"rain_{zone}_prelim")
        out[zone] = (f"{len(records)} prelim days past {cutoffs[zone].date()}, "
                     f"latest {records[-1]['date'].date()} = "
                     f"{records[-1]['precip_mm']}mm")
    return out


if __name__ == "__main__":
    print(run())

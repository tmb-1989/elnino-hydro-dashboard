"""CHIRPS basin rainfall via ClimateSERV zonal averaging.

Basin polygons are assembled from HydroBASINS Africa level-6 by walking the
NEXT_DOWN topology upstream from the sub-basin containing each outlet:

  kariba: outlet HYBAS_ID 1061438860 (contains Kariba dam, 28.762E 16.522S),
          UP_AREA 683,379 km2 — the Zambezi catchment feeding Lake Kariba.
  kafue:  outlet HYBAS_ID 1061438780 (lower Kafue Flats, 27.75E 15.85S),
          UP_AREA 156,563 km2 — feeds Itezhi-Tezhi + the Kafue Gorge cascade.

The Kafue joins the Zambezi *below* Kariba, so the two catchments are
disjoint; they are kept as separate series.

Rainfall: ClimateSERV (NASA/USAID SERVIR) computes the polygon-average of
CHIRPS daily precipitation server-side — no gridded downloads needed.
CHIRPS final has ~6-week latency; the prelim product (which ClimateSERV
serves for recent dates) lands within ~days. Each run re-fetches a trailing
window so prelim values get revised to final. Basin GeoJSONs are cached in
data/basins/ (committed — they are derived, stable inputs).
"""
import json
import time
import zipfile
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import pandas as pd
import requests

from config import DATA, USER_AGENT
from storage import load_series, save_series

BASINS_DIR = DATA / "basins"
HYBAS_URL = "https://data.hydrosheds.org/file/HydroBASINS/standard/hybas_af_lev06_v1c.zip"
CSERV = "https://climateserv.servirglobal.net/api"

OUTLETS = {
    "kariba": {"hybas_id": 1061438860, "up_area_km2": 683379.1},
    "kafue": {"hybas_id": 1061438780, "up_area_km2": 156563.2},
}

CHIRPS_START = "1981-01-01"
REVISION_WINDOW_DAYS = 60   # re-fetch this much history to pick up prelim->final
CHUNK_YEARS = 5


# ---------------------------------------------------------------- basins ----

def _build_basin_geojsons():
    """Download HydroBASINS, walk upstream from each outlet, cache GeoJSON."""
    import shapefile  # pyshp
    from shapely.geometry import shape
    from shapely.ops import unary_union
    from shapely.geometry import Polygon, mapping

    BASINS_DIR.mkdir(parents=True, exist_ok=True)
    cache = DATA / "cache" / "hybas_af_lev06_v1c.zip"
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        resp = requests.get(HYBAS_URL, headers={"User-Agent": USER_AGENT}, timeout=600)
        resp.raise_for_status()
        cache.write_bytes(resp.content)

    with zipfile.ZipFile(cache) as zf:
        shp = BytesIO(zf.read("hybas_af_lev06_v1c.shp"))
        dbf = BytesIO(zf.read("hybas_af_lev06_v1c.dbf"))
        shx = BytesIO(zf.read("hybas_af_lev06_v1c.shx"))
        sf = shapefile.Reader(shp=shp, dbf=dbf, shx=shx)
        recs = sf.records()
        shapes = sf.shapes()

    children = {}  # NEXT_DOWN id -> [row indices]
    by_id = {}
    for i, r in enumerate(recs):
        by_id[r["HYBAS_ID"]] = i
        children.setdefault(r["NEXT_DOWN"], []).append(i)

    for name, meta in OUTLETS.items():
        # BFS upstream from the outlet sub-basin
        todo = [by_id[meta["hybas_id"]]]
        members = []
        while todo:
            i = todo.pop()
            members.append(i)
            todo.extend(children.get(recs[i]["HYBAS_ID"], []))
        area = sum(recs[i]["SUB_AREA"] for i in members)
        if abs(area - meta["up_area_km2"]) / meta["up_area_km2"] > 0.02:
            raise ValueError(
                f"{name}: assembled area {area:,.0f} km2 does not match "
                f"UP_AREA {meta['up_area_km2']:,.0f} km2 — topology walk wrong?"
            )
        union = unary_union([shape(shapes[i].__geo_interface__) for i in members])
        if union.geom_type == "MultiPolygon":
            union = max(union.geoms, key=lambda g: g.area)
        poly = Polygon(union.exterior)  # fill interior slivers
        # ClimateSERV takes the geometry in a URL: simplify until compact
        tol = 0.05
        simple = poly.simplify(tol, preserve_topology=True)
        while len(simple.exterior.coords) > 120:
            tol *= 2
            simple = poly.simplify(tol, preserve_topology=True)
        # Round coordinates (~110m at 3dp): full-precision floats push the
        # ClimateSERV request URL past its ~4k limit -> 400 Bad Request.
        from shapely.ops import transform
        simple = transform(lambda x, y: (round(x, 3), round(y, 3)), simple)
        gj = {
            "type": "Feature",
            "properties": {
                "name": name,
                "outlet_hybas_id": meta["hybas_id"],
                "area_km2": round(area),
                "n_subbasins": len(members),
                "simplify_tol_deg": tol,
            },
            "geometry": mapping(simple),
        }
        path = BASINS_DIR / f"{name}.geojson"
        path.write_text(json.dumps(gj))
        print(f"  built {path.name}: {len(members)} sub-basins, "
              f"{area:,.0f} km2, {len(simple.exterior.coords)} vertices")


def basin_geometry(name: str) -> dict:
    path = BASINS_DIR / f"{name}.geojson"
    if not path.exists():
        _build_basin_geojsons()
    return json.loads(path.read_text())["geometry"]


# ------------------------------------------------------------ climateserv ----

def _cserv_window(geometry: dict, start: datetime, end: datetime) -> pd.DataFrame:
    """One ClimateSERV request: daily CHIRPS basin average for [start, end]."""
    resp = requests.get(
        f"{CSERV}/submitDataRequest/",
        params={
            "datatype": 0,          # CHIRPS daily precipitation
            "begintime": start.strftime("%m/%d/%Y"),
            "endtime": end.strftime("%m/%d/%Y"),
            "intervaltype": 0,      # daily
            "operationtype": 5,     # spatial average
            "geometry": json.dumps(geometry),
        },
        headers={"User-Agent": USER_AGENT},
        timeout=120,
    )
    resp.raise_for_status()
    rid = resp.json()[0]
    deadline = time.time() + 600
    while True:
        prog = requests.get(
            f"{CSERV}/getDataRequestProgress/", params={"id": rid}, timeout=60
        ).json()[0]
        if prog == 100.0:
            break
        if prog == -1:
            raise RuntimeError(f"ClimateSERV request {rid} failed")
        if time.time() > deadline:
            raise TimeoutError(f"ClimateSERV request {rid} timed out at {prog}%")
        time.sleep(4)
    data = requests.get(
        f"{CSERV}/getDataFromRequest/", params={"id": rid}, timeout=120
    ).json()["data"]
    rows = [
        {"date": datetime(d["year"], d["month"], d["day"]),
         "precip_mm": d["value"]["avg"]}
        for d in data
        if "avg" in d.get("value", {})
    ]
    return pd.DataFrame(rows)


def fetch_basin(name: str, start: datetime, end: datetime) -> pd.DataFrame:
    geom = basin_geometry(name)
    frames = []
    cursor = start
    while cursor <= end:
        try:
            chunk_stop = cursor.replace(year=cursor.year + CHUNK_YEARS)
        except ValueError:  # Feb 29 start
            chunk_stop = cursor.replace(month=2, day=28, year=cursor.year + CHUNK_YEARS)
        chunk_end = min(chunk_stop, end)
        df = _cserv_window(geom, cursor, chunk_end)
        frames.append(df)
        print(f"  {name}: {cursor.date()} -> {chunk_end.date()}: {len(df)} days")
        cursor = chunk_end + timedelta(days=1)
    return pd.concat(frames, ignore_index=True)


def run():
    out = {}
    end = datetime.now() - timedelta(days=1)
    for name in OUTLETS:
        series = f"rain_{name}_daily"
        existing = load_series(series)
        if existing.empty:
            start = datetime.strptime(CHIRPS_START, "%Y-%m-%d")
        else:
            start = existing["date"].max() - timedelta(days=REVISION_WINDOW_DAYS)
        df = fetch_basin(name, start.to_pydatetime() if hasattr(start, "to_pydatetime") else start, end)
        if df.empty:
            out[name] = "no new data"
            continue
        saved = save_series(df, series)
        last = saved.iloc[-1]
        out[name] = f"{len(saved)} days, last {last['date'].date()}"
    return out


if __name__ == "__main__":
    print(run())

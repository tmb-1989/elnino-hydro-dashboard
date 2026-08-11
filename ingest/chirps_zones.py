"""CHIRPS daily rainfall for the crop zones (East and southern Africa).

Same ClimateSERV path as ingest/chirps.py, different polygons. The southern
Africa series use HydroBASINS catchments, because there the question is how
much water reaches a dam. Here the question is how much rain falls on a crop
belt, so the polygons are crop-zone boxes instead.

WHY BOXES AND NOT CROPLAND MASKS: ClimateSERV takes the polygon inside the
request URL. The URL limit is about 4k, so ingest/chirps.py simplifies to at
most 120 vertices at 3 decimal places and keeps a single exterior ring. A
cropland-masked admin union is multipart and full of holes, so it cannot pass
through this interface at all. A rectangle over a contiguous belt is the
honest approximation, and for a zonal rainfall mean it is adequate.

The eth_kiremt box was validated before this module was written. Over 45
years its Jun-Sep total correlates -0.64 with the JJA ONI, 2015 is the driest
year of 45 and 1987 the second. A bimodal-Rift control box scored -0.29 on
the same test, so the signal belongs to the kiremt belt and is not an
artefact of the method. See ZONES_EAST_AFRICA.md.

LATENCY: this is final CHIRPS, about 5 to 6 weeks behind. In August that
reaches only the end of June, which misses most of the kiremt season. Use
ingest/chirps_zones_prelim.py for the in-season tail.
"""
import json
from datetime import datetime, timedelta

import pandas as pd

from config import DATA
from ingest.chirps import CHIRPS_START, CHUNK_YEARS, _cserv_window
from storage import load_series, save_series

BASINS_DIR = DATA / "basins"

# (lon_min, lat_min, lon_max, lat_max). Rationale for each box, the crop
# calendar, and the credit channel are in ZONES_EAST_AFRICA.md.
ZONES = {
    # Amhara, west and central Oromia, all Tigray, east Benishangul.
    # 15.0N rather than 14.0N: keeps Tigray whole, by explicit decision.
    # Tigray also needs a conflict control before this feeds a score —
    # the 2020-2022 output collapse was inaccessibility, not rainfall.
    "eth_kiremt": (36.0, 8.0, 40.0, 15.0),
    # Trans Nzoia, Uasin Gishu, Bungoma, Kakamega, Nandi, Nakuru.
    # Kericho tea sits inside this box, so it is not a pure maize signal.
    "ken_rift_maize": (34.2, -0.5, 36.2, 1.6),
    # Kitui, Machakos, Makueni, Tharaka, Isiolo, Garissa, Marsabit.
    "ken_asal": (37.0, -3.0, 41.0, 2.0),
    # Mbeya, Iringa, Njombe, Rukwa, Ruvuma, Songwe.
    "tza_south_highlands": (31.4, -11.0, 36.5, -6.5),
    # Nyeri, Murang'a, Kirinyaga, Embu, Meru, Kiambu.
    "ken_central_tea": (36.6, -1.2, 37.8, 0.5),

    # --- Southern Africa maize belts (added 2026-08-11) ---
    # These sit deliberately OUTSIDE the Zambezi headwaters. The Kariba
    # catchment is ENSO-insensitive in the record (three strongest El Ninos
    # delivered 87/97/98% of median) because it lies northwest, in Angola and
    # NW Zambia. The maize belts lie south and east, where the teleconnection
    # is expected to be stronger. 2015/16 is the case in point: Kariba
    # catchment took 98% of normal while the South African crop failed.
    # UNVALIDATED until the ONI test below is run — see ZONES_SOUTHERN_AFRICA.md.

    # Free State, North West, Mpumalanga highveld, Gauteng. Bothaville,
    # Lichtenburg, Delareyville, Kroonstad, Klerksdorp, Bethal, Standerton.
    # Contaminants: Gauteng urban sprawl, and the southern edge clips drier
    # sheep country around Bloemfontein.
    "zaf_maize_triangle": (25.0, -29.0, 30.0, -25.5),
    # Southern, Lusaka and Central provinces. Choma, Monze, Mazabuka, Kabwe,
    # Mumbwa. NOTE: overlaps the Kafue catchment by design — this is the
    # crop-relevant subset of it, so the two series are NOT independent.
    # Zambia's other big maize area, Eastern Province (Chipata, Katete), is a
    # separate belt and is not covered here.
    "zmb_south_maize": (25.5, -18.0, 30.0, -14.0),
    # Mashonaland West, Central and East plus Harare. Chinhoyi, Bindura,
    # Karoi, Banket, Marondera. Excludes Matabeleland, which is drier and
    # more livestock, and the Midlands.
    "zwe_mashonaland": (29.0, -18.5, 32.5, -16.0),
}

# Season definition per zone: (start_month, start_day, n_days). East African
# zones are bimodal or Jun-Sep; the southern belts are unimodal Nov-Apr with
# the yield-critical flowering window in Jan-Feb.
SOUTHERN_ZONES = ("zaf_maize_triangle", "zmb_south_maize", "zwe_mashonaland")

REVISION_WINDOW_DAYS = 60   # re-fetch this much so prelim values become final
MIN_PLAUSIBLE_MM = 0.0
MAX_PLAUSIBLE_MM = 500.0    # a daily zonal mean above this is not physical


def zone_geometry(name: str) -> dict:
    """Rectangle for `name`, cached as GeoJSON beside the basin polygons."""
    path = BASINS_DIR / f"{name}.geojson"
    if path.exists():
        return json.loads(path.read_text())["geometry"]
    if name not in ZONES:
        raise KeyError(f"unknown zone {name!r}; known: {sorted(ZONES)}")
    lon0, lat0, lon1, lat1 = ZONES[name]
    geometry = {
        "type": "Polygon",
        "coordinates": [[[lon0, lat0], [lon1, lat0], [lon1, lat1],
                         [lon0, lat1], [lon0, lat0]]],
    }
    BASINS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "type": "Feature",
        "properties": {"name": name, "kind": "crop_zone_box",
                       "bbox": [lon0, lat0, lon1, lat1]},
        "geometry": geometry,
    }))
    return geometry


def _check(df, name, start, end):
    """ClimateSERV returns an empty or short frame rather than an error."""
    if df.empty:
        raise ValueError(f"{name}: no rows for {start.date()} to {end.date()}")
    bad = df[(df["precip_mm"] < MIN_PLAUSIBLE_MM)
             | (df["precip_mm"] > MAX_PLAUSIBLE_MM)]
    if not bad.empty:
        raise ValueError(
            f"{name}: {len(bad)} values outside "
            f"{MIN_PLAUSIBLE_MM}-{MAX_PLAUSIBLE_MM}mm, first "
            f"{bad.iloc[0]['date'].date()} = {bad.iloc[0]['precip_mm']}")


def fetch_zone(name: str, start: datetime, end: datetime) -> pd.DataFrame:
    geom = zone_geometry(name)
    frames, cursor = [], start
    while cursor <= end:
        try:
            chunk_stop = cursor.replace(year=cursor.year + CHUNK_YEARS)
        except ValueError:                      # Feb 29 start
            chunk_stop = cursor.replace(month=2, day=28,
                                        year=cursor.year + CHUNK_YEARS)
        chunk_end = min(chunk_stop, end)
        df = _cserv_window(geom, cursor, chunk_end)
        _check(df, name, cursor, chunk_end)
        frames.append(df)
        print(f"  {name}: {cursor.date()} -> {chunk_end.date()}: "
              f"{len(df)} days", flush=True)
        cursor = chunk_end + timedelta(days=1)
    return pd.concat(frames, ignore_index=True)


def run():
    out = {}
    end = datetime.now() - timedelta(days=1)
    for name in ZONES:
        series = f"rain_{name}_daily"
        try:
            existing = load_series(series)
            if existing.empty:
                start = datetime.strptime(CHIRPS_START, "%Y-%m-%d")
            else:
                start = (existing["date"].max()
                         - timedelta(days=REVISION_WINDOW_DAYS)).to_pydatetime()
            df = fetch_zone(name, start, end)
            saved = save_series(df, series)
            last = saved.iloc[-1]
            out[name] = f"{len(saved)} days, last {last['date'].date()}"
        except Exception as exc:                # noqa: BLE001 - per-zone isolation
            out[name] = f"FAILED: {type(exc).__name__}: {exc}"
    return out


if __name__ == "__main__":
    print(run())

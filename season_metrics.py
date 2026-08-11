"""Onset and dry spell metrics for the East African crop zones.

WHY THESE METRICS AND NOT A SEASONAL TOTAL: a seasonal total is the wrong
damage function for a crop. Two seasons with the same total do different
things depending on when the rain fell. A late onset shortens the growing
period and pushes flowering into a drier part of the year. A 15 day dry
spell at flowering destroys yield in a season whose total looks normal. The
total is what the reservoir cares about; the distribution is what the crop
cares about.

WHY THIS IS A SEPARATE MODULE FROM model.py: model.py is specific to Kariba.
It merges reservoir level sources and derives implied generation from turbine
discharge. None of that applies here, and the two problems share no state.

DEFINITIONS, and they are judgment calls — the constants are visible and
hardcoded, matching the convention in risk.py.

  A dry day is a zone-mean daily rainfall below DRY_DAY_MM.
  The onset is the first day on or after the search start where the 3 day
  total reaches ONSET_MM, and no dry spell of FALSE_START_DAYS or more
  follows within FALSE_START_WINDOW days. The second condition rejects a
  false start, which is a burst of rain that tempts a farmer to plant and is
  then followed by a dry period that kills the seedlings.
  The critical window is CRITICAL_FROM to CRITICAL_TO days after the onset.
  For maize and sorghum that period covers flowering and early grain fill,
  which is when a dry spell does the most damage.

THE LIMIT OF A ZONE MEAN, AND IT IS DECISIVE: these metrics run on a box
average, not a point. Spatial averaging destroys the daily structure that
both metrics depend on. Over a large wet box it always rains somewhere, so
the mean never goes dry and a dry spell cannot be detected at all.

This was measured, not assumed, on 10 Aug 2026 over 45 years. See
APPLICABILITY below and the `measure_applicability` function that reproduces
it. Both metrics work in the semi-arid zones and fail in the wet zones:

  zone / season                  dry days   corr(onset, total)   verdict
  ken_asal / long_rains            64.6%          -0.743         works
  ken_asal / short_rains           65.0%          -0.596         works
  ken_rift_maize / long_rains      32.0%          -0.310         weak
  tza_south_highlands / msimu      21.3%          +0.186         fails
  eth_kiremt / kiremt               7.8%          +0.159         fails

  "dry days" is the share of season days with a zone-mean below DRY_DAY_MM,
  over the full season months. tza_south_highlands clears the dry-day test
  but fails on the onset correlation, so both conditions are required.

A negative correlation is the physical direction: a later onset gives a
shorter season and a lower total. In eth_kiremt the sign is positive and the
size is near zero, which means no information. Narrowed to the July and
August core of the kiremt, only 14 of 2,797 days in 45 years fall below
1 mm on that box mean.

THE CONSEQUENCE FOR THE ANCHOR ZONE: neither metric adds anything for
eth_kiremt, which is the zone that currently matters most. Nothing is lost
by that. The season-to-date total already correlates +0.880 with the season
total there, which is far stronger than either metric achieves anywhere.

A dry spell metric that works in the wet zones needs GRIDDED CHIRPS, not
zonal means: compute the spells per grid cell, then report the share of the
zone in a spell of N days or more. That is a different data path, roughly
2 GB per decade, and it is not built.

THE PRELIMINARY TAIL MUST BE DAILY. A pentad total cannot support any of
this: 20 mm in a pentad is either 4 mm on five days or 20 mm on one day and
four dry days, and those mean opposite things. `daily()` refuses to feed
pentad rows into the dry spell functions and says so.
"""
from datetime import datetime

import numpy as np
import pandas as pd

from ingest.chirps_zones import ZONES
from storage import load_series

DRY_DAY_MM = 1.0
ONSET_MM = 20.0
ONSET_ACCUM_DAYS = 3
FALSE_START_DAYS = 7
FALSE_START_WINDOW = 21
CRITICAL_FROM = 40
CRITICAL_TO = 70

# search_start / search_end bound the hunt for the onset. season_end closes
# the window used for the dry spell counts. Months and days, not dates.
SEASONS = {
    ("eth_kiremt", "kiremt"): {
        "search_start": (5, 1), "search_end": (8, 15), "season_end": (9, 30)},
    ("eth_kiremt", "belg"): {
        "search_start": (1, 15), "search_end": (4, 15), "season_end": (5, 31)},
    ("ken_rift_maize", "long_rains"): {
        "search_start": (2, 15), "search_end": (5, 15), "season_end": (9, 30)},
    ("ken_asal", "short_rains"): {
        "search_start": (9, 15), "search_end": (12, 15), "season_end": (12, 31)},
    ("ken_asal", "long_rains"): {
        "search_start": (2, 15), "search_end": (5, 15), "season_end": (6, 30)},
    ("tza_south_highlands", "msimu"): {
        "search_start": (10, 15), "search_end": (1, 31), "season_end": (4, 30)},
    # ken_central_tea is a perennial tree crop. An onset date has no meaning
    # for it, so it carries no entry here by design.

    # Southern Africa summer belts: unimodal, plant Oct-Dec, harvest Apr-Jul.
    # CRITICAL_FROM/TO (40-70 days after onset) lands on Jan-Feb flowering and
    # grain fill for a normal late-November planting — the window where a dry
    # spell destroys yield in a season whose total looks adequate. February
    # 2024 is the case study: totals were poor AND the spell hit at flowering.
    ("zaf_maize_triangle", "summer"): {
        "search_start": (10, 15), "search_end": (12, 31), "season_end": (4, 30)},
    ("zmb_south_maize", "summer"): {
        "search_start": (10, 15), "search_end": (12, 31), "season_end": (4, 30)},
    ("zwe_mashonaland", "summer"): {
        "search_start": (10, 15), "search_end": (12, 31), "season_end": (4, 30)},
}


# Measured over 1981-2025 on 10 Aug 2026 by measure_applicability(). A zone
# needs both a dry-day share above MIN_DRY_DAY_SHARE and an onset correlation
# of the right sign and useful size before these metrics mean anything.
MIN_DRY_DAY_SHARE = 0.15
MIN_ONSET_CORR = -0.25          # negative: a later onset, a lower total

APPLICABILITY = {
    ("ken_asal", "long_rains"): True,
    ("ken_asal", "short_rains"): True,
    ("ken_rift_maize", "long_rains"): True,      # weak, corr -0.310
    ("tza_south_highlands", "msimu"): False,     # 6.2% dry days, corr +0.186
    ("eth_kiremt", "kiremt"): False,             # 0.5% dry days, corr +0.159
    ("eth_kiremt", "belg"): False,               # same box, same problem
    # Southern belts, measured 11 Aug 2026. All three have ample dry days —
    # unlike the East African boxes, the dry-spell method is well suited here.
    # South Africa fails on the onset test only: its onset does not predict
    # its own season total, which is consistent with everything else about
    # that box (see ZONES_SOUTHERN_AFRICA.md).
    ("zmb_south_maize", "summer"): True,         # 30.7% dry days, corr -0.254
    ("zwe_mashonaland", "summer"): True,         # 41.3% dry days, corr -0.352
    ("zaf_maize_triangle", "summer"): False,     # 43.6% dry days, corr -0.184
}


class NeedsDailyData(RuntimeError):
    """The window reaches into a preliminary tail that is not daily."""


class NotApplicable(RuntimeError):
    """The zone mean cannot support this metric. See APPLICABILITY."""


# ----------------------------------------------------------------- data ----

def daily(zone: str, allow_pentad_tail: bool = False) -> pd.DataFrame:
    """Final CHIRPS with the preliminary tail appended. Final always wins.

    Raises NeedsDailyData when the preliminary series holds pentads and the
    caller needs true daily values. The pentad frames carry an `ndays`
    column; the daily frames do not.
    """
    if zone not in ZONES:
        raise KeyError(f"unknown zone {zone!r}")
    final = load_series(f"rain_{zone}_daily")
    if final.empty:
        raise RuntimeError(f"no final series for {zone}; run ingest.chirps_zones")
    frames = [final[["date", "precip_mm"]]]

    prelim = load_series(f"rain_{zone}_prelim")
    if not prelim.empty:
        if "ndays" in prelim.columns and not allow_pentad_tail:
            raise NeedsDailyData(
                f"rain_{zone}_prelim holds pentad rows. Rebuild it with "
                "ingest.chirps_zones_prelim (daily) before using the onset "
                "or dry spell metrics.")
        tail = prelim[prelim["date"] > final["date"].max()]
        if not tail.empty:
            frames.append(tail[["date", "precip_mm"]])

    out = (pd.concat(frames, ignore_index=True)
           .drop_duplicates(subset=["date"], keep="last")
           .sort_values("date")
           .reset_index(drop=True))
    return out


def _window(year, start_md, end_md):
    """(start, end) timestamps, handling a window that crosses new year."""
    start = pd.Timestamp(year, *start_md)
    end = pd.Timestamp(year, *end_md)
    if end < start:
        end = pd.Timestamp(year + 1, *end_md)
    return start, end


# -------------------------------------------------------------- metrics ----

def _runs_of_dry(is_dry: np.ndarray):
    """Lengths of every consecutive run of True in `is_dry`."""
    if is_dry.size == 0:
        return np.array([], dtype=int)
    padded = np.concatenate(([False], is_dry, [False]))
    edges = np.diff(padded.astype(np.int8))
    starts = np.flatnonzero(edges == 1)
    stops = np.flatnonzero(edges == -1)
    return stops - starts


def onset(zone: str, season: str, year: int, data: pd.DataFrame = None):
    """Onset date for `year`, or None if no qualifying start occurs."""
    key = (zone, season)
    if key not in SEASONS:
        raise KeyError(f"no season window for {key}")
    cfg = SEASONS[key]
    d = daily(zone) if data is None else data
    search_start, search_end = _window(year, cfg["search_start"], cfg["search_end"])
    horizon = search_end + pd.Timedelta(days=FALSE_START_WINDOW)
    w = d[(d["date"] >= search_start) & (d["date"] <= horizon)]
    if w.empty:
        return None

    dates = w["date"].to_numpy()
    rain = w["precip_mm"].to_numpy()
    accum = pd.Series(rain).rolling(ONSET_ACCUM_DAYS).sum().to_numpy()

    for i in range(ONSET_ACCUM_DAYS - 1, len(rain)):
        if dates[i] > search_end.to_datetime64():
            break
        if not accum[i] >= ONSET_MM:
            continue
        follow = rain[i + 1: i + 1 + FALSE_START_WINDOW]
        if follow.size < FALSE_START_WINDOW:
            return None                      # not enough data to clear it yet
        runs = _runs_of_dry(follow < DRY_DAY_MM)
        if runs.size and runs.max() >= FALSE_START_DAYS:
            continue                         # false start, keep looking
        return pd.Timestamp(dates[i])
    return None


def dry_spells(zone: str, season: str, year: int, data: pd.DataFrame = None,
               force: bool = False):
    """Dry spell counts for the season, and for the critical window.

    Refuses on a zone where the box mean cannot show a dry spell, rather than
    returning zeros that read as "no dry spells occurred". Pass force=True to
    compute anyway, for example inside measure_applicability.
    """
    if not force and APPLICABILITY.get((zone, season)) is False:
        raise NotApplicable(
            f"{zone}/{season}: the box mean almost never falls below "
            f"{DRY_DAY_MM}mm, so a dry spell cannot be detected. Use the "
            "season-to-date total for this zone. See the module docstring.")
    cfg = SEASONS[(zone, season)]
    d = daily(zone) if data is None else data
    start = onset(zone, season, year, data=d)
    _, season_end = _window(year, cfg["search_start"], cfg["season_end"])
    if start is None:
        return {"onset": None, "longest_dry_spell": None,
                "spells_ge_10d": None, "critical_longest": None,
                "note": "no qualifying onset"}

    season = d[(d["date"] >= start) & (d["date"] <= season_end)]
    runs = _runs_of_dry((season["precip_mm"] < DRY_DAY_MM).to_numpy())

    crit_from = start + pd.Timedelta(days=CRITICAL_FROM)
    crit_to = start + pd.Timedelta(days=CRITICAL_TO)
    crit = d[(d["date"] >= crit_from) & (d["date"] <= crit_to)]
    crit_runs = _runs_of_dry((crit["precip_mm"] < DRY_DAY_MM).to_numpy())
    complete = not crit.empty and crit["date"].max() >= crit_to

    return {
        "onset": start,
        "days_observed": len(season),
        "longest_dry_spell": int(runs.max()) if runs.size else 0,
        "spells_ge_7d": int((runs >= 7).sum()),
        "spells_ge_10d": int((runs >= 10).sum()),
        "critical_from": crit_from,
        "critical_to": crit_to,
        "critical_longest": int(crit_runs.max()) if crit_runs.size else 0,
        "critical_complete": complete,
    }


def history(zone: str, season: str, years=range(1981, 2026), force=True):
    """The metric table across `years`, for the z-scores and the percentiles."""
    d = daily(zone, allow_pentad_tail=True)
    rows = {}
    for y in years:
        m = dry_spells(zone, season, y, data=d, force=force)
        if m.get("onset") is None:
            continue
        rows[y] = {
            "onset_doy": int(m["onset"].dayofyear),
            "longest_dry_spell": m["longest_dry_spell"],
            "spells_ge_10d": m["spells_ge_10d"],
            "critical_longest": m["critical_longest"],
        }
    return pd.DataFrame(rows).T


def summary(zone: str, season: str, year: int):
    """Current-season metrics with each one ranked against its own history."""
    cur = dry_spells(zone, season, year)
    if cur.get("onset") is None:
        return {"zone": zone, "season": season, "year": year, **cur}
    h = history(zone, season, years=range(1981, year))
    out = {"zone": zone, "season": season, "year": year,
           "onset": cur["onset"].date().isoformat(),
           "critical_complete": cur["critical_complete"]}
    pairs = [("onset_doy", int(cur["onset"].dayofyear)),
             ("longest_dry_spell", cur["longest_dry_spell"]),
             ("critical_longest", cur["critical_longest"])]
    for name, value in pairs:
        col = h[name].dropna()
        out[name] = value
        if len(col) >= 20 and col.std() > 0:
            out[f"{name}_z"] = round(float((value - col.mean()) / col.std()), 2)
            out[f"{name}_pct"] = int((col < value).mean() * 100)
    return out


def measure_applicability(zone: str, season: str, season_months):
    """Reproduce the APPLICABILITY table from the data.

    `season_months` is (first, last) for the total that the onset should
    predict. Returns the dry-day share and the onset correlation.
    """
    d = daily(zone, allow_pentad_tail=True)
    m1, m2 = season_months
    months = ([m1, m2] if m2 >= m1
              else list(range(m1, 13)) + list(range(1, m2 + 1)))
    season_days = d[d["date"].dt.month.isin(months)]["precip_mm"]
    share = float((season_days < DRY_DAY_MM).mean())

    h = history(zone, season, force=True)
    totals = {}
    for y in h.index:
        start = pd.Timestamp(y, m1, 1)
        end = pd.Timestamp(y if m2 >= m1 else y + 1, m2, 28)
        totals[y] = d[(d["date"] >= start) & (d["date"] <= end)]["precip_mm"].sum()
    corr = float(h["onset_doy"].corr(pd.Series(totals)))
    return {
        "zone": zone, "season": season,
        "dry_day_share": round(share, 3),
        "onset_corr": round(corr, 3),
        "n_years": len(h),
        "applicable": share >= MIN_DRY_DAY_SHARE and corr <= MIN_ONSET_CORR,
    }


if __name__ == "__main__":
    year = datetime.now().year
    for (zone, season) in SEASONS:
        try:
            print(summary(zone, season, year))
        except NeedsDailyData as exc:
            print(f"{zone}/{season}: {exc}")
        except Exception as exc:              # noqa: BLE001
            print(f"{zone}/{season}: {type(exc).__name__}: {exc}")

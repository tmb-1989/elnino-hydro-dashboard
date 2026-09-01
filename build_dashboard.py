"""Render output/dashboard.html from the stored series.

Self-contained page (Chart.js from CDN); open directly in a browser.
"""
import json
from datetime import datetime

import pandas as pd

import model
import risk
from config import DATA, KARIBA_MAX_OPERATING_M, KARIBA_MIN_OPERATING_M, OUTPUT
from storage import load_series, status

# El Nino analogue onset years to track 2026 against (weekly data era)
ANALOGUE_YEARS = [1982, 1997, 2015, 2023]
CURRENT_ONSET = 2026

# Regional small-multiples: (series, label, note)
REGIONAL_PANELS = [
    ("altimetry_dahiti_barotse_floodplain_3241", "Barotse floodplain",
     "upper Zambezi — leads Kariba inflows"),
    ("altimetry_dahiti_itezhi_tezhi_tailwater_38838", "Itezhi-Tezhi tailwater",
     "releases into Kafue cascade (1,740MW)"),
    ("altimetry_gwm_cahora_bassa", "Cahora Bassa",
     "Mozambique — HCB 2,075MW, exports to Eskom"),
    ("altimetry_gwm_malawi", "Lake Malawi",
     "Shire cascade ≈ all of Malawi's hydro"),
    ("altimetry_gwm_mweru", "Lake Mweru",
     "Luapula basin — northern Zambia/Katanga rainfall"),
    ("altimetry_gwm_tanganyika", "Lake Tanganyika",
     "regional rainfall integrator"),
]

MONTHS_SHOWN = 36


def _enso_tracker():
    """Weekly Nino 3.4 anomaly, Jan of onset year through Jun of year+1."""
    df = load_series("enso_nino_weekly")
    if df.empty:
        return None
    out = {}
    for onset in ANALOGUE_YEARS + [CURRENT_ONSET]:
        window = df[
            (df["date"] >= f"{onset}-01-01") & (df["date"] < f"{onset + 1}-07-01")
        ].copy()
        if window.empty:
            continue
        window["frac"] = (
            window["date"] - pd.Timestamp(f"{onset}-01-01")
        ).dt.days / 7.0
        out[str(onset)] = [
            {"x": round(r.frac, 1), "y": r.nino34_anom} for r in window.itertuples()
        ]
    return out


def _iod_tracker():
    """Monthly Dipole Mode Index, last MONTHS_SHOWN months, both estimates.

    Display only — nothing here feeds risk.py. The OISST series is the live
    one (~40-55d lag); the PSL/HadISST series runs ~115d late and is kept
    alongside purely as a cross-check on the OISST computation, which is why
    its line is thin. The season that matters for East Africa is the OND
    short rains, when a positive DMI is wet; the Zambezi link is indirect
    and runs mostly through south-west Indian Ocean SST, so this panel is
    context for the ENSO tracker above, not a Kariba predictor.
    """
    cutoff = pd.Timestamp.today().normalize() - pd.DateOffset(months=MONTHS_SHOWN)
    out = {}
    for name, label in (("iod_dmi_oisst", "DMI (OISST, live)"),
                        ("iod_dmi", "DMI (HadISST, lagged)")):
        df = load_series(name)
        if df.empty:
            continue
        sub = df[df["date"] >= cutoff]
        if sub.empty:
            continue
        out[label] = [
            {"x": r.date.strftime("%Y-%m-%d"), "y": round(float(r.dmi), 3)}
            for r in sub.itertuples()
        ]
    if not out:
        return None
    poles = load_series("iod_dmi_oisst")
    if not poles.empty:
        last = poles.iloc[-1]
        out["_poles"] = {
            "date": last["date"].strftime("%b %Y"),
            "west": round(float(last["anom_west"]), 2),
            "east": round(float(last["anom_east"]), 2),
            "dmi": round(float(last["dmi"]), 2),
        }
    return out


def _kariba_series():
    """Merge altimetry history with ZRA ground truth for the level chart."""
    series = {}
    gwm = load_series("altimetry_gwm_kariba")
    if not gwm.empty:
        gwm = gwm[gwm["date"] >= "2012-01-01"]
        series["NASA GWM altimetry (10-day)"] = [
            {"x": str(r.date.date()), "y": round(r.level_m, 2)}
            for r in gwm.itertuples()
            if pd.notna(r.level_m)
        ]
    pts = {}
    for name in ["kariba_reservoir_zra", "kariba_level_zra"]:
        df = load_series(name)
        if df.empty or "level_m" not in df.columns:
            continue
        pts.update(
            {
                str(r.date.date()): round(r.level_m, 2)
                for r in df.itertuples()
                if pd.notna(r.level_m)
            }
        )
    if pts:
        series["ZRA daily (gauge)"] = [
            {"x": k, "y": v} for k, v in sorted(pts.items())
        ]
    return series


def _kariba_seasonal():
    """Hydrological-year slice chart: level vs day-of-season (Oct-Sep).

    One combined daily series — ZRA gauge from 2017, altimetry (GWM+DAHITI
    averaged per date) before that, interpolated across satellite-pass gaps
    (limit 45d). Band = 20th-80th percentile and mean across all complete
    seasons since 1992/93; lines = selected drought/El Nino seasons plus the
    season in progress.
    """
    alt = pd.concat([
        load_series("altimetry_gwm_kariba")[["date", "level_m"]],
        load_series("altimetry_dahiti_kariba_31")[["date", "level_m"]],
    ]).dropna().groupby("date", as_index=False)["level_m"].mean()
    zra = pd.concat([
        load_series("kariba_reservoir_zra")[["date", "level_m"]],
        load_series("kariba_level_zra")[["date", "level_m"]],
    ]).dropna().groupby("date", as_index=False)["level_m"].mean()
    if zra.empty and alt.empty:
        return None
    combined = pd.concat(
        [alt[alt["date"] < zra["date"].min()], zra] if not zra.empty else [alt]
    ).sort_values("date")
    daily = (combined.set_index("date")["level_m"]
             .resample("D").mean().interpolate(limit=45))

    today = pd.Timestamp.today().normalize()
    current_onset = today.year if today.month >= 10 else today.year - 1
    slices = {}
    for onset in range(1992, current_onset + 1):
        win = daily[f"{onset}-10-01":f"{onset + 1}-09-30"]
        if win.notna().sum() < 200:
            continue
        doy = (win.index - pd.Timestamp(f"{onset}-10-01")).days
        slices[onset] = pd.Series(win.values, index=doy).reindex(range(365))

    complete = [y for y in slices if y < current_onset]
    if not complete:
        return None
    hist = pd.DataFrame({y: slices[y] for y in complete})
    step = 3
    days = list(range(0, 365, step))
    band = {
        "lo": [round(v, 2) for v in hist.quantile(0.2, axis=1).reindex(days)],
        "hi": [round(v, 2) for v in hist.quantile(0.8, axis=1).reindex(days)],
        "mean": [round(v, 2) for v in hist.mean(axis=1).reindex(days)],
    }

    line_years = [y for y in (2015, 2019, 2023, 2024, current_onset)
                  if y in slices]
    lines = {}
    for y in line_years:
        pts = slices[y].reindex(days).dropna()
        lines[f"{y}/{str(y + 1)[2:]}"] = [
            {"x": int(d), "y": round(v, 2)} for d, v in pts.items()
        ]
    return {
        "band": band, "days": days, "lines": lines,
        "n_years": len(complete),
        "span": f"{min(complete)}/{str(min(complete) + 1)[2:]}"
                f"\u2013{max(complete)}/{str(max(complete) + 1)[2:]}",
        "current": f"{current_onset}/{str(current_onset + 1)[2:]}",
    }


def _drawdown_monitor(window_days=120):
    """Recent-window drawdown monitor: discharge vs level-fall rate.

    Restricted to the live-scraper era (near-complete daily coverage) so no
    archive gaps show. Panel data: daily turbine discharge + 30-day mean,
    and the rolling 4-week drawdown rate in m/week (positive = falling),
    which is the red-flag variable: sustained >0.15 m/wk puts the 478 m
    severe-rationing boundary in play before a mid-Feb refill; >0.20 m/wk
    reaches it by mid-January regardless of the rains.
    """
    df = load_series("kariba_reservoir_zra")
    if df.empty:
        return None
    idx = df.set_index("date").sort_index()
    # trailing gap-free run only (gap = >7 missing days), capped at window_days
    # — the archive era before the live scraper is sparse and would reintroduce
    # the holes this panel exists to avoid
    dates = idx.index.to_series()
    gaps = dates.diff() > pd.Timedelta(days=7)
    run_start = dates[gaps].iloc[-1] if gaps.any() else dates.iloc[0]
    cutoff = max(run_start, idx.index.max() - pd.Timedelta(days=window_days))

    out = {"asof": str(idx.index.max().date())}
    td = idx["turbine_discharge_m3s"]
    roll = td.dropna().rolling("30D").mean()
    out["discharge"] = [
        {"x": str(d.date()), "y": round(v, 0)}
        for d, v in td[td.index >= cutoff].dropna().items()
    ]
    out["discharge_30d"] = [
        {"x": str(d.date()), "y": round(v, 0)}
        for d, v in roll[roll.index >= cutoff].items()
    ]

    zpc = load_series("zpc_generation_zw")
    if not zpc.empty and "kariba_south_implied_m3s" in zpc.columns:
        z = zpc.dropna(subset=["kariba_south_implied_m3s"]).iloc[-1]
        out["zpc"] = {
            "date": str(z["date"].date()),
            "mw": round(float(z["kariba_south_mw"])),
            "m3s": round(float(z["kariba_south_implied_m3s"])),
            # read the stored value, not a recompute — the ingestor stamps
            # it against the combined 30d mean as of scrape time
            "zesco_m3s": (round(float(z["zesco_implied_m3s"]))
                          if "zesco_implied_m3s" in z.index
                          and pd.notna(z["zesco_implied_m3s"]) else None),
        }

    lvl = idx["level_m"].resample("D").mean().interpolate(limit=10)
    rate = (lvl.shift(28) - lvl) / 4.0
    rate = rate[rate.index >= cutoff].dropna()
    out["rate"] = [
        {"x": str(d.date()), "y": round(v, 3)} for d, v in rate.items()
    ]
    if not rate.empty:
        out["rate_latest"] = round(float(rate.iloc[-1]), 3)
    return out


def _regional_panels():
    """Monthly level vs full-history monthly climatology (mean ± 1σ)."""
    panels = []
    for name, label, note in REGIONAL_PANELS:
        df = load_series(name)
        if df.empty or "level_m" not in df.columns:
            continue
        monthly = (
            df.dropna(subset=["level_m"])
            .set_index("date")["level_m"]
            .resample("MS")
            .mean()
        )
        if len(monthly) < 24:
            continue
        clim = monthly.groupby(monthly.index.month).agg(["mean", "std"])
        window = monthly.iloc[-MONTHS_SHOWN:]
        rows = []
        for ts, obs in window.items():
            c = clim.loc[ts.month]
            rows.append(
                {
                    "m": ts.strftime("%Y-%m"),
                    "obs": None if pd.isna(obs) else round(obs, 2),
                    "mean": round(c["mean"], 2),
                    "lo": round(c["mean"] - c["std"], 2),
                    "hi": round(c["mean"] + c["std"], 2),
                }
            )
        latest = window.dropna()
        z = None
        if len(latest):
            ts, obs = latest.index[-1], latest.iloc[-1]
            c = clim.loc[ts.month]
            if c["std"] > 0:
                z = round((obs - c["mean"]) / c["std"], 1)
        panels.append({"label": label, "note": note, "z": z, "rows": rows})
    return panels


ANALOGUE_SEASONS = [1982, 1997, 2015, 2023]  # El Nino onset year = season start
SEASON_DAYS = 150  # Nov 1 .. Mar 31


def _season_cum(daily: pd.DataFrame, start_year: int):
    """Cumulative season rainfall by day-of-season (Nov 1 = day 0)."""
    start = pd.Timestamp(start_year, 11, 1)
    end = pd.Timestamp(start_year + 1, 3, 31)
    sel = daily[(daily["date"] >= start) & (daily["date"] <= end)].sort_values("date")
    if sel.empty:
        return None
    days = (sel["date"] - start).dt.days.to_numpy()
    cum = sel["precip_mm"].cumsum().round(1).to_numpy()
    return days, cum


def _rain_tracker():
    """Season-cumulative rainfall: current + analogues vs climatology band."""
    import numpy as np

    basins = {}
    for basin, label in [("kariba", "Kariba catchment (upper/middle Zambezi)"),
                         ("kafue", "Kafue catchment (feeds ITT + Kafue Gorge)")]:
        daily = load_series(f"rain_{basin}_daily")
        if daily.empty:
            continue
        first_season = daily["date"].min().year + 1  # need full Nov-Mar
        # last season with a complete Nov-Mar record
        mx = daily["date"].max()
        last_season = mx.year - 1 if mx.month >= 4 else mx.year - 2
        # climatology matrix: rows = seasons, cols = day-of-season
        mat = []
        for y in range(first_season, 2021):
            r = _season_cum(daily, y)
            if r is None:
                continue
            days, cum = r
            row = np.full(SEASON_DAYS + 1, np.nan)
            row[days[days <= SEASON_DAYS]] = cum[days <= SEASON_DAYS]
            mat.append(row)
        mat = np.array(mat)
        band = {
            "lo": np.nanpercentile(mat, 20, axis=0).round(0).tolist(),
            "med": np.nanpercentile(mat, 50, axis=0).round(0).tolist(),
            "hi": np.nanpercentile(mat, 80, axis=0).round(0).tolist(),
        }
        lines = {}
        current_start = datetime.now().year if datetime.now().month >= 11 \
            else datetime.now().year - 1
        for y in ANALOGUE_SEASONS + [current_start]:
            r = _season_cum(daily, y)
            if r is None:
                continue
            days, cum = r
            key = f"{y}/{str(y + 1)[2:]}"
            lines[key] = [
                {"x": int(d), "y": float(c)}
                for d, c in zip(days, cum) if d <= SEASON_DAYS
            ]
        # prelim tail: cumulative continuation of the current-season line
        # from CHIRPS preliminary pentads beyond the final-data cutoff
        prelim_pts = []
        prelim = load_series(f"rain_{basin}_prelim")
        if not prelim.empty:
            s_start = pd.Timestamp(current_start, 11, 1)
            s_end = pd.Timestamp(current_start + 1, 3, 31)
            cutoff = daily["date"].max()
            sel = prelim[
                (prelim["date"] > cutoff)
                & (prelim["date"] >= s_start)
                & (prelim["date"] <= s_end)
            ].sort_values("date")
            key = f"{current_start}/{str(current_start + 1)[2:]}"
            base_pts = lines.get(key) or []
            cum = base_pts[-1]["y"] if base_pts else 0.0
            base_day = base_pts[-1]["x"] if base_pts else None
            for r in sel.itertuples():
                d = min((r.date - s_start).days + int(r.ndays) - 1, SEASON_DAYS)
                cum += r.precip_mm
                prelim_pts.append({"x": int(d), "y": round(cum, 1)})
            if prelim_pts and base_day is not None:
                prelim_pts.insert(0, {"x": base_day, "y": base_pts[-1]["y"]})
        # last completed season total vs median, for the headline
        last_r = _season_cum(daily, last_season)
        total = pct = None
        if last_r is not None:
            total = float(last_r[1][-1])
            med = band["med"][SEASON_DAYS]
            pct = round(100 * total / med) if med else None
        basins[basin] = {
            "label": label, "band": band, "lines": lines,
            "prelim": prelim_pts,
            "last_season": f"{last_season}/{str(last_season + 1)[2:]}",
            "last_total_mm": total, "last_pct_normal": pct,
        }
    return basins


MONTH_ABBR = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
              "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _seas5_panels():
    """Per basin: ensemble ratio distribution per init month + tercile shares."""
    out = {}
    for basin, label in [("kariba", "Kariba catchment"), ("kafue", "Kafue catchment")]:
        df = load_series(f"seas5_{basin}")
        if df.empty:
            continue
        # observed 2023/24 outcome as a benchmark ratio vs CHIRPS median
        rain = load_series(f"rain_{basin}_daily")
        bench = None
        if not rain.empty:
            sel = rain[(rain["date"] >= "2023-11-01") & (rain["date"] <= "2024-03-31")]
            totals = []
            for y in range(1982, 2021):
                s = rain[(rain["date"] >= f"{y}-11-01") & (rain["date"] <= f"{y+1}-03-31")]
                if len(s) > 140:
                    totals.append(s["precip_mm"].sum())
            if totals and len(sel) > 140:
                bench = round(100 * sel["precip_mm"].sum() / pd.Series(totals).median(), 1)
        inits = []
        for init, grp in df.groupby("date"):
            r = grp["ratio"].to_numpy() * 100
            months = str(grp["months_covered"].iloc[0]).split(",")
            entry = {
                "label": f"{MONTH_ABBR[init.month]} {init.year}",
                "cover": f"{MONTH_ABBR[int(months[0])]}–{MONTH_ABBR[int(months[-1])]}",
                "p10": round(float(pd.Series(r).quantile(.10)), 1),
                "p25": round(float(pd.Series(r).quantile(.25)), 1),
                "p50": round(float(pd.Series(r).quantile(.50)), 1),
                "p75": round(float(pd.Series(r).quantile(.75)), 1),
                "p90": round(float(pd.Series(r).quantile(.90)), 1),
            }
            if "climo_p33_ratio" in grp.columns and pd.notna(grp["climo_p33_ratio"].iloc[0]):
                lo = grp["climo_p33_ratio"].iloc[0] * 100
                hi = grp["climo_p67_ratio"].iloc[0] * 100
                entry["dry_share"] = round(100 * float((r < lo).mean()))
                entry["wet_share"] = round(100 * float((r > hi).mean()))
            inits.append((init, entry))
        inits.sort(key=lambda t: t[0])
        latest_init, latest = inits[-1]
        members = (
            df[df["date"] == latest_init]["ratio"].to_numpy() * 100
        ).round(1).tolist()
        out[basin] = {
            "label": label,
            "bench_2324": bench,
            "inits": [e for _, e in inits],
            "latest_members": members,
        }
    return out


BAND_COLORS = {
    "very low": ("#dcebdd", "#2c6b33"), "low": ("#edf5ee", "#2c6b33"),
    "neutral": ("#f2f2f2", "#555"), "elevated": ("#fbeedc", "#854f0b"),
    "high": ("#fadddd", "#a32d2d"), "n/a": ("#fff", "#999"),
}


def _risk_history():
    frames = []
    bt_path = DATA / "backtest_risk.parquet"
    if bt_path.exists():
        frames.append(pd.read_parquet(bt_path))
    snaps = load_series("risk_scores")
    if not snaps.empty:
        frames.append(snaps[["date", "country", "composite"]])
    if not frames:
        return {}
    hist = (pd.concat(frames, ignore_index=True)
            .dropna(subset=["composite"])
            .sort_values("date")
            .drop_duplicates(subset=["date", "country"], keep="last"))
    return {
        country: [{"x": str(r.date.date()), "y": r.composite}
                  for r in grp.itertuples()]
        for country, grp in hist.groupby("country")
    }


FLOW_STATIONS = [
    ("river_flow_chavuma", "Chavuma", "upper Zambezi — leads Kariba inflows 2–3 months"),
    ("river_flow_ngonye", "Ngonye", "mid upper-Zambezi, below Barotse plains"),
    ("river_flow_victoria_falls", "Victoria Falls", "last gauge above Lake Kariba"),
]


def _flows_panels():
    """Per station: flow vs day of hydrological year (Oct 1 = day 0)."""
    panels = []
    for name, label, note in FLOW_STATIONS:
        df = load_series(name)
        if df.empty:
            continue
        df = df.copy()
        hy = df["date"].dt.year.where(df["date"].dt.month >= 10,
                                      df["date"].dt.year - 1)
        df["hy"] = hy
        df["doy"] = (df["date"] - pd.to_datetime(hy.astype(str) + "-10-01")).dt.days
        series = {}
        for y, grp in df.groupby("hy"):
            key = f"{y}/{str(y + 1)[2:]}"
            series[key] = [
                {"x": int(r.doy), "y": round(r.flow_m3s, 0)}
                for r in grp.sort_values("date").itertuples()
            ]
        latest = df.sort_values("date").iloc[-1]
        yoy = None
        prior = df[(df["doy"] == latest["doy"]) & (df["hy"] == latest["hy"] - 1)]
        if len(prior):
            yoy = round(100 * (latest["flow_m3s"] / prior.iloc[0]["flow_m3s"] - 1))
        panels.append({
            "label": label, "note": note, "series": series,
            "latest": f"{latest['flow_m3s']:.0f} m³/s",
            "yoy": yoy,
        })
    return panels


def _copper_series():
    out = {}
    drc = load_series("copper_drc_production")
    if not drc.empty:
        out["DRC copper production (BCC)"] = [
            {"x": str(r.date.date()), "y": round(r.copper_t / 1000, 1)}
            for r in drc.itertuples() if pd.notna(r.copper_t)
        ]
    zm = load_series("copper_zambia_exports")
    if not zm.empty:
        out["Zambia refined Cu exports (ZamStats)"] = [
            {"x": str(r.date.date()), "y": round(r.volume_kt, 1)}
            for r in zm.itertuples() if pd.notna(r.volume_kt)
        ]
    return out


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>El Niño → southern Africa hydro monitor</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<script src="https://cdn.jsdelivr.net/npm/chartjs-adapter-date-fns@3"></script>
<script src="https://cdn.jsdelivr.net/npm/chartjs-plugin-annotation@3"></script>
<style>
 body {{ font-family: -apple-system, Helvetica, sans-serif; margin: 2rem auto;
        max-width: 1100px; color: #1a1a1a; }}
 h1 {{ font-size: 1.5rem; }} h2 {{ font-size: 1.1rem; margin-top: 2.5rem; }}
 canvas.main {{ max-height: 380px; }}
 .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 1.5rem 2rem; }}
 .panel h3 {{ font-size: .95rem; margin: 0 0 .1rem; }}
 .panel .note {{ color: #666; font-size: .78rem; margin: 0 0 .4rem; }}
 .panel canvas {{ max-height: 190px; }}
 .grid > div > canvas {{ max-height: 300px; }}
 #rain .panel {{ margin-bottom: 1.8rem; }}
 #rain .panel canvas {{ max-height: 330px; }}
 .z {{ font-weight: 600; padding: .05rem .45rem; border-radius: 10px;
      font-size: .78rem; }}
 .zlow {{ background: #fde8e8; color: #a32d2d; }}
 .zhigh {{ background: #e4f2e6; color: #2c6b33; }}
 .zmid {{ background: #eee; color: #555; }}
 table {{ border-collapse: collapse; font-size: .85rem; }}
 td, th {{ border: 1px solid #ddd; padding: .35rem .7rem; text-align: left; }}
 .meta {{ color: #888; font-size: .75rem; margin-top: 3rem; }}
 ol.guide {{ font-size: .9rem; line-height: 1.55; padding-left: 1.3rem;
            max-width: 850px; }}
 ol.guide li {{ margin-bottom: .45rem; }}
 details.guidebox {{ margin-top: 1.6rem; }}
 details.guidebox summary {{ display: inline-block; cursor: pointer;
   border: 1px solid #bbb; border-radius: 8px; padding: .45rem 1rem;
   font-size: .9rem; font-weight: 600; color: #333; background: #fafafa;
   user-select: none; list-style: none; }}
 details.guidebox summary::-webkit-details-marker {{ display: none; }}
 details.guidebox summary::after {{ content: " ▸"; color: #888; }}
 details.guidebox[open] summary::after {{ content: " ▾"; }}
 details.guidebox summary:hover {{ border-color: #888; }}
 details.guidebox[open] {{ border: 1px solid #e5e5e5; border-radius: 10px;
   padding: .6rem 1rem; background: #fcfcfc; }}
 .hint {{ color: #777; font-size: .78rem; font-style: italic;
         margin: .5rem 0 0; }}
</style>
</head>
<body>
<h1>El Niño → southern Africa hydropower monitor</h1>
<p style="color:#888; font-size:.85rem; margin:-.4rem 0 0">Last updated
{stamp} (local) — rebuilt on each weekly data refresh; individual series
may lag by their own cadence (see data status).</p>

<h2>Country risk composite — history</h2>
<canvas id="riskhist" class="main"></canvas>
<p class="hint">Exposure-weighted mean of signed z-scores (positive =
credit-negative), each indicator vs its own history at the same point in the
seasonal cycle; weights renormalised when an indicator is out of season or
stale. Market prices deliberately excluded — the score is built to lead
them. Monthly backtest (2019–) through the same code path plus weekly live
snapshots. Validation: Zambia goes "high" from
Oct 2023, peaks Apr–May 2024 — after the failed rains were observable,
before the mid-2024 emergency fiscal measures.</p>

<details class="guidebox">
<summary>How to read this dashboard</summary>
<ol class="guide">
<li><b>Country risk composite</b> — the summary exhibit: one
exposure-weighted score per country from the indicators below, computed
monthly since 2019 — it flagged Zambia "high" six months before the 2024
crisis peaked.</li>
<li><b>Niño 3.4 weekly anomaly</b> — the leading signal: how strong this
year's El Niño is running versus previous incidences at the same point in
the year. &gt;2°C is considered a super El Niño. Events peak around December;
the signal leads southern African rainfall by 3–6 months.</li>
<li><b>SEAS5 seasonal forecast</b> — the forecast of the rains: what ECMWF's
dynamical model says about Nov–Mar rainfall, versus the statistical ONI
relationship. When these two disagree, watch whether successive monthly
initialisations converge.</li>
<li><b>Rainy-season rainfall tracker</b> — the rains as they arrive: from
November, the first hard evidence of whether the forecast deficit is
materialising, weeks ahead of any river or reservoir response.</li>
<li><b>Upper Zambezi river flows</b> — the rain-to-lake lag: Chavuma,
Ngonye and Victoria Falls gauges. Chavuma leads Kariba inflows by ~2–3
months, bridging the rainfall tracker and the lake response.</li>
<li><b>Kariba Dam water level</b> — the reservoir state: the stock of
usable water behind the region's biggest hydro plant, against the levels
where rationing historically began (amber) and where generation halts
(red). Three independent sources: ZRA gauge, NASA and DAHITI altimetry.</li>
<li><b>Kariba 2027 outlook</b> — the forward reservoir: where the next peak
(Apr–Sep 2027) lands under each El Niño strength and analogue-rainfall
scenario, with the probability it fails to clear the stress bands. The key
two-season risk: a weak 2027 peak means entering the 2027/28 drawdown with
no buffer.</li>
<li><b>Kariba drawdown monitor</b> — what the level
enables: recent daily discharge (ZRA's revealed allocation policy, with cuts
showing up weeks before load shedding is announced) and the 4-week drawdown
rate against its red-flag bands. (A head-adjusted implied-MW version of
the discharge series feeds the risk composite's power-margin input.)</li>
<li><b>Regional water bodies</b> — cross-basin context: Cahora Bassa
(Mozambique's exports), Lake Malawi (Shire cascade), Barotse floodplain
(Kariba inflow lead), Itezhi-Tezhi tailwater (Kafue cascade releases).
Z-scores flag departures from seasonal normal.</li>
<li><b>Copper output</b> — the real-economy and credit endpoint: Zambian
refined-copper exports react to smelter curtailment within weeks; DRC
production shows the structural trend (and depends partly on power imported
from Zambia).</li>
<li><b>Data status</b> — pipeline health: every series, its span, and
freshness.</li>
</ol>
</details>

<h2>Niño 3.4 weekly anomaly — 2026 vs El Niño analogue years</h2>
<canvas id="enso" class="main"></canvas>
<p class="hint">Weeks since 1 Jan of onset year. The southern Africa rainy
season at risk is Nov(onset)–Mar(onset+1), weeks ~44–65.</p>

<h2>Indian Ocean Dipole — monthly DMI</h2>
<canvas id="iod" class="main"></canvas>
<p class="hint" id="iodhint">Dipole Mode Index = western pole (50–70°E,
10°S–10°N) minus eastern pole (90–110°E, 10°S–equator) SST anomaly.
Shaded bands mark the conventional ±0.4°C event thresholds. <b>Display only —
this series does not feed the risk composite.</b> It is the dominant driver of
the East African OND short rains (positive = wet); its Zambezi influence is
indirect, running through south-west Indian Ocean SST rather than directly.
The HadISST line lags ~115 days and is shown only as a cross-check on the
live OISST computation.</p>

<h2>SEAS5 seasonal forecast — ensemble view</h2>
<div class="grid" id="seas5"></div>
<p class="hint">Each column: one forecast initialisation — box = 25th–75th
percentile of the 51-member ensemble's Nov–Mar rainfall (as % of the model's
own 1993–2016 climatology for the covered months), whiskers 10th–90th, dots =
individual members (latest init only). Solid grey line = normal (100%);
dashed red = the observed 2023/24 drought outcome vs CHIRPS climatology.
Early inits cover only part of the season; coverage extends monthly through
the October init.</p>

<h2>Rainy-season rainfall tracker — CHIRPS basin averages</h2>
<div id="rain"></div>
<p class="hint">Cumulative Nov–Mar rainfall over each catchment (ClimateSERV
zonal mean of CHIRPS daily; HydroBASINS-derived polygons). Band =
20th–80th percentile of 1981–2020 seasons, dashed = median. The 2026/27
line appears from November — this is the first hard verification of
whether the El Niño rainfall deficit is materialising.</p>

<h2>Upper Zambezi river flows — Kariba inflow leads</h2>
<div class="grid" id="flows"></div>
<p class="hint">Daily gauge flows from ZRA (scraped weekly; the page shows
two weeks plus a prior-year column, so history accrues from Jul 2026).
Aligned by hydrological year (Oct–Sep). Chavuma leads Kariba inflows by
~2–3 months: when the 2026/27 flood pulse arrives (normally from December),
its strength shows here first.</p>

<h2>Kariba Dam water level</h2>
<canvas id="kariba" class="main"></canvas>
<p class="hint">Operating band {kmin}–{kmax} m (usable storage 0–100%). Stress
bands are empirical, from the 2019–2024 record: 30-day mean turbine discharge
below 800 m³/s (heavy rationing, deep load shedding) occurred at levels
475.7–479.5m; deep cuts &lt;500 m³/s clustered at 476–477.4m. Amber = levels
where allocation cuts and load shedding historically began.</p>

<h2>Kariba seasonal slice — hydrological years compared</h2>
<canvas id="kariba_seasonal" class="main"></canvas>
<p class="hint" id="ksliceHint">Each line is one hydrological year (Oct–Sep),
so filling seasons overlay directly. Band = 20th–80th percentile, dashed =
mean, across all complete seasons (ZRA gauge from 2017/18, interpolated
GWM/DAHITI altimetry before). 2015/16 and 2023/24 are the strong-El Niño
analogue seasons; 2019/20 the last severe drawdown before them.</p>

<h2>Kariba 2027 outlook — conditional peak-level projection</h2>
<canvas id="outlook" class="main"></canvas>
<p class="hint">Monte Carlo through two fitted relationships:
{fit_rain}; {fit_storage}. Reduced form — embeds ZRA's average allocation
behaviour over 1992–2026, not reservoir physics. From current level
{cur_level}m, projected season-start (Nov 1) ≈ {l_nov}m. Bars =
10th–90th percentile of the Apr–Sep 2027 peak; dot = median.</p>
{outlook_table}

<h2>Kariba drawdown monitor — recent weeks</h2>
<div class="grid">
<div>
<canvas id="turbine"></canvas>
<p class="hint" id="qHint">Daily turbine discharge (ZRA, scraped weekly — near-complete
coverage in this window) and its 30-day mean. Dashed red line = 800 m³/s:
below that 30-day mean, 2019–2024 episodes all involved heavy rationing and
deep load shedding. Dashed amber line = the average discharge implied by
ZRA's 2026 water allocation (30 BCM, split 15/15 ZESCO/ZPC, set Oct 2025 on
a pre-El Niño normal-rainfall forecast) — a sustained 30-day mean above it
means the utilities are outrunning the allocation, as ZESCO did in 2025
(~4.7 BCM over, ~US$5m penalty). Both banks combined; ZRA publishes no
daily split.</p>
</div>
<div>
<canvas id="drawdown"></canvas>
<p class="hint" id="ddHint">Rolling 4-week drawdown rate (level fall,
m/week; positive = falling; negative = filling season). Bands from the
1992–2025 record: the 11-year mean pre-refill rate is 0.13 m/wk, which
troughs in the amber allocation-cuts band. Sustained &gt;0.15 m/wk puts the
478 m severe-rationing boundary in play before a mid-February refill;
&gt;0.20 m/wk reaches it by mid-January regardless of the rains. Read jointly
with the panel above: a rate spike at rising discharge is ZRA spending the
buffer; a rate spike at flat discharge means inflows are failing.</p>
</div>
</div>

<h2>Regional water bodies vs seasonal normal</h2>
<div class="grid" id="panels"></div>
<p class="hint">Monthly mean level (solid) against that calendar month's
full-history normal ±1σ (band). Chip = latest month's z-score.</p>

<h2>Copper output</h2>
<canvas id="copper" class="main"></canvas>
<p class="hint">DRC: monthly mine production from the BCC statistics
bulletin (Tableau I.2; ~4–6 month lag; monthly detail verified against
annual totals). Zambia: refined copper export volumes from ZamStats posts
and Monthly bulletins (~1–2 month lag) — the FX-receipts series, and the one
that reacts first to smelter curtailment. Watch Zambia exports against the
implied-generation series above during power stress.</p>

<h2>Data status</h2>
{status_table}
<p class="meta">Generated {stamp} · sources: NOAA CPC, Zambezi River Authority
(live + Internet Archive), NASA GSFC Global Water Monitor, DAHITI (DGFI-TUM)</p>
<script>
const ensoData = {enso_json};
const iodData = {iod_json};
const karibaData = {kariba_json};
const ksliceData = {kariba_seasonal_json};
const turbineData = {turbine_json};
const panels = {panels_json};
const palette = ['#999','#c58','#58a','#a85','#d33'];

if (ensoData) {{
  new Chart(document.getElementById('enso'), {{
    type: 'line',
    data: {{ datasets: Object.keys(ensoData).map((y, i) => ({{
      label: y, data: ensoData[y], parsing: false,
      borderColor: y === '2026' ? '#d33' : palette[i % 4],
      borderWidth: y === '2026' ? 3 : 1.2, pointRadius: 0, tension: .3
    }})) }},
    options: {{ scales: {{
      x: {{ type: 'linear', title: {{ display: true, text: 'weeks since 1 Jan of onset year' }}, max: 78 }},
      y: {{ title: {{ display: true, text: 'Niño 3.4 SST anomaly (°C)' }} }}
    }} }}
  }});
}}

if (iodData) {{
  const poles = iodData._poles;
  if (poles) {{
    document.getElementById('iodhint').insertAdjacentHTML('afterbegin',
      '<b>Latest (' + poles.date + '): DMI ' + (poles.dmi > 0 ? '+' : '') + poles.dmi +
      '\u00b0C</b> (west ' + (poles.west > 0 ? '+' : '') + poles.west +
      ', east ' + (poles.east > 0 ? '+' : '') + poles.east + '). ');
  }}
  new Chart(document.getElementById('iod'), {{
    type: 'line',
    data: {{ datasets: Object.keys(iodData).filter(k => k !== '_poles').map(k => ({{
      label: k, data: iodData[k],
      borderColor: k.includes('OISST') ? '#58a' : '#999',
      borderWidth: k.includes('OISST') ? 2.5 : 1.2, pointRadius: 0, tension: .2
    }})) }},
    options: {{
      scales: {{
        x: {{ type: 'time', ticks: {{ maxTicksLimit: 12 }} }},
        y: {{ title: {{ display: true, text: 'DMI (\u00b0C)' }},
             suggestedMin: -1.2, suggestedMax: 1.8 }}
      }},
      plugins: {{ annotation: {{ annotations: {{
        pos: {{ type: 'box', yMin: 0.4, yMax: 3, adjustScaleRange: false,
          backgroundColor: 'rgba(88,138,170,.10)', borderWidth: 0,
          label: {{ display: true, content: 'positive IOD (EA short rains wet)',
                   position: {{ x: 'start', y: 'end' }},
                   color: '#3d6b87', font: {{ size: 11 }} }} }},
        neg: {{ type: 'box', yMin: -3, yMax: -0.4, adjustScaleRange: false,
          backgroundColor: 'rgba(214,69,65,.10)', borderWidth: 0,
          label: {{ display: true, content: 'negative IOD (EA short rains dry)',
                   position: {{ x: 'start', y: 'start' }},
                   color: '#a32d2d', font: {{ size: 11 }} }} }},
        zero: {{ type: 'line', yMin: 0, yMax: 0,
          borderColor: '#bbb', borderWidth: 1 }}
      }} }} }}
    }}
  }});
}}

if (ksliceData) {{
  document.getElementById('ksliceHint').insertAdjacentHTML('afterbegin',
    '<b>Band: ' + ksliceData.n_years + ' seasons, ' + ksliceData.span +
    '.</b> ');
  const kdays = ksliceData.days;
  const kmarks = {{0:'Oct', 31:'Nov', 61:'Dec', 92:'Jan', 123:'Feb', 151:'Mar',
                 182:'Apr', 212:'May', 243:'Jun', 273:'Jul', 304:'Aug', 334:'Sep'}};
  const kslicePalette = ['#a85', '#999', '#c58', '#58a'];
  let ki = 0;
  const ksliceLines = Object.entries(ksliceData.lines).map(([label, pts]) => {{
    const current = label === ksliceData.current;
    return {{ label, data: pts, parsing: false,
      borderColor: current ? '#d33' : kslicePalette[ki++ % 4],
      borderWidth: current ? 3 : 1.4, pointRadius: 0, tension: .2 }};
  }});
  new Chart(document.getElementById('kariba_seasonal'), {{
    type: 'line',
    data: {{ datasets: [
      {{ label: '80th pct', data: kdays.map((d, i) => ({{x: d, y: ksliceData.band.hi[i]}})),
        parsing: false, borderWidth: 0, pointRadius: 0, fill: '+1',
        backgroundColor: 'rgba(120,150,190,.16)' }},
      {{ label: '20th pct', data: kdays.map((d, i) => ({{x: d, y: ksliceData.band.lo[i]}})),
        parsing: false, borderWidth: 0, pointRadius: 0 }},
      {{ label: 'mean', data: kdays.map((d, i) => ({{x: d, y: ksliceData.band.mean[i]}})),
        parsing: false, borderColor: '#aaa', borderDash: [4,3],
        borderWidth: 1.2, pointRadius: 0 }},
      ...ksliceLines
    ] }},
    options: {{
      plugins: {{
        legend: {{ labels: {{ filter: i =>
          !['80th pct','20th pct'].includes(i.text) }} }},
        tooltip: {{ callbacks: {{
          title: items => {{
            const d = new Date(2000, 9, 1);
            d.setDate(d.getDate() + Math.round(items[0].parsed.x));
            return d.toLocaleDateString('en-GB',
              {{ day: 'numeric', month: 'short' }});
          }},
          label: ctx => `${{ctx.dataset.label}}: ${{ctx.parsed.y}}m`
        }} }}
      }},
      scales: {{
        x: {{ type: 'linear', min: 0, max: 364,
          ticks: {{ stepSize: 1, autoSkip: false,
            callback: v => kmarks[v] }},
          grid: {{ drawOnChartArea: false }} }},
        y: {{ title: {{ display: true, text: 'level (m asl)' }},
             suggestedMin: 475, suggestedMax: 487,
             ticks: {{ stepSize: 2 }} }}
      }}
    }}
  }});
}}

const kSets = Object.entries(karibaData).map(([label, pts]) => ({{
  label, data: pts,
  borderColor: label.includes('ZRA') ? '#d33' : '#58a',
  borderWidth: label.includes('ZRA') ? 2.5 : 1.2, pointRadius: 0, tension: .1
}}));
if (kSets.length) {{
  new Chart(document.getElementById('kariba'), {{
    type: 'line', data: {{ datasets: kSets }},
    options: {{
      scales: {{
        x: {{ type: 'time', ticks: {{ maxTicksLimit: 12 }} }},
        y: {{ title: {{ display: true, text: 'level (m asl)' }},
             suggestedMin: 474, suggestedMax: 489.5 }}
      }},
      plugins: {{ annotation: {{ annotations: {{
        severe: {{ type: 'box', yMin: {kmin}, yMax: 478,
          backgroundColor: 'rgba(214,69,65,.10)', borderWidth: 0,
          label: {{ display: true, content: 'severe rationing zone (2019/22/24 troughs)',
                   position: {{ x: 'start', y: 'center' }},
                   color: '#a32d2d', font: {{ size: 11 }} }} }},
        amber: {{ type: 'box', yMin: 478, yMax: 481,
          backgroundColor: 'rgba(239,159,39,.10)', borderWidth: 0,
          label: {{ display: true, content: 'allocation cuts / load-shedding risk',
                   position: {{ x: 'start', y: 'center' }},
                   color: '#854f0b', font: {{ size: 11 }} }} }},
        minop: {{ type: 'line', yMin: {kmin}, yMax: {kmin},
          borderColor: '#a32d2d', borderWidth: 1.5, borderDash: [6,4],
          label: {{ display: true, content: 'min operating level {kmin}m — generation halts',
                   position: 'start', backgroundColor: 'rgba(255,255,255,.85)',
                   color: '#a32d2d', font: {{ size: 11 }} }} }},
        full: {{ type: 'line', yMin: {kmax}, yMax: {kmax},
          borderColor: '#2c6b33', borderWidth: 1.5, borderDash: [6,4],
          label: {{ display: true, content: 'full — max operating level {kmax}m',
                   position: 'end', backgroundColor: 'rgba(255,255,255,.85)',
                   color: '#2c6b33', font: {{ size: 11 }} }} }}
      }} }} }}
    }}
  }});
}}

const outlook = {outlook_json};
if (outlook) {{
  const rows = [...outlook.oni_rows, ...outlook.analogue_rows];
  new Chart(document.getElementById('outlook'), {{
    data: {{
      labels: rows.map(r => r.label),
      datasets: [
        {{ type: 'bar', label: 'p10–p90', data: rows.map(r => [r.p10, r.p90]),
          backgroundColor: rows.map(r => r.label.includes('central') ?
            'rgba(214,69,65,.45)' : 'rgba(120,150,190,.45)'),
          borderWidth: 0, barPercentage: .55 }},
        {{ type: 'scatter', label: 'median', data: rows.map(r => r.p50),
          backgroundColor: '#1a1a1a', pointRadius: 4, pointStyle: 'rectRot' }}
      ]
    }},
    options: {{
      scales: {{
        y: {{ min: 474, max: 489,
          title: {{ display: true, text: 'peak Apr–Sep 2027 level (m asl)' }} }},
        x: {{ ticks: {{ font: {{ size: 10 }} }} }}
      }},
      plugins: {{ annotation: {{ annotations: {{
        severe: {{ type: 'box', yMin: 475.5, yMax: 478, borderWidth: 0,
          backgroundColor: 'rgba(214,69,65,.10)' }},
        amber: {{ type: 'box', yMin: 478, yMax: 481, borderWidth: 0,
          backgroundColor: 'rgba(239,159,39,.10)' }},
        minop: {{ type: 'line', yMin: 475.5, yMax: 475.5, borderWidth: 1.5,
          borderColor: '#a32d2d', borderDash: [6,4] }},
        current: {{ type: 'line', yMin: outlook.current_level,
          yMax: outlook.current_level, borderColor: '#58a', borderWidth: 1,
          borderDash: [2,3],
          label: {{ display: true, content: 'current level', position: 'start',
            backgroundColor: 'rgba(255,255,255,.85)', color: '#185FA5',
            font: {{ size: 10 }} }} }}
      }} }} }}
    }}
  }});
}}

if (turbineData) {{
  if (turbineData.zpc) {{
    const z = turbineData.zpc;
    document.getElementById('qHint').insertAdjacentHTML('afterbegin',
      '<b>Bank split (ZPC widget, ' + z.date + '): Kariba South ' + z.mw +
      'MW \u2248 ' + z.m3s + ' m\u00b3/s' +
      (z.zesco_m3s !== null ? '; ZESCO residual vs 30d-mean combined \u2248 ' +
        z.zesco_m3s + ' m\u00b3/s' : '') + '.</b> ');
  }}
  if (turbineData.rate_latest !== undefined) {{
    document.getElementById('ddHint').insertAdjacentHTML('afterbegin',
      '<b>Latest 4-week rate (' + turbineData.asof + '): ' +
      turbineData.rate_latest.toFixed(2) + ' m/wk.</b> ');
  }}
  new Chart(document.getElementById('turbine'), {{
    data: {{ datasets: [
      {{ type: 'scatter', label: 'daily discharge', data: turbineData.discharge,
        backgroundColor: '#58a', pointRadius: 2 }},
      {{ type: 'line', label: '30-day mean', data: turbineData.discharge_30d,
        borderColor: '#d33', borderWidth: 2, pointRadius: 0, tension: .2,
        spanGaps: 1000*3600*24*10 }}
    ] }},
    options: {{
      scales: {{
        x: {{ type: 'time', ticks: {{ maxTicksLimit: 10 }} }},
        y: {{ title: {{ display: true, text: 'm\u00b3/s' }}, beginAtZero: true }}
      }},
      plugins: {{ annotation: {{ annotations: {{
        ration: {{ type: 'line', yMin: 800, yMax: 800,
          borderColor: '#a32d2d', borderWidth: 1.5, borderDash: [6,4],
          label: {{ display: true, content: 'heavy rationing (30d mean < 800)',
                   position: 'start', backgroundColor: 'rgba(255,255,255,.85)',
                   color: '#a32d2d', font: {{ size: 10 }} }} }},
        alloc: {{ type: 'line', yMin: 951, yMax: 951,
          borderColor: '#854f0b', borderWidth: 1.5, borderDash: [3,3],
          label: {{ display: true, content: '2026 allocation run-rate (30 BCM/yr)',
                   position: 'end', backgroundColor: 'rgba(255,255,255,.85)',
                   color: '#854f0b', font: {{ size: 10 }} }} }}
      }} }} }}
    }}
  }});
  new Chart(document.getElementById('drawdown'), {{
    type: 'line',
    data: {{ datasets: [
      {{ label: '4-week drawdown rate', data: turbineData.rate,
        borderColor: '#333', borderWidth: 2, pointRadius: 0, tension: .25 }}
    ] }},
    options: {{
      plugins: {{
        legend: {{ display: false }},
        annotation: {{ annotations: {{
          alarm: {{ type: 'box', yMin: 0.20, yMax: 0.30, adjustScaleRange: false,
            backgroundColor: 'rgba(214,69,65,.18)', borderWidth: 0,
            label: {{ display: true, content: 'alarm: 478m by mid-Jan',
                     position: {{ x: 'start', y: 'end' }},
                     color: '#a32d2d', font: {{ size: 10 }} }} }},
          red: {{ type: 'box', yMin: 0.15, yMax: 0.20, adjustScaleRange: false,
            backgroundColor: 'rgba(214,69,65,.09)', borderWidth: 0,
            label: {{ display: true, content: 'red flag: 478m in play if refill late',
                     position: {{ x: 'start', y: 'center' }},
                     color: '#a32d2d', font: {{ size: 10 }} }} }},
          watch: {{ type: 'box', yMin: 0.10, yMax: 0.15, adjustScaleRange: false,
            backgroundColor: 'rgba(239,159,39,.10)', borderWidth: 0,
            label: {{ display: true, content: 'watch',
                     position: {{ x: 'start', y: 'center' }},
                     color: '#854f0b', font: {{ size: 10 }} }} }},
          histmean: {{ type: 'line', yMin: 0.131, yMax: 0.131,
            borderColor: '#888', borderWidth: 1, borderDash: [4,3],
            label: {{ display: true, content: 'historical pre-refill mean',
                     position: 'end', backgroundColor: 'rgba(255,255,255,.85)',
                     color: '#666', font: {{ size: 9 }} }} }},
          zero: {{ type: 'line', yMin: 0, yMax: 0,
            borderColor: '#bbb', borderWidth: 1 }}
        }} }}
      }},
      scales: {{
        x: {{ type: 'time', ticks: {{ maxTicksLimit: 10 }} }},
        y: {{ title: {{ display: true, text: 'm/week (positive = falling)' }},
             suggestedMin: -0.1, suggestedMax: 0.25 }}
      }}
    }}
  }});
}}

const riskHist = {risk_hist_json};
if (Object.keys(riskHist).length) {{
  const rPalette = {{'Zambia':'#d33','Zimbabwe':'#a85','DRC':'#58a',
                    'Mozambique':'#2c6b33','Malawi':'#c58'}};
  new Chart(document.getElementById('riskhist'), {{
    type: 'line',
    data: {{ datasets: Object.entries(riskHist).map(([c, pts]) => ({{
      label: c, data: pts, borderColor: rPalette[c] || '#999',
      borderWidth: c === 'Zambia' ? 2.5 : 1.4, pointRadius: 0, tension: .25
    }})) }},
    options: {{
      scales: {{
        x: {{ type: 'time', ticks: {{ maxTicksLimit: 12 }} }},
        y: {{ title: {{ display: true, text: 'composite risk (σ)' }} }}
      }},
      plugins: {{ annotation: {{ annotations: {{
        hi: {{ type: 'line', yMin: 1.25, yMax: 1.25, borderColor: '#a32d2d',
          borderWidth: 1, borderDash: [5,4],
          label: {{ display: true, content: 'high', position: 'start',
            color: '#a32d2d', backgroundColor: 'rgba(255,255,255,.8)',
            font: {{ size: 10 }} }} }},
        el: {{ type: 'line', yMin: 0.5, yMax: 0.5, borderColor: '#854f0b',
          borderWidth: 1, borderDash: [5,4],
          label: {{ display: true, content: 'elevated', position: 'start',
            color: '#854f0b', backgroundColor: 'rgba(255,255,255,.8)',
            font: {{ size: 10 }} }} }}
      }} }} }}
    }}
  }});
}}

const seas5Data = {seas5_json};
const s5grid = document.getElementById('seas5');
Object.entries(seas5Data).forEach(([basin, cfg]) => {{
  const div = document.createElement('div');
  div.className = 'panel';
  const last = cfg.inits[cfg.inits.length - 1];
  let shares = '';
  if (last.dry_share !== undefined)
    shares = `${{last.dry_share}}% of members in the dry tercile, ` +
             `${{last.wet_share}}% wet`;
  div.innerHTML = `<h3>${{cfg.label}}</h3>` +
    `<p class="note">latest init covers ${{last.cover}} · ${{shares}}</p><canvas></canvas>`;
  s5grid.appendChild(div);
  const n = cfg.inits.length;
  const jit = i => (i % 7 - 3) * 0.055;
  new Chart(div.querySelector('canvas'), {{
    data: {{
      labels: cfg.inits.map(e => e.label),
      datasets: [
        {{ type: 'bar', label: 'p10–p90',
          data: cfg.inits.map(e => [e.p10, e.p90]),
          backgroundColor: 'rgba(120,150,190,.25)', barPercentage: .5 }},
        {{ type: 'bar', label: 'p25–p75',
          data: cfg.inits.map(e => [e.p25, e.p75]),
          backgroundColor: 'rgba(120,150,190,.55)', barPercentage: .5,
          grouped: false }},
        {{ type: 'scatter', label: 'median',
          data: cfg.inits.map(e => e.p50),
          backgroundColor: '#1a1a1a', pointStyle: 'rectRot', pointRadius: 4 }},
        {{ type: 'scatter', label: 'members (latest)',
          data: cfg.latest_members.map((v, i) => ({{x: n - 1 + jit(i), y: v}})),
          backgroundColor: 'rgba(24,95,165,.5)', pointRadius: 2 }}
      ]
    }},
    options: {{
      plugins: {{
        legend: {{ display: false }},
        annotation: {{ annotations: {{
          normal: {{ type: 'line', yMin: 100, yMax: 100,
            borderColor: '#888', borderWidth: 1 }},
          drought: cfg.bench_2324 === null ? undefined : {{
            type: 'line', yMin: cfg.bench_2324, yMax: cfg.bench_2324,
            borderColor: '#a32d2d', borderWidth: 1.2, borderDash: [5,4],
            label: {{ display: true, content: '2023/24 observed',
              position: 'end', backgroundColor: 'rgba(255,255,255,.85)',
              color: '#a32d2d', font: {{ size: 10 }} }} }}
        }} }}
      }},
      scales: {{
        x: {{ offset: true }},
        y: {{ title: {{ display: true, text: '% of climatology' }} }}
      }}
    }}
  }});
}});

const rainData = {rain_json};
const rainGrid = document.getElementById('rain');
const seasonTick = d => {{
  const marks = {{0:'Nov', 30:'Dec', 61:'Jan', 92:'Feb', 120:'Mar', 150:''}};
  return marks[d];
}};
Object.entries(rainData).forEach(([basin, cfg], bi) => {{
  const div = document.createElement('div');
  div.className = 'panel';
  div.innerHTML = `<h3>${{cfg.label}}</h3>` +
    `<p class="note">last season ${{cfg.last_season}}: ${{Math.round(cfg.last_total_mm)}}mm ` +
    `(${{cfg.last_pct_normal}}% of median)</p><canvas></canvas>`;
  rainGrid.appendChild(div);
  const days = Array.from({{length: 151}}, (_, i) => i);
  const anaPalette = ['#999','#c58','#58a','#a85'];
  const lineSets = Object.entries(cfg.lines).map(([label, pts], i) => {{
    const current = label.startsWith('2026');
    return {{ label, data: pts, parsing: false,
      borderColor: current ? '#d33' : anaPalette[i % 4],
      borderWidth: current ? 3 : 1.3, pointRadius: 0, tension: .2 }};
  }});
  if (cfg.prelim && cfg.prelim.length) {{
    lineSets.push({{ label: 'prelim (2-3d lag)', data: cfg.prelim,
      parsing: false, borderColor: '#d33', borderDash: [5,4],
      borderWidth: 3, pointRadius: 0, tension: .2 }});
  }}
  new Chart(div.querySelector('canvas'), {{
    type: 'line',
    data: {{ datasets: [
      {{ label: '80th pct', data: days.map(d => ({{x: d, y: cfg.band.hi[d]}})),
        parsing: false, borderWidth: 0, pointRadius: 0, fill: '+1',
        backgroundColor: 'rgba(120,150,190,.16)' }},
      {{ label: '20th pct', data: days.map(d => ({{x: d, y: cfg.band.lo[d]}})),
        parsing: false, borderWidth: 0, pointRadius: 0 }},
      {{ label: 'median', data: days.map(d => ({{x: d, y: cfg.band.med[d]}})),
        parsing: false, borderColor: '#aaa', borderDash: [4,3],
        borderWidth: 1.2, pointRadius: 0 }},
      ...lineSets
    ] }},
    options: {{
      plugins: {{
        legend: {{ labels: {{ filter: i =>
          !['80th pct','20th pct'].includes(i.text) }} }},
        tooltip: {{ callbacks: {{
          title: items => {{
            const d = new Date(2000, 10, 1);
            d.setDate(d.getDate() + Math.round(items[0].parsed.x));
            return d.toLocaleDateString('en-GB',
              {{ day: 'numeric', month: 'short' }});
          }},
          label: ctx => `${{ctx.dataset.label}}: ${{ctx.parsed.y}}mm`
        }} }}
      }},
      scales: {{
        x: {{ type: 'linear', min: 0, max: 150,
          ticks: {{ stepSize: 1, autoSkip: false,
            callback: v => seasonTick(v) }},
          grid: {{ drawOnChartArea: false }} }},
        y: {{ title: {{ display: true, text: 'cumulative mm' }} }}
      }}
    }}
  }});
}});

const copperData = {copper_json};
if (Object.keys(copperData).length) {{
  new Chart(document.getElementById('copper'), {{
    type: 'line',
    data: {{ datasets: Object.entries(copperData).map(([label, pts], i) => ({{
      label, data: pts,
      borderColor: label.startsWith('DRC') ? '#58a' : '#d33',
      borderWidth: 2, pointRadius: 1.5, tension: .25
    }})) }},
    options: {{ scales: {{
      x: {{ type: 'time', ticks: {{ maxTicksLimit: 12 }} }},
      y: {{ title: {{ display: true, text: 'kt / month' }}, beginAtZero: true }}
    }} }}
  }});
}}

const flowsData = {flows_json};
const flowsGrid = document.getElementById('flows');
const hyTick = d => ({{0:'Oct',61:'Dec',123:'Feb',182:'Apr',243:'Jun',304:'Aug'}})[d];
flowsData.forEach(p => {{
  const div = document.createElement('div');
  div.className = 'panel';
  const yoy = p.yoy === null ? '' :
    ` · ${{p.yoy > 0 ? '+' : ''}}${{p.yoy}}% vs year ago`;
  div.innerHTML = `<h3>${{p.label}}</h3>` +
    `<p class="note">${{p.note}} · latest ${{p.latest}}${{yoy}}</p><canvas></canvas>`;
  flowsGrid.appendChild(div);
  const keys = Object.keys(p.series).sort();
  new Chart(div.querySelector('canvas'), {{
    type: 'line',
    data: {{ datasets: keys.map((k, i) => ({{
      label: k, data: p.series[k], parsing: false,
      borderColor: i === keys.length - 1 ? '#d33' : '#aab',
      borderWidth: i === keys.length - 1 ? 2.2 : 1.3,
      pointRadius: 0, tension: .2 }})) }},
    options: {{
      scales: {{
        x: {{ type: 'linear', min: 0, max: 365,
          ticks: {{ stepSize: 1, autoSkip: false, callback: hyTick }},
          grid: {{ drawOnChartArea: false }} }},
        y: {{ title: {{ display: true, text: 'm³/s' }}, beginAtZero: true }}
      }}
    }}
  }});
}});

const grid = document.getElementById('panels');
panels.forEach((p, idx) => {{
  const div = document.createElement('div');
  div.className = 'panel';
  let chip = '';
  if (p.z !== null) {{
    const cls = p.z <= -1 ? 'zlow' : (p.z >= 1 ? 'zhigh' : 'zmid');
    chip = ` <span class="z ${{cls}}">${{p.z > 0 ? '+' : ''}}${{p.z}}σ</span>`;
  }}
  div.innerHTML = `<h3>${{p.label}}${{chip}}</h3><p class="note">${{p.note}}</p>` +
                  `<canvas id="panel${{idx}}"></canvas>`;
  grid.appendChild(div);
  const labels = p.rows.map(r => r.m);
  new Chart(div.querySelector('canvas'), {{
    type: 'line',
    data: {{ labels, datasets: [
      {{ label: 'hi', data: p.rows.map(r => r.hi), borderWidth: 0,
        pointRadius: 0, fill: '+1', backgroundColor: 'rgba(120,150,190,.18)' }},
      {{ label: 'lo', data: p.rows.map(r => r.lo), borderWidth: 0, pointRadius: 0 }},
      {{ label: 'normal', data: p.rows.map(r => r.mean), borderColor: '#aaa',
        borderDash: [4,3], borderWidth: 1, pointRadius: 0 }},
      {{ label: 'observed', data: p.rows.map(r => r.obs), borderColor: '#d33',
        borderWidth: 2, pointRadius: 0, spanGaps: true }}
    ] }},
    options: {{ plugins: {{ legend: {{ display: false }} }},
      scales: {{ x: {{ ticks: {{ maxTicksLimit: 6 }} }},
                y: {{ title: {{ display: true, text: 'm asl' }} }} }} }}
  }});
}});
</script>
</body>
</html>
"""


def _outlook_table(payload):
    hdr = ("<tr><th>Scenario</th><th>Season rain</th><th>Peak 2027 (p10–p90)</th>"
           "<th>Storage at median</th><th>P(peak &lt; 481)</th>"
           "<th>P(peak &lt; 478)</th></tr>")
    rows = []
    for r in payload["oni_rows"] + payload["analogue_rows"]:
        rain = f"{r['rain_median']}mm" if "rain_median" in r else "—"
        rows.append(
            f"<tr><td>{r['label']}</td><td>{rain}</td>"
            f"<td>{r['p50']}m ({r['p10']}–{r['p90']})</td>"
            f"<td>{r['p50_storage_pct']}%</td>"
            f"<td>{r['prob_below_481']}%</td>"
            f"<td>{r['prob_below_478']}%</td></tr>"
        )
    return f"<table>{hdr}{''.join(rows)}</table>"


def build():
    try:
        outlook = model.scenarios_payload()
    except Exception:
        outlook = None
    try:
        scores = risk.compute()
    except Exception:
        scores = None
    st = status()
    status_table = st.to_html(index=False) if not st.empty else "<p>No data yet.</p>"
    html = TEMPLATE.format(
        outlook_json=json.dumps(outlook),
        outlook_table=_outlook_table(outlook) if outlook else "",
        fit_rain=outlook["fit"]["rain"] if outlook else "",
        fit_storage=outlook["fit"]["storage"] if outlook else "",
        cur_level=outlook["current_level"] if outlook else "",
        l_nov=outlook["l_nov_median"] if outlook else "",
        enso_json=json.dumps(_enso_tracker()),
        iod_json=json.dumps(_iod_tracker()),
        rain_json=json.dumps(_rain_tracker()),
        seas5_json=json.dumps(_seas5_panels()),
        copper_json=json.dumps(_copper_series()),
        flows_json=json.dumps(_flows_panels()),
        risk_hist_json=json.dumps(_risk_history()),
        kariba_json=json.dumps(_kariba_series()),
        kariba_seasonal_json=json.dumps(_kariba_seasonal()),
        turbine_json=json.dumps(_drawdown_monitor()),
        panels_json=json.dumps(_regional_panels()),
        status_table=status_table,
        stamp=datetime.now().strftime("%Y-%m-%d %H:%M"),
        kmin=KARIBA_MIN_OPERATING_M,
        kmax=KARIBA_MAX_OPERATING_M,
    )
    out = OUTPUT / "dashboard.html"
    out.write_text(html)
    return str(out)


if __name__ == "__main__":
    print(build())

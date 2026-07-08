"""Phase 2 model layer: conditional Kariba storage outlook.

Two reduced-form relationships, fit on the stored series:

  (1) rainfall model   R_Y      ~ a + b * ONI_DJF(Y)
      Nov-Mar rainfall over the Kariba catchment on the DJF Oceanic Nino
      Index centred in the middle of that season. 45 seasons (1981/82-).

  (2) storage model    dL_Y     ~ a + b * R_Y + c * L_nov(Y)
      Change from the season-start level (Nov 1) to the following season
      peak (max Apr-Sep). The starting level enters because ZRA policy and
      spill behaviour depend on it. ~34 seasons (1992/93-, altimetry era).

The storage response is a *reduced form*: it embeds ZRA's average
allocation behaviour over the sample, not reservoir physics. A regime
change in policy (e.g. post-restructuring conservatism) shifts it.

Projection: Monte Carlo through both equations — ONI scenario -> rainfall
distribution (model 1 residuals) -> peak-level distribution (model 2
residuals), with starting-level uncertainty from the Jul->Nov drawdown
spread. Seeded for reproducibility.
"""
from datetime import datetime

import numpy as np
import pandas as pd

from storage import load_series

FIRST_RAIN_SEASON = 1981
FIRST_LEVEL_SEASON = 1992
SEED = 20260708


# Kariba implied generation: P[MW] = g·Q·H·η/1000, H = level − tailwater.
# Tailwater 390m and η=0.90 are validated against rated unit specs
# (KNBE: 180MW at 227.6 m³/s, 89m head -> η=0.906; gross head range 85–106.5m
# over the 475.5–488.5m operating band). Nameplate 2,130MW = North 1,080 +
# South 1,050 (post-2018 uprates; discharge record starts 2019).
KARIBA_TAILWATER_M = 390.0
KARIBA_EFF = 0.90
KARIBA_CAPACITY_MW = 2130.0


def implied_generation() -> pd.DataFrame:
    """Daily implied Kariba output (MW) from discharge x head x efficiency."""
    df = load_series("kariba_reservoir_zra")
    if df.empty or "turbine_discharge_m3s" not in df.columns:
        return pd.DataFrame()
    d = df.dropna(subset=["turbine_discharge_m3s", "level_m"]).copy()
    head = d["level_m"] - KARIBA_TAILWATER_M
    mw = 9.81 * d["turbine_discharge_m3s"] * head * KARIBA_EFF / 1000.0
    d["implied_mw"] = np.minimum(mw, KARIBA_CAPACITY_MW).round(0)
    d["utilization"] = (d["implied_mw"] / KARIBA_CAPACITY_MW * 100).round(1)
    return d[["date", "implied_mw", "utilization"]]


# ------------------------------------------------------------- inputs ----

def merged_level_daily() -> pd.Series:
    """One Kariba level series: ZRA gauge where available, else altimetry."""
    frames = []
    for name, prio in [
        ("altimetry_gwm_kariba", 0),
        ("altimetry_dahiti_kariba_31", 1),
        ("kariba_reservoir_zra", 2),
        ("kariba_level_zra", 2),
    ]:
        df = load_series(name)
        if df.empty or "level_m" not in df.columns:
            continue
        d = df.dropna(subset=["level_m"])[["date", "level_m"]].copy()
        d["date"] = d["date"].dt.normalize()
        d["prio"] = prio
        frames.append(d)
    allf = pd.concat(frames, ignore_index=True)
    allf = allf.sort_values(["date", "prio"]).groupby("date").last()
    return allf["level_m"]


def season_rainfall(basin="kariba") -> pd.Series:
    """Total Nov-Mar rainfall (mm) indexed by season start year."""
    daily = load_series(f"rain_{basin}_daily")
    out = {}
    for y in range(FIRST_RAIN_SEASON, datetime.now().year + 1):
        sel = daily[
            (daily["date"] >= pd.Timestamp(y, 11, 1))
            & (daily["date"] <= pd.Timestamp(y + 1, 3, 31))
        ]
        if len(sel) < 140:  # incomplete season
            continue
        out[y] = sel["precip_mm"].sum()
    return pd.Series(out, name="rain_mm")


def oni_djf() -> pd.Series:
    """DJF ONI anomaly indexed by season start year (DJF of Y+1)."""
    oni = load_series("enso_oni")
    djf = oni[oni["season"] == "DJF"].set_index(oni[oni["season"] == "DJF"]["date"].dt.year)
    return pd.Series(djf["oni_anom"].values, index=djf.index - 1, name="oni_djf")


def _level_at(levels: pd.Series, when: pd.Timestamp, window_days=15):
    sel = levels[
        (levels.index >= when - pd.Timedelta(days=window_days))
        & (levels.index <= when + pd.Timedelta(days=window_days))
    ]
    if not len(sel):
        return np.nan
    return sel.iloc[np.abs((sel.index - when).total_seconds()).argmin()]


def season_levels() -> pd.DataFrame:
    """Per season: start level (Nov 1) and following Apr-Sep peak."""
    levels = merged_level_daily()
    rows = {}
    for y in range(FIRST_LEVEL_SEASON, datetime.now().year):
        l_nov = _level_at(levels, pd.Timestamp(y, 11, 1))
        peak_window = levels[
            (levels.index >= pd.Timestamp(y + 1, 4, 1))
            & (levels.index <= pd.Timestamp(y + 1, 9, 30))
        ]
        if np.isnan(l_nov) or peak_window.empty:
            continue
        rows[y] = {"l_nov": l_nov, "peak": peak_window.max()}
    df = pd.DataFrame(rows).T
    df["dl"] = df["peak"] - df["l_nov"]
    return df


# -------------------------------------------------------------- models ----

def fit_rain_model(basin="kariba"):
    rain, oni = season_rainfall(basin), oni_djf()
    df = pd.concat([rain, oni], axis=1).dropna()
    b, a = np.polyfit(df["oni_djf"], df["rain_mm"], 1)
    resid = df["rain_mm"] - (a + b * df["oni_djf"])
    return {
        "a": a, "b": b, "resid_sd": resid.std(ddof=2), "n": len(df),
        "r": np.corrcoef(df["oni_djf"], df["rain_mm"])[0, 1],
        "data": df,
    }


def fit_storage_model(basin="kariba"):
    rain = season_rainfall(basin)
    lev = season_levels()
    df = lev.join(rain).dropna()
    X = np.column_stack([np.ones(len(df)), df["rain_mm"], df["l_nov"]])
    coef, *_ = np.linalg.lstsq(X, df["dl"], rcond=None)
    fitted = X @ coef
    resid = df["dl"] - fitted
    ss_tot = ((df["dl"] - df["dl"].mean()) ** 2).sum()
    return {
        "a": coef[0], "b_rain": coef[1], "c_lnov": coef[2],
        "resid_sd": resid.std(ddof=3), "n": len(df),
        "r2": 1 - (resid ** 2).sum() / ss_tot,
        "data": df,
    }


def jul_to_nov_drawdown() -> dict:
    """Historical level change from early July to Nov 1 (start of season)."""
    levels = merged_level_daily()
    diffs = []
    for y in range(FIRST_LEVEL_SEASON, datetime.now().year):
        l_jul = _level_at(levels, pd.Timestamp(y, 7, 8))
        l_nov = _level_at(levels, pd.Timestamp(y, 11, 1))
        if not (np.isnan(l_jul) or np.isnan(l_nov)):
            diffs.append(l_nov - l_jul)
    diffs = np.array(diffs)
    return {"mean": diffs.mean(), "sd": diffs.std(ddof=1), "n": len(diffs)}


def level_to_pct():
    """Interpolator from level (m) to ZRA usable storage %, from observed pairs."""
    frames = []
    for name in ["kariba_reservoir_zra", "kariba_level_zra"]:
        df = load_series(name)
        if not df.empty and {"level_m", "pct_full"} <= set(df.columns):
            frames.append(df[["level_m", "pct_full"]].dropna())
    pairs = pd.concat(frames).groupby("level_m")["pct_full"].median().sort_index()
    return lambda lv: np.interp(lv, pairs.index.values, pairs.values)


# ---------------------------------------------------------- projection ----

def project(oni_scenario: float, n_draws=20000, basin="kariba", current_level=None):
    """Monte Carlo peak-2027 level distribution for one ONI DJF scenario."""
    rng = np.random.default_rng(SEED)
    rm = fit_rain_model(basin)
    sm = fit_storage_model(basin)
    dd = jul_to_nov_drawdown()
    levels = merged_level_daily()
    if current_level is None:
        current_level = levels.iloc[-1]

    l_nov = current_level + rng.normal(dd["mean"], dd["sd"], n_draws)
    rain = rm["a"] + rm["b"] * oni_scenario + rng.normal(0, rm["resid_sd"], n_draws)
    rain = np.clip(rain, 150, None)
    dl = (
        sm["a"] + sm["b_rain"] * rain + sm["c_lnov"] * l_nov
        + rng.normal(0, sm["resid_sd"], n_draws)
    )
    peak = np.clip(l_nov + dl, None, 488.5)  # spill cap at full
    to_pct = level_to_pct()
    pcts = {p: float(np.percentile(peak, p)) for p in (10, 25, 50, 75, 90)}
    return {
        "oni_scenario": oni_scenario,
        "current_level": float(current_level),
        "l_nov_median": float(np.median(l_nov)),
        "rain_median": float(np.median(rain)),
        "peak_pct": pcts,
        "peak_pct_storage": {p: float(to_pct(v)) for p, v in pcts.items()},
        "prob_peak_below_481": float((peak < 481).mean()),
        "prob_peak_below_478": float((peak < 478).mean()),
        "prob_peak_below_476": float((peak < 476).mean()),
    }


def project_fixed_rain(rain_mm: float, n_draws=20000, current_level=None):
    """Peak-2027 distribution if season rainfall repeats a known analogue."""
    rng = np.random.default_rng(SEED + 1)
    sm = fit_storage_model()
    dd = jul_to_nov_drawdown()
    levels = merged_level_daily()
    if current_level is None:
        current_level = levels.iloc[-1]
    l_nov = current_level + rng.normal(dd["mean"], dd["sd"], n_draws)
    dl = (
        sm["a"] + sm["b_rain"] * rain_mm + sm["c_lnov"] * l_nov
        + rng.normal(0, sm["resid_sd"], n_draws)
    )
    peak = np.clip(l_nov + dl, None, 488.5)
    return {
        "rain_mm": rain_mm,
        "peak_median": float(np.median(peak)),
        "peak_p10": float(np.percentile(peak, 10)),
        "peak_p90": float(np.percentile(peak, 90)),
        "prob_peak_below_481": float((peak < 481).mean()),
        "prob_peak_below_478": float((peak < 478).mean()),
    }


def project_seas5(n_draws=20000, current_level=None):
    """Peak-2027 distribution conditioned on the SEAS5 member ensemble.

    Each draw: a member's precip ratio (vs model hindcast climo) applied to
    the CHIRPS median season total, plus noise for the season months not yet
    inside SEAS5's 6-month lead window (scaled share of the rainfall-model
    residual). Assumes the forecast anomaly persists into uncovered months.
    """
    s5 = load_series("seas5_kariba")
    if s5.empty:
        return None
    init = s5["date"].max()
    members = s5[s5["date"] == init]
    ratios = members["ratio"].to_numpy()
    covered = str(members["months_covered"].iloc[0]).split(",")
    n_covered = len([m for m in covered if m])

    rng = np.random.default_rng(SEED + 2)
    rm = fit_rain_model()
    sm = fit_storage_model()
    dd = jul_to_nov_drawdown()
    levels = merged_level_daily()
    if current_level is None:
        current_level = levels.iloc[-1]

    climo = float(season_rainfall().median())
    uncovered_frac = max(0.0, (5 - n_covered) / 5)
    rain = climo * rng.choice(ratios, n_draws, replace=True) + rng.normal(
        0, rm["resid_sd"] * np.sqrt(uncovered_frac), n_draws
    )
    rain = np.clip(rain, 150, None)
    l_nov = current_level + rng.normal(dd["mean"], dd["sd"], n_draws)
    dl = (
        sm["a"] + sm["b_rain"] * rain + sm["c_lnov"] * l_nov
        + rng.normal(0, sm["resid_sd"], n_draws)
    )
    peak = np.clip(l_nov + dl, None, 488.5)
    return {
        "init": init,
        "n_members": len(ratios),
        "ratio_median": float(np.median(ratios)),
        "months_covered": n_covered,
        "rain_median": float(np.median(rain)),
        "peak_median": float(np.median(peak)),
        "peak_p10": float(np.percentile(peak, 10)),
        "peak_p90": float(np.percentile(peak, 90)),
        "prob_peak_below_481": float((peak < 481).mean()),
        "prob_peak_below_478": float((peak < 478).mean()),
    }


ANALOGUE_RAINS = {  # Kariba-catchment Nov-Mar totals from the CHIRPS record
    "2023/24 repeat (495mm)": 495,
    "1982/83 repeat (672mm)": 672,
    "2015/16 repeat (760mm)": 760,
    "median season (777mm)": 777,
}

# +3.0 is beyond the observed record (1997/98 and 2015/16 peaked ~+2.5) —
# a stress case that extrapolates the linear rainfall fit out of sample.
ONI_SCENARIOS = [1.0, 1.5, 2.0, 2.5, 3.0]
CENTRAL_ONI = 2.0


def scenarios_payload():
    """Dashboard-ready projection bundle."""
    rm = fit_rain_model()
    sm = fit_storage_model()
    to_pct = level_to_pct()
    oni_rows = []
    for oni in ONI_SCENARIOS:
        p = project(oni)
        oni_rows.append({
            "label": f"ONI {oni:+.1f}" + (" (central)" if oni == CENTRAL_ONI else ""),
            "rain_median": round(p["rain_median"]),
            "p10": round(p["peak_pct"][10], 1),
            "p50": round(p["peak_pct"][50], 1),
            "p90": round(p["peak_pct"][90], 1),
            "p50_storage_pct": round(p["peak_pct_storage"][50]),
            "prob_below_481": round(100 * p["prob_peak_below_481"]),
            "prob_below_478": round(100 * p["prob_peak_below_478"]),
        })
    s5 = project_seas5()
    if s5 is not None:
        to_pct_fn = to_pct
        oni_rows.append({
            "label": (f"SEAS5 ens. (init {s5['init']:%b %Y}, "
                      f"{s5['months_covered']}/5 mo)"),
            "rain_median": round(s5["rain_median"]),
            "p10": round(s5["peak_p10"], 1),
            "p50": round(s5["peak_median"], 1),
            "p90": round(s5["peak_p90"], 1),
            "p50_storage_pct": round(float(to_pct_fn(s5["peak_median"]))),
            "prob_below_481": round(100 * s5["prob_peak_below_481"]),
            "prob_below_478": round(100 * s5["prob_peak_below_478"]),
        })
    ana_rows = []
    for label, rain in ANALOGUE_RAINS.items():
        p = project_fixed_rain(rain)
        ana_rows.append({
            "label": label,
            "p10": round(p["peak_p10"], 1),
            "p50": round(p["peak_median"], 1),
            "p90": round(p["peak_p90"], 1),
            "p50_storage_pct": round(float(to_pct(p["peak_median"]))),
            "prob_below_481": round(100 * p["prob_peak_below_481"]),
            "prob_below_478": round(100 * p["prob_peak_below_478"]),
        })
    central = project(CENTRAL_ONI)
    return {
        "asof": datetime.now().strftime("%Y-%m-%d"),
        "current_level": round(central["current_level"], 2),
        "l_nov_median": round(central["l_nov_median"], 1),
        "central": {
            "oni": CENTRAL_ONI,
            "p50": round(central["peak_pct"][50], 1),
            "prob_below_481": round(100 * central["prob_peak_below_481"]),
            "prob_below_478": round(100 * central["prob_peak_below_478"]),
        },
        "fit": {
            "rain": f"rain = {rm['a']:.0f} {rm['b']:+.0f}·ONI (r={rm['r']:.2f}, "
                    f"±{rm['resid_sd']:.0f}mm, n={rm['n']})",
            "storage": f"ΔL = {sm['a']:.1f} {sm['b_rain']:+.4f}·rain "
                       f"{sm['c_lnov']:+.3f}·L_nov (R²={sm['r2']:.2f}, "
                       f"±{sm['resid_sd']:.1f}m, n={sm['n']})",
        },
        "oni_rows": oni_rows,
        "analogue_rows": ana_rows,
    }


def summary():
    rm = fit_rain_model()
    sm = fit_storage_model()
    dd = jul_to_nov_drawdown()
    print(f"rainfall model (n={rm['n']}): rain = {rm['a']:.0f} {rm['b']:+.0f}*ONI, "
          f"r={rm['r']:.2f}, resid sd={rm['resid_sd']:.0f}mm")
    print(f"storage model (n={sm['n']}): dL = {sm['a']:.1f} "
          f"{sm['b_rain']:+.4f}*rain {sm['c_lnov']:+.3f}*L_nov, "
          f"R2={sm['r2']:.2f}, resid sd={sm['resid_sd']:.2f}m")
    print(f"Jul->Nov drawdown: {dd['mean']:.2f}m ± {dd['sd']:.2f} (n={dd['n']})")
    for oni in (1.0, 1.5, 2.0, 2.5):
        p = project(oni)
        print(f"ONI {oni:+.1f}: rain~{p['rain_median']:.0f}mm, "
              f"peak27 p10/p50/p90 = {p['peak_pct'][10]:.1f}/"
              f"{p['peak_pct'][50]:.1f}/{p['peak_pct'][90]:.1f}m, "
              f"P(<478)={p['prob_peak_below_478']:.0%}, "
              f"P(<481)={p['prob_peak_below_481']:.0%}")


if __name__ == "__main__":
    summary()

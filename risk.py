"""Composite country risk scores: ENSO -> hydro -> power -> mining exposure.

Every indicator is a signed z-score where POSITIVE = credit-negative,
normalised against its own history at the same point in the seasonal cycle.
All indicator functions take `asof` and use only observations dated on or
before it, so `compute()` (today) and `backtest()` (monthly since 2019) run
the same code without look-ahead. Caveat: backtest is point-in-time on
observation dates, not publication dates — flattering for the slow BCC
series, immaterial for the physical ones.

Weights are physical-exposure judgments (hydro share of generation x mining
share of exports), documented inline — deliberately hardcoded and visible,
not fitted. Market prices (LME, FX, spreads) are deliberately excluded:
the score's purpose is to lead the market, not echo it.

Indicators out of season (rainfall verification Jun-Oct) or stale (>60d)
are dropped and the remaining weights renormalised.
"""
from datetime import datetime
from functools import lru_cache

import numpy as np
import pandas as pd

import model
from storage import load_series, save_series

Z_CAP = 3.0
STALE_DAYS = 75


@lru_cache(maxsize=64)
def _series(name: str) -> pd.DataFrame:
    return load_series(name)


@lru_cache(maxsize=1)
def _kariba_levels():
    return model.merged_level_daily()


@lru_cache(maxsize=1)
def _implied_gen():
    return model.implied_generation()


def _clip(z):
    return None if z is None or np.isnan(z) else float(np.clip(z, -Z_CAP, Z_CAP))


# ---------------------------------------------------------- indicators ----

def z_enso(asof) -> float:
    """Niño 3.4 anomaly vs the same week-of-year across all prior years."""
    df = _series("enso_nino_weekly")
    sub = df[df["date"] <= asof]
    if sub.empty:
        return None
    last = sub.iloc[-1]
    if (asof - last["date"]).days > STALE_DAYS:
        return None
    woy = last["date"].weekofyear
    hist = sub[
        (sub["date"].dt.isocalendar().week.astype(int).between(woy - 2, woy + 2))
        & (sub["date"] < last["date"] - pd.Timedelta(days=180))
    ]["nino34_anom"]
    if len(hist) < 20:
        return None
    return _clip((last["nino34_anom"] - hist.mean()) / hist.std())


def z_seas5_tilt(basins, asof) -> float:
    """Dry-tercile member share vs the 1/3 baseline, in sampling-error units."""
    zs = []
    for basin in basins:
        df = _series(f"seas5_{basin}")
        if df.empty or "climo_p33_ratio" not in df.columns:
            continue
        sub = df[df["date"] <= asof]
        if sub.empty:
            continue
        init = sub["date"].max()
        if (asof - init).days > STALE_DAYS:
            continue
        grp = sub[sub["date"] == init].dropna(subset=["climo_p33_ratio"])
        if grp.empty:
            continue
        dry = (grp["ratio"] < grp["climo_p33_ratio"].iloc[0]).mean()
        se = np.sqrt((1 / 3) * (2 / 3) / len(grp))  # ensemble sampling error
        zs.append((dry - 1 / 3) / se)
    return _clip(np.mean(zs)) if zs else None


def z_rain_verification(basin, asof) -> float:
    """Season-to-date cumulative vs prior seasons at the same day-of-season.

    Only defined Nov-Apr. Uses final CHIRPS plus prelim pentads past the
    final cutoff. Percentile mapped linearly: 10th pct dry -> +1.6.
    """
    if asof.month in (5, 6, 7, 8, 9, 10):
        return None
    start_year = asof.year if asof.month >= 11 else asof.year - 1
    s_start = pd.Timestamp(start_year, 11, 1)
    d = min((asof - s_start).days, 150)
    if d < 15:  # too early to say anything
        return None
    daily = _series(f"rain_{basin}_daily")
    sub = daily[daily["date"] <= asof]
    if sub.empty:
        return None
    cum = sub[(sub["date"] >= s_start)]["precip_mm"].sum()
    prelim = _series(f"rain_{basin}_prelim")
    if not prelim.empty:
        cutoff = sub["date"].max()
        p = prelim[
            (prelim["date"] > cutoff) & (prelim["date"] >= s_start)
            & (prelim["date"] <= asof)
        ]
        cum += p["precip_mm"].sum()
    hist = []
    for y in range(1982, start_year):
        h_start = pd.Timestamp(y, 11, 1)
        h = daily[(daily["date"] >= h_start)
                  & (daily["date"] <= h_start + pd.Timedelta(days=d))]
        if len(h) > d * 0.9:
            hist.append(h["precip_mm"].sum())
    if len(hist) < 10:
        return None
    pct = (np.array(hist) < cum).mean()
    return _clip((0.5 - pct) * 4)


def _monthly_level_z(df, asof, min_years=6) -> float:
    """Level vs same-calendar-month history (risk-signed: low level = +)."""
    if df is None or df.empty:
        return None
    if isinstance(df, pd.Series):
        s = df[df.index <= asof]
    else:
        d = df.dropna(subset=["level_m"])
        d = d[d["date"] <= asof]
        s = d.set_index("date")["level_m"]
    if s.empty or (asof - s.index[-1]).days > STALE_DAYS:
        return None
    monthly = s.resample("MS").mean().dropna()
    if len(monthly) < min_years * 6:
        return None
    cur_ts, cur = monthly.index[-1], monthly.iloc[-1]
    hist = monthly[(monthly.index.month == cur_ts.month)
                   & (monthly.index < cur_ts)]
    if len(hist) < min_years or hist.std() == 0:
        return None
    return _clip(-(cur - hist.mean()) / hist.std())


def z_storage(series_name, asof) -> float:
    return _monthly_level_z(_series(series_name), asof)


def z_storage_kariba(asof) -> float:
    return _monthly_level_z(_kariba_levels(), asof)


def z_storage_zambia(asof) -> float:
    """Kariba (0.6) + Kafue-system proxies (0.4): Barotse lead + ITT releases."""
    k = z_storage_kariba(asof)
    kafue = [
        z for z in (
            z_storage("altimetry_dahiti_barotse_floodplain_3241", asof),
            z_storage("altimetry_dahiti_itezhi_tezhi_tailwater_38838", asof),
        ) if z is not None
    ]
    if k is None and not kafue:
        return None
    if k is None:
        return _clip(np.mean(kafue))
    if not kafue:
        return k
    return _clip(0.6 * k + 0.4 * np.mean(kafue))


def z_power_margin(asof) -> float:
    """Implied Kariba MW (30d mean) vs same-month history (low = +risk)."""
    gen = _implied_gen()
    if gen.empty:
        return None
    sub = gen[gen["date"] <= asof]
    if sub.empty or (asof - sub["date"].max()).days > STALE_DAYS:
        return None
    s = sub.set_index("date")["implied_mw"].sort_index()
    cur = s[s.index > s.index[-1] - pd.Timedelta(days=30)].mean()
    monthly = s.resample("MS").mean().dropna()
    hist = monthly[(monthly.index.month == asof.month)
                   & (monthly.index < asof - pd.Timedelta(days=45))]
    if len(hist) < 5:  # thin same-month history (record starts 2019)
        hist = monthly[monthly.index < asof - pd.Timedelta(days=45)]
    if len(hist) < 6 or hist.std() == 0:
        return None
    return _clip(-(cur - hist.mean()) / hist.std())


def z_exports_zambia(asof) -> float:
    """Refined-Cu export momentum: 3m mean vs series mean (short history).

    Series only starts Jul 2025, so sigma is an assumed 8% until enough
    history accumulates to estimate it properly.
    """
    df = _series("copper_zambia_exports")
    if df.empty:
        return None
    sub = df.dropna(subset=["volume_kt"])
    sub = sub[sub["date"] <= asof]
    if len(sub) < 5 or (asof - sub["date"].max()).days > STALE_DAYS + 30:
        return None
    r = sub["volume_kt"].tail(3).mean() / sub["volume_kt"].mean() - 1
    return _clip(-r / 0.08)


def z_production_drc(asof) -> float:
    """DRC Cu production momentum: 3m/12m ratio vs its own history."""
    df = _series("copper_drc_production")
    if df.empty:
        return None
    sub = df.dropna(subset=["copper_t"])
    sub = sub[sub["date"] <= asof]
    # BCC publishes ~4-6 months behind; tolerate that
    if len(sub) < 18 or (asof - sub["date"].max()).days > 240:
        return None
    s = sub.set_index("date")["copper_t"]
    ratios = (s.rolling(3).mean() / s.rolling(12).mean()).dropna() - 1
    if len(ratios) < 6 or ratios.std() == 0:
        return None
    return _clip(-(ratios.iloc[-1] - ratios.mean()) / ratios.std())


def z_hydrology_drc(asof) -> float:
    zs = [
        z for z in (
            z_storage("altimetry_gwm_mweru", asof),
            z_storage("altimetry_gwm_tanganyika", asof),
        ) if z is not None
    ]
    return _clip(np.mean(zs)) if zs else None


# ------------------------------------------------------------ countries ----

# (indicator label, weight, callable). Weights = hydro share of generation x
# mining/export exposure, analyst judgment (see design note in git history).
COUNTRIES = {
    "Zambia": [
        ("ENSO", 0.15, z_enso),
        ("SEAS5 tilt", 0.15, lambda a: z_seas5_tilt(("kariba", "kafue"), a)),
        ("Rainfall", 0.20, lambda a: z_rain_verification("kariba", a)),
        ("Storage", 0.25, z_storage_zambia),
        ("Power margin", 0.15, z_power_margin),
        ("Cu exports", 0.10, z_exports_zambia),
    ],
    "Zimbabwe": [
        ("ENSO", 0.20, z_enso),
        ("SEAS5 tilt", 0.20, lambda a: z_seas5_tilt(("kariba",), a)),
        ("Rainfall", 0.20, lambda a: z_rain_verification("kariba", a)),
        ("Storage", 0.25, z_storage_kariba),
        ("Power margin", 0.15, z_power_margin),
    ],
    "DRC": [
        ("ENSO", 0.15, z_enso),
        # Kolwezi mining power is partly imported from Zambia: the DRC score
        # inherits Zambia's power margin through that channel.
        ("Power margin", 0.35, z_power_margin),
        ("Cu production", 0.35, z_production_drc),
        ("Hydrology", 0.15, z_hydrology_drc),
    ],
    "Mozambique": [
        ("ENSO", 0.20, z_enso),
        ("SEAS5 tilt", 0.20, lambda a: z_seas5_tilt(("kariba", "kafue"), a)),
        ("Rainfall", 0.20, lambda a: z_rain_verification("kariba", a)),
        # HCB's Eskom receipts hang off Cahora Bassa storage
        ("Storage", 0.40, lambda a: z_storage("altimetry_gwm_cahora_bassa", a)),
    ],
    "Malawi": [
        ("ENSO", 0.20, z_enso),
        ("SEAS5 tilt", 0.15, lambda a: z_seas5_tilt(("kariba", "kafue"), a)),
        ("Rainfall", 0.20, lambda a: z_rain_verification("kafue", a)),
        # Shire cascade = ~all Malawi generation, fed by Lake Malawi level
        ("Storage", 0.45, lambda a: z_storage("altimetry_gwm_malawi", a)),
    ],
}

BANDS = [(-1.25, "very low"), (-0.5, "low"), (0.5, "neutral"),
         (1.25, "elevated"), (np.inf, "high")]


def band(z):
    for cut, name in BANDS:
        if z < cut:
            return name
    return "high"


def compute(asof=None) -> dict:
    asof = pd.Timestamp(asof or datetime.now()).normalize()
    out = {}
    for country, spec in COUNTRIES.items():
        vals, used_w = {}, 0.0
        acc = 0.0
        for label, w, fn in spec:
            z = fn(asof)
            vals[label] = z
            if z is not None:
                acc += w * z
                used_w += w
        composite = acc / used_w if used_w > 0 else None
        out[country] = {
            "composite": None if composite is None else round(composite, 2),
            "band": band(composite) if composite is not None else "n/a",
            "coverage": round(used_w, 2),
            "indicators": {k: (None if v is None else round(v, 2))
                           for k, v in vals.items()},
        }
    return out


def backtest(start="2019-01-01", freq="MS") -> pd.DataFrame:
    """Monthly composite history. Same code path as compute()."""
    rows = []
    for asof in pd.date_range(start, datetime.now(), freq=freq):
        scores = compute(asof)
        for country, s in scores.items():
            rows.append({"date": asof, "country": country,
                         "composite": s["composite"],
                         "coverage": s["coverage"]})
    return pd.DataFrame(rows)


def snapshot():
    """Append today's scores to the risk_scores series (weekly cron)."""
    asof = pd.Timestamp(datetime.now()).normalize()
    scores = compute(asof)
    rows = [
        {"date": asof, "country": c, "composite": s["composite"],
         "coverage": s["coverage"],
         **{f"z_{k.lower().replace(' ', '_')}": v
            for k, v in s["indicators"].items()}}
        for c, s in scores.items()
    ]
    save_series(pd.DataFrame(rows), "risk_scores", key_cols=("date", "country"))
    return scores


if __name__ == "__main__":
    import json
    print(json.dumps(compute(), indent=1))

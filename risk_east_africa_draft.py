"""East Africa driver-sign map — DRAFT, NOT WIRED INTO risk.py.

Why this file exists: `risk.py:z_enso` is single-signed. It assumes warm
ENSO = dry = credit-negative, which is true everywhere in southern Africa and
false in half of East Africa. Dropping East African zones into the existing
composite without this would produce confidently wrong signals.

Three things the southern Africa version does not need:

1. SIGN VARIES BY SEASON, WITHIN THE SAME COUNTRY. El Nino suppresses the
   Ethiopian kiremt (Jun-Sep) and enhances the Horn's OND rains. Ethiopia
   therefore needs opposite-signed ENSO terms for meher and deyr.

2. THE OND DAMAGE FUNCTION IS NOT MONOTONIC. For the Kenyan ASAL a moderate
   warm anomaly is credit-POSITIVE (pasture recovery, smaller cereal import
   bill, less emergency spend) while an extreme one is credit-negative
   (2023: flooding, displacement, livestock disease). A linear signed z is
   the wrong functional form; `_wet_relief_flood_tail` handles it.

3. ENSO IS NOT THE DOMINANT OND DRIVER — the IOD is. Each season carries a
   list of (index, weight, shape) rather than a single hardcoded Nino 3.4
   term. The OND seasons weight the DMI at 0.6 against ENSO at 0.4.
   The DMI comes from `ingest/iod_oisst.py`, which computes it from OISST at
   a ~40 day lag. Do NOT point these at `iod_dmi`: that series is the PSL
   HadISST version, it runs ~100 days late, and risk.py STALE_DAYS = 75
   would drop it during Jul-Sep. If any driver series is missing or stale
   the term returns None and the weight-renormalisation in risk.py absorbs
   it. That is the intended degradation path, not a bug.

Signs and weights below are physical/analyst judgment, hardcoded and visible,
matching the convention in risk.py. They are NOT fitted.

Empirical support, 10 Aug 2026 (see ZONES_EAST_AFRICA.md):
  corr(JJAS rain, JJA ONI) over the eth_kiremt box = -0.64 across 45 years,
  2015 the driest year of 45 and 1987 the second. A bimodal-Rift control box
  scored -0.29 on the same test, so the signal is specific to the kiremt belt
  and not an artefact of the method.
"""
import numpy as np
import pandas as pd

Z_CAP = 3.0
STALE_DAYS = 75


# ------------------------------------------------------------- shapes ----

def _linear_dry_risk(z):
    """Warm index -> dry -> credit-negative. Same convention as risk.py."""
    return z


def _linear_wet_risk(z):
    """Warm index -> wet -> credit-negative (flood/waterlogging regimes)."""
    return -z


def _wet_relief_flood_tail(z, knee=1.5, relief=0.5, flood=1.0):
    """Non-monotonic: moderate wet helps, extreme wet hurts, dry hurts.

    z = -1.5 -> +0.75  La Nina / failed short rains: drought risk
    z =  0.0 ->  0.00  neutral
    z = +1.5 -> -0.75  best case: pasture recovery, lower import bill
    z = +3.0 -> +0.75  flood, displacement, livestock disease

    `knee` is the single most calibration-worthy parameter here — it sets
    where relief turns into flood damage. 1.5 sigma is a judgment call that
    treats 2023 Kenya as net-neutral (good harvest, damaging floods). Move it
    down if you think flood costs dominate sooner.
    """
    return -relief * min(z, knee) + flood * max(0.0, z - knee)


SHAPES = {
    "dry_risk": _linear_dry_risk,
    "wet_risk": _linear_wet_risk,
    "wet_relief_flood_tail": _wet_relief_flood_tail,
}


# --------------------------------------------------------- the sign map ----
# drivers: (index series, index column, weight, shape)
# signal_months: months when this term is live at all. Outside them the
#   season is either over (hand off to rainfall verification) or too far out
#   to say anything. Returning None is strictly better than contributing noise.
# lead_months: subset of signal_months BEFORE the rains start. Scaled down by
#   LEAD_SCALE because ENSO state in boreal spring sits on the wrong side of
#   the spring predictability barrier and is a much weaker guide than the
#   same anomaly read in July.

LEAD_SCALE = 0.6

ZONE_SEASONS = {
    "eth_kiremt": [
        {
            "season": "belg",
            "rain_months": (2, 3, 4, 5),
            "signal_months": (12, 1, 2, 3, 4, 5),
            "lead_months": (12, 1),
            "weight": 0.15,          # ~8-10% of cereal output
            "drivers": [("enso_nino_weekly", "nino34_anom", 1.0, "dry_risk")],
        },
        {
            "season": "kiremt",
            "rain_months": (6, 7, 8, 9),
            "signal_months": (4, 5, 6, 7, 8, 9),
            "lead_months": (4, 5),
            "weight": 1.00,          # ~90-95% of cereal output. The anchor.
            "drivers": [("enso_nino_weekly", "nino34_anom", 1.0, "dry_risk")],
        },
    ],
    "eth_southeast": [
        {
            "season": "gu",
            "rain_months": (3, 4, 5),
            "signal_months": (1, 2, 3, 4, 5),
            "lead_months": (1, 2),
            "weight": 0.35,
            "drivers": [("enso_nino_weekly", "nino34_anom", 1.0, "dry_risk")],
        },
        {
            "season": "deyr",
            "rain_months": (10, 11, 12),
            "signal_months": (7, 8, 9, 10, 11, 12),
            "lead_months": (7, 8),
            "weight": 0.35,
            # OPPOSITE SIGN to kiremt above, same sovereign.
            "drivers": [
                ("enso_nino_weekly", "nino34_anom", 0.4, "wet_relief_flood_tail"),
                ("iod_dmi_oisst", "dmi", 0.6, "wet_relief_flood_tail"),
            ],
        },
    ],
    "ken_rift_maize": [
        {
            "season": "long_rains",
            "rain_months": (3, 4, 5),
            "signal_months": (2, 3, 4, 5),
            "lead_months": (2,),
            # Deliberately small. The MAM/ENSO relationship is weak; the real
            # risk here is the secular drying of the long rains, which is a
            # trend, not an ENSO term. Do not let this dominate.
            "weight": 0.25,
            "drivers": [("enso_nino_weekly", "nino34_anom", 1.0, "dry_risk")],
        },
    ],
    "ken_asal": [
        {
            "season": "short_rains",
            "rain_months": (10, 11, 12),
            "signal_months": (7, 8, 9, 10, 11, 12),
            "lead_months": (7, 8),
            "weight": 1.00,
            "drivers": [
                ("enso_nino_weekly", "nino34_anom", 0.4, "wet_relief_flood_tail"),
                ("iod_dmi_oisst", "dmi", 0.6, "wet_relief_flood_tail"),
            ],
        },
        {
            "season": "long_rains",
            "rain_months": (3, 4, 5),
            "signal_months": (2, 3, 4, 5),
            "lead_months": (2,),
            "weight": 0.30,
            "drivers": [("enso_nino_weekly", "nino34_anom", 1.0, "dry_risk")],
        },
    ],
    "tza_south_highlands": [
        {
            "season": "msimu",
            "rain_months": (11, 12, 1, 2, 3, 4),
            "signal_months": (9, 10, 11, 12, 1, 2, 3, 4),
            "lead_months": (9, 10),
            "weight": 0.40,
            "drivers": [("enso_nino_weekly", "nino34_anom", 1.0, "dry_risk")],
        },
    ],
    # Perennial tree crop: no seasonal ENSO prior worth having. Dry-spell
    # stress from observed rainfall only. Intentionally empty.
    "ken_central_tea": [],
}


# ------------------------------------------------------------ machinery ----

def _clip(z):
    return None if z is None or np.isnan(z) else float(np.clip(z, -Z_CAP, Z_CAP))


def _index_z(load_series, name, col, asof):
    """Index anomaly vs the same week-of-year across prior years.

    Same normalisation as risk.py:z_enso, generalised to any driver index so
    the DMI drops in without a second implementation.
    """
    df = load_series(name)
    if df is None or df.empty or col not in df.columns:
        return None
    sub = df[df["date"] <= asof]
    if sub.empty:
        return None
    last = sub.iloc[-1]
    if (asof - last["date"]).days > STALE_DAYS:
        return None
    woy = int(pd.Timestamp(last["date"]).isocalendar().week)
    hist = sub[
        (sub["date"].dt.isocalendar().week.astype(int).between(woy - 2, woy + 2))
        & (sub["date"] < last["date"] - pd.Timedelta(days=180))
    ][col]
    if len(hist) < 20 or hist.std() == 0:
        return None
    return _clip((last[col] - hist.mean()) / hist.std())


def z_zone_driver(load_series, zone, asof):
    """Season-aware, sign-aware driver score for one zone. None if out of season.

    Returns a risk-signed z (positive = credit-negative), consistent with
    every other indicator in risk.py.
    """
    specs = ZONE_SEASONS.get(zone, [])
    month = asof.month
    parts, wts = [], []
    for spec in specs:
        if month not in spec["signal_months"]:
            continue
        scale = LEAD_SCALE if month in spec.get("lead_months", ()) else 1.0
        vals, vw = [], []
        for series, col, w, shape in spec["drivers"]:
            z = _index_z(load_series, series, col, asof)
            if z is None:
                continue                      # e.g. DMI not ingested yet
            vals.append(SHAPES[shape](z) * w)
            vw.append(w)
        if not vals:
            continue
        parts.append(sum(vals) / sum(vw))
        wts.append(spec["weight"] * scale)
    if not parts:
        return None
    return _clip(float(np.average(parts, weights=wts)))


# --------------------------------------------------------------- checks ----

SELF_TEST = [
    # (zone, month, nino34 z, expected sign of output, why)
    ("eth_kiremt", 7, +2.0, "+", "El Nino kiremt -> drought -> credit-negative"),
    ("eth_kiremt", 7, -2.0, "-", "La Nina kiremt -> wet -> credit-positive"),
    ("ken_asal", 11, +1.5, "-", "moderate warm OND -> relief"),
    ("ken_asal", 11, +3.0, "+", "extreme warm OND -> flood"),
    ("ken_asal", 11, -1.5, "+", "La Nina OND -> failed short rains"),
    ("eth_kiremt", 11, None, "None", "out of season -> no contribution"),
]

if __name__ == "__main__":
    print(__doc__)
    print("Shape check for _wet_relief_flood_tail:")
    for z in (-2, -1, 0, 1, 1.5, 2, 3):
        print(f"  z={z:+.1f} -> risk {_wet_relief_flood_tail(z):+.2f}")
    print("\nSign map covers:", ", ".join(ZONE_SEASONS))
    print("Seasons with a non-monotonic OND shape:", ", ".join(
        f"{zn}/{s['season']}" for zn, ss in ZONE_SEASONS.items() for s in ss
        if any(d[3] == "wet_relief_flood_tail" for d in s["drivers"])))

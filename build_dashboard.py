"""Render output/dashboard.html from the stored series.

Self-contained page (Chart.js from CDN); open directly in a browser.
"""
import json
from datetime import datetime

import pandas as pd

from config import KARIBA_MAX_OPERATING_M, KARIBA_MIN_OPERATING_M, OUTPUT
from storage import load_series, status

# El Nino analogue onset years to track 2026 against (weekly data era)
ANALOGUE_YEARS = [1982, 1997, 2015, 2023]
CURRENT_ONSET = 2026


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
    for name, label in [
        ("kariba_reservoir_zra", "ZRA daily (gauge)"),
        ("kariba_level_zra", None),  # folded into the same label below
    ]:
        df = load_series(name)
        if df.empty or "level_m" not in df.columns:
            continue
        pts = {
            str(r.date.date()): round(r.level_m, 2)
            for r in df.itertuples()
            if pd.notna(r.level_m)
        }
        key = label or "ZRA daily (gauge)"
        merged = {p["x"]: p["y"] for p in series.get(key, [])}
        merged.update(pts)
        series[key] = [{"x": k, "y": v} for k, v in sorted(merged.items())]
    return series


def _headline():
    cards = []
    nino = load_series("enso_nino_weekly")
    if not nino.empty:
        last = nino.iloc[-1]
        cards.append(
            {
                "label": "Niño 3.4 anomaly",
                "value": f"{last['nino34_anom']:+.1f}°C",
                "sub": f"week of {last['date'].date()}",
            }
        )
    oni = load_series("enso_oni")
    if not oni.empty:
        last = oni.iloc[-1]
        cards.append(
            {
                "label": f"ONI ({last['season']})",
                "value": f"{last['oni_anom']:+.2f}",
                "sub": "3-month running",
            }
        )
    zra = load_series("kariba_level_zra")
    if not zra.empty:
        cur = zra[zra["vintage"] == "current"].iloc[-1]
        prior = zra[
            (zra["vintage"] == "lastyear_backfill")
            & (zra["date"].dt.dayofyear == cur["date"].dayofyear)
        ]
        sub = f"{cur['pct_full']:.1f}% usable storage"
        if len(prior):
            sub += f" (vs {prior.iloc[-1]['pct_full']:.1f}% a year ago)"
        cards.append(
            {
                "label": f"Kariba level, {cur['date'].date()}",
                "value": f"{cur['level_m']:.2f} m",
                "sub": sub,
            }
        )
    res = load_series("kariba_reservoir_zra")
    if not res.empty and "turbine_discharge_m3s" in res.columns:
        td = res.dropna(subset=["turbine_discharge_m3s"])
        if len(td):
            last = td.iloc[-1]
            cards.append(
                {
                    "label": "Kariba turbine discharge",
                    "value": f"{last['turbine_discharge_m3s']:.0f} m³/s",
                    "sub": str(last["date"].date()),
                }
            )
    return cards


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>El Niño → southern Africa hydro monitor</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<script src="https://cdn.jsdelivr.net/npm/chartjs-adapter-date-fns@3"></script>
<style>
 body {{ font-family: -apple-system, Helvetica, sans-serif; margin: 2rem auto;
        max-width: 1100px; color: #1a1a1a; }}
 h1 {{ font-size: 1.5rem; }} h2 {{ font-size: 1.1rem; margin-top: 2.5rem; }}
 .cards {{ display: flex; gap: 1rem; flex-wrap: wrap; }}
 .card {{ border: 1px solid #ddd; border-radius: 8px; padding: .8rem 1.2rem;
         min-width: 200px; }}
 .card .v {{ font-size: 1.6rem; font-weight: 600; }}
 .card .l {{ color: #666; font-size: .8rem; }} .card .s {{ color: #666;
         font-size: .8rem; margin-top: .2rem; }}
 canvas {{ max-height: 380px; }}
 table {{ border-collapse: collapse; font-size: .85rem; }}
 td, th {{ border: 1px solid #ddd; padding: .35rem .7rem; text-align: left; }}
 .meta {{ color: #888; font-size: .75rem; margin-top: 3rem; }}
</style>
</head>
<body>
<h1>El Niño → southern Africa hydropower monitor</h1>
<div class="cards">{cards}</div>

<h2>Niño 3.4 weekly anomaly — 2026 vs El Niño analogue years</h2>
<p style="color:#666;font-size:.85rem">Weeks since 1 Jan of onset year. The
southern Africa rainy season at risk is Nov(onset)–Mar(onset+1), weeks ~44–65.</p>
<canvas id="enso"></canvas>

<h2>Lake Kariba water level</h2>
<p style="color:#666;font-size:.85rem">Operating band {kmin}–{kmax} m
(usable storage 0–100%).</p>
<canvas id="kariba"></canvas>

<h2>Data status</h2>
{status_table}
<p class="meta">Generated {stamp} · sources: NOAA CPC, Zambezi River Authority,
NASA GSFC Global Water Monitor, DAHITI (DGFI-TUM)</p>
<script>
const ensoData = {enso_json};
const karibaData = {kariba_json};
const palette = ['#999','#c58','#58a','#a85','#d33'];
if (ensoData) {{
  const years = Object.keys(ensoData);
  new Chart(document.getElementById('enso'), {{
    type: 'line',
    data: {{ datasets: years.map((y, i) => ({{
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
const kSets = Object.entries(karibaData).map(([label, pts], i) => ({{
  label, data: pts.map(p => ({{x: p.x, y: p.y}})),
  borderColor: label.includes('ZRA') ? '#d33' : '#58a',
  borderWidth: label.includes('ZRA') ? 2.5 : 1.2, pointRadius: 0, tension: .1
}}));
if (kSets.length) {{
  new Chart(document.getElementById('kariba'), {{
    type: 'line',
    data: {{ datasets: kSets }},
    options: {{ scales: {{
      x: {{ type: 'timeseries', ticks: {{ maxTicksLimit: 12 }} }},
      y: {{ title: {{ display: true, text: 'level (m asl)' }} }}
    }} }}
  }});
}}
</script>
</body>
</html>
"""


def build():
    cards = "".join(
        f'<div class="card"><div class="l">{c["label"]}</div>'
        f'<div class="v">{c["value"]}</div><div class="s">{c["sub"]}</div></div>'
        for c in _headline()
    )
    st = status()
    status_table = st.to_html(index=False) if not st.empty else "<p>No data yet.</p>"
    html = TEMPLATE.format(
        cards=cards,
        enso_json=json.dumps(_enso_tracker()),
        kariba_json=json.dumps(_kariba_series()),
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

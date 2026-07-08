"""Zambia electricity generation from ERB Energy Sector Reports.

The Energy Regulation Board's annual reports (esr{YYYY}.pdf, 2015-) carry
text-extractable tables of electricity generated (GWh) nationally and per
station, each reporting the current and prior year — successive reports
overlap, which cross-validates. Annual only, ~6-month publication lag; the
value is (a) an authoritative Zambia generation series through the crisis
years, (b) station-level validation of the implied-MW model (Kariba North
Bank + KNBE = the Zambian half of Kariba), (c) load-shedding severity from
the narrative.

Station rows are matched by name pattern; totals by the largest 'Grand
Total' pair in each report (national total exceeds all sub-tables), with a
prose fallback for pre-2023 vintages.

Data quality: zambia_generation_annual is clean (report overlaps
cross-validate). zambia_generation_stations is VALIDATION-GRADE only —
the Kariba columns check out against the printed tables, but ITT/KGL
values drift across report layouts; don't analyse those without checking
the source PDF.
"""
import re
from datetime import datetime

import pandas as pd
import requests

from config import DATA, USER_AGENT
from storage import load_series, save_series

URL_TPLS = [
    "https://www.erb.org.zm/wp-content/uploads/files/esr{year}.pdf",
    "https://www.erb.org.zm/wp-content/uploads/esr/esr{year}.pdf",
]
CACHE = DATA / "cache" / "erb"
FIRST_YEAR = 2015
_TITLE_YEAR_RE = re.compile(r"Energy\s+Sector\s+Report\s+(20\d{2})", re.I)
# national generation is 10-16 TWh; bounds reject the financial tables'
# 'Grand Total' rows (kwacha millions) that otherwise dominate a max()
GWH_LO, GWH_HI = 5000, 30000

_ROW_RE = re.compile(
    r"^([A-Za-z][A-Za-z’'` \-\(\)/\.]+?)\s+([\d,]+\.\d{1,2})\s+([\d,]+\.\d{1,2})",
    re.M,
)
_TOTAL_RE = re.compile(r"Grand\s+Total\s+([\d,]+\.\d{1,2})\s+([\d,]+\.\d{1,2})")
_SHED_RE = re.compile(r"load[- ]shedding\s+of\s+up\s+to\s+(\d{1,2})\s+hours", re.I)
# older reports state the national total in prose, not a table
_PROSE_RE = re.compile(
    r"from\s+([\d,]+(?:\.\d+)?)\s*GWh\s+in\s+(20\d{2})\s+to\s+"
    r"([\d,]+(?:\.\d+)?)\s*GWh\s+in\s+(20\d{2})")

# station-name fragments worth keeping (hydro majors + Kariba pieces).
# ORDER MATTERS: longest/most specific first — "kariba north" would
# otherwise swallow "Kariba North Bank Extension".
STATIONS = {
    "kariba north bank extension": "kariba_north_ext",
    "knbe": "kariba_north_ext",
    "kariba north": "kariba_north",
    "kafue gorge lower": "kafue_gorge_lower",
    "kgl": "kafue_gorge_lower",
    "kafue gorge": "kafue_gorge_upper",
    "victoria falls": "victoria_falls",
    "itezhi": "itezhi_tezhi",
    "itpc": "itezhi_tezhi",
}


def _num(s):
    return float(s.replace(",", ""))


def _station_id(name: str):
    low = name.lower().strip()
    for frag, sid in STATIONS.items():
        if frag in low:
            return sid
    return None


def _download(year):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"esr{year}.pdf"
    if path.exists():
        if path.read_bytes()[:5] == b"%PDF-":
            return path
        path.unlink()  # cached HTML error page
    for tpl in URL_TPLS:
        resp = requests.get(tpl.format(year=year),
                            headers={"User-Agent": USER_AGENT}, timeout=300)
        if resp.ok and resp.content[:5] == b"%PDF-":
            path.write_bytes(resp.content)
            return path
    return None


def parse_report(path, report_year):
    """-> (report_year, national {year: gwh}, stations [...], shed_hours).

    The report year is re-derived from the title inside the PDF — the 2025
    report is published as esr2026.pdf, so filenames lie.
    """
    from pypdf import PdfReader

    reader = PdfReader(path)
    text = "\n".join((p.extract_text() or "") for p in reader.pages)

    title_years = _TITLE_YEAR_RE.findall(text)
    if title_years:
        report_year = int(max(set(title_years), key=title_years.count))

    national = {}
    totals = [
        (a, b) for a, b in
        ((_num(a), _num(b)) for a, b in _TOTAL_RE.findall(text))
        if GWH_LO <= a <= GWH_HI and GWH_LO <= b <= GWH_HI
    ]
    if totals:
        prior, current = max(totals, key=lambda t: t[1])
        national = {report_year - 1: prior, report_year: current}
    else:
        # prose fallback: first plausible "from X GWh in YYYY to Y GWh in
        # YYYY" after the national-generation heading
        i = text.upper().find("NATIONAL ELECTRICITY GENERATION")
        for m in _PROSE_RE.finditer(text[max(i, 0):]):
            a, ya, b, yb = _num(m[1]), int(m[2]), _num(m[3]), int(m[4])
            if GWH_LO <= a <= GWH_HI and GWH_LO <= b <= GWH_HI:
                national = {ya: a, yb: b}
                break

    stations = []
    for name, a, b in _ROW_RE.findall(text):
        sid = _station_id(name)
        if sid is None:
            continue
        va, vb = _num(a), _num(b)
        if not (5 <= vb <= 8000 and 5 <= va <= 8000):  # GWh plausibility
            continue
        stations.append({"year": report_year - 1, "station": sid, "gwh": va,
                         "report": report_year})
        stations.append({"year": report_year, "station": sid, "gwh": vb,
                         "report": report_year})

    shed = _SHED_RE.search(text)
    return report_year, national, stations, int(shed[1]) if shed else None


def run():
    existing = load_series("zambia_generation_annual")
    have = (set(existing["date"].dt.year) if not existing.empty else set())
    out = {}
    nat_by_report, station_rows, shed_by_year = {}, [], {}
    this_year = datetime.now().year
    for year in range(FIRST_YEAR, this_year + 1):
        if year in have:
            out[year] = "already ingested"
            continue
        try:
            path = _download(year)
        except Exception as exc:
            out[year] = f"download failed: {str(exc)[:60]}"
            continue
        if path is None:
            continue  # not published (yet)
        try:
            ry, national, stations, shed = parse_report(path, year)
        except Exception as exc:
            out[year] = f"parse failed: {str(exc)[:60]}"
            continue
        nat_by_report[ry] = national
        # station tables verified for 2023+ layouts only; older vintages
        # match spurious rows (e.g. capacity MW columns)
        if ry >= 2023:
            station_rows.extend(stations)
        if shed:
            shed_by_year[ry] = shed
        out[ry] = (f"national {national.get(ry, float('nan')):,.0f} GWh, "
                   f"{len(stations)//2} stations"
                   + (f", load shedding up to {shed}h" if shed else ""))

    # same-year report is authoritative for that year's figure
    merged = {}
    for ry in sorted(nat_by_report):
        for y, v in nat_by_report[ry].items():
            if y not in merged or ry == y:
                merged[y] = v
    if merged:
        df = pd.DataFrame(
            [{"date": datetime(y, 1, 1), "generation_gwh": v,
              "loadshed_max_hours": shed_by_year.get(y)}
             for y, v in sorted(merged.items())]
        )
        save_series(df, "zambia_generation_annual")
    if station_rows:
        sdf = pd.DataFrame(station_rows)
        sdf["date"] = pd.to_datetime(sdf["year"].astype(str) + "-01-01")
        # same-year report is authoritative where reports overlap
        sdf["prio"] = (sdf["report"] == sdf["year"]).astype(int)
        sdf = (sdf.sort_values(["prio", "report"])
               .drop_duplicates(subset=["date", "station"], keep="last")
               [["date", "station", "gwh"]])
        save_series(sdf, "zambia_generation_stations",
                    key_cols=("date", "station"))
    return out


if __name__ == "__main__":
    for k, v in sorted(run().items()):
        print(k, "->", v)

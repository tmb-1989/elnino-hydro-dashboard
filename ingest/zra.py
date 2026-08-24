"""Zambezi River Authority: Lake Kariba levels.

Two pages, both scraped:
  /hydrology/lake-levels           daily level + usable storage %, trailing
                                   ~2 weeks, with a same-day-last-year column
  /hydrology/kariba-reservoir-data current month, daily, for the current and
                                   two prior years; current year adds live
                                   storage (BCM) and turbine discharge (m3/s)

Neither page exposes an archive, so history accrues by running this weekly
(each run also harvests the prior-year comparison columns as backfill).
"""
import re
from datetime import datetime, timedelta
from difflib import get_close_matches

import pandas as pd
import requests
from bs4 import BeautifulSoup

from config import USER_AGENT
from storage import save_series, snapshot_raw

LEVELS_URL = "https://www.zambezira.org/hydrology/lake-levels"
RESERVOIR_URL = "https://www.zambezira.org/hydrology/kariba-reservoir-data"


def _get(url):
    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    return resp


def _num(text):
    text = text.strip().replace("%", "").replace(",", "")
    if not text or text in {"-", "n/a", "N/A"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def fetch_lake_levels(today=None) -> pd.DataFrame:
    """Parse the weekly levels table: Day | This Year | %Full | Last Year | %Full."""
    today = today or datetime.now()
    resp = _get(LEVELS_URL)
    snapshot_raw(resp.content, "zra_lake_levels", "html")
    soup = BeautifulSoup(resp.text, "html.parser")
    table = soup.find("table")
    if table is None:
        raise ValueError("ZRA lake-levels page: no table found (layout change?)")
    rows = []
    for tr in table.find_all("tr"):
        cells = [c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
        if len(cells) < 5 or cells[0] == "Day":
            continue
        # Day like "23-Jun"; the table shows the trailing two weeks, so the
        # date belongs to the current year unless that lands in the future
        # (a December row read in January), in which case roll back a year.
        try:
            day = datetime.strptime(f"{cells[0]}-{today.year}", "%d-%b-%Y")
        except ValueError:
            continue
        if day > today + timedelta(days=3):
            day = day.replace(year=day.year - 1)
        level, pct = _num(cells[1]), _num(cells[2])
        if level is not None:
            rows.append(
                {"date": day, "level_m": level, "pct_full": pct, "vintage": "current"}
            )
        ly_level, ly_pct = _num(cells[3]), _num(cells[4])
        if ly_level is not None:
            try:
                ly_day = day.replace(year=day.year - 1)
            except ValueError:  # Feb 29
                continue
            rows.append(
                {
                    "date": ly_day,
                    "level_m": ly_level,
                    "pct_full": ly_pct,
                    "vintage": "lastyear_backfill",
                }
            )
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError("ZRA lake-levels page: table parsed to zero rows")
    return save_series(df, "kariba_level_zra")


def _field_for(name: str):
    """Map a subheader label to a tidy field name (tolerant of old layouts)."""
    if "turbine" in name:
        return "turbine_discharge_m3s"
    if "storage" in name:
        return "live_storage_bcm"
    if "percent" in name or name == "%full":
        return "pct_full"
    if name.startswith("lake") or "level" in name:
        return "level_m"
    return None


_MONTHS = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]


def _parse_month_header(label: str):
    """Parse a 'August 2026' month-group header to a month-start datetime.

    ZRA hand-edits these headers each month and typos are routine (e.g.
    'Aiugust 2026' in Aug 2026), so match the month name fuzzily rather than
    by strptime and pull the year out with a regex.
    """
    year = re.search(r"\b(19|20)\d{2}\b", label)
    word = re.search(r"[A-Za-z]+", label)
    if not year or not word:
        return None
    name = word.group(0).lower()
    match = [m for m in _MONTHS if m.startswith(name[:3]) and len(name) >= 3]
    if not match:
        match = get_close_matches(name, _MONTHS, n=1, cutoff=0.6)
    if not match:
        return None
    return datetime(int(year.group(0)), _MONTHS.index(match[0]) + 1, 1)


def parse_reservoir_html(html: str) -> pd.DataFrame:
    """Parse the reservoir-data table (current month x 3 years) to a wide frame.

    Header row 0 carries month-year labels with colspans, e.g.
    Day | July 2024 (2 cols) | July 2025 (2 cols) | July 2026 (4 cols);
    a subheader row names the columns within each year group.
    """
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table")
    if table is None:
        raise ValueError("ZRA reservoir-data page: no table found")
    trs = table.find_all("tr")

    header = trs[0].find_all(["td", "th"])
    groups = []  # (month_start: datetime, n_cols)
    for cell in header[1:]:
        label = cell.get_text(strip=True)
        span = int(cell.get("colspan", 1))
        month_start = _parse_month_header(label)
        if month_start is None:
            raise ValueError(f"ZRA reservoir-data: unparseable month header {label!r}")
        groups.append((month_start, span))

    sub = [c.get_text(strip=True).lower() for c in trs[1].find_all(["td", "th"])]
    if sub and sub[0] == "day":  # some layouts repeat the Day column here
        sub = sub[1:]
    col_names, i = [], 0
    for month_start, span in groups:
        names = sub[i : i + span]
        i += span
        col_names.append((month_start, names))

    rows = []
    for tr in trs[2:]:
        cells = [c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
        if not cells or not cells[0].isdigit():
            continue
        day_no = int(cells[0])
        j = 1
        for month_start, names in col_names:
            for name in names:
                val = _num(cells[j]) if j < len(cells) else None
                j += 1
                if val is None:
                    continue
                try:
                    date = month_start.replace(day=day_no)
                except ValueError:
                    continue
                field = _field_for(name)
                if field:
                    rows.append({"date": date, "field": field, "value": val})
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError("ZRA reservoir-data page: table parsed to zero rows")
    wide = df.pivot_table(index="date", columns="field", values="value").reset_index()
    wide.columns.name = None
    # Plausibility guards: the ZRA tables contain occasional transcription
    # typos (e.g. 467.47 for 476.47 on 2024-09-30). Null, don't guess.
    bounds = {
        "level_m": (470, 492),
        "pct_full": (0, 100),
        "live_storage_bcm": (0, 70),
        "turbine_discharge_m3s": (0, 3000),
    }
    for col, (lo, hi) in bounds.items():
        if col in wide.columns:
            wide.loc[(wide[col] < lo) | (wide[col] > hi), col] = None
    return wide


def fetch_reservoir_data(today=None) -> pd.DataFrame:
    resp = _get(RESERVOIR_URL)
    snapshot_raw(resp.content, "zra_reservoir_data", "html")
    wide = parse_reservoir_html(resp.text)
    return save_series(wide, "kariba_reservoir_zra")


def run():
    levels = fetch_lake_levels()
    reservoir = fetch_reservoir_data()
    latest = levels[levels["vintage"] == "current"].iloc[-1]
    out = {
        "levels_rows": len(levels),
        "reservoir_rows": len(reservoir),
        "latest_date": str(latest["date"].date()),
        "latest_level_m": latest["level_m"],
        "latest_pct_full": latest["pct_full"],
    }
    if "turbine_discharge_m3s" in reservoir.columns:
        td = reservoir.dropna(subset=["turbine_discharge_m3s"])
        if len(td):
            out["latest_turbine_m3s"] = td.iloc[-1]["turbine_discharge_m3s"]
    return out


if __name__ == "__main__":
    print(run())

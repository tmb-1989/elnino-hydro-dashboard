"""Upper Zambezi gauge flows from the ZRA river-flows page.

Three stations — Chavuma, Ngonye, Victoria Falls — daily flows for the
trailing ~2 weeks, with a prior-hydrological-year comparison column that
doubles as backfill. Chavuma is the classic Kariba inflow lead indicator
(~2-3 months ahead of lake response). History accrues per weekly run.

Column headers carry ZRA hydrological-year labels like "Flow (m3/s)(2025/26)"
(Oct-Sep), so calendar years are inferred exactly: Oct-Dec -> first year,
Jan-Sep -> second.
"""
import re
from datetime import datetime

import pandas as pd
import requests
from bs4 import BeautifulSoup

from config import USER_AGENT
from storage import save_series, snapshot_raw

URL = "https://www.zambezira.org/hydrology/river-flows"

_HY_RE = re.compile(r"\((\d{4})/(\d{2})\)")

STATION_IDS = {
    "chavuma": "chavuma",
    "ngonye": "ngonye",
    "victoria": "victoria_falls",
}


def _num(text):
    text = text.strip().replace(",", "")
    try:
        return float(text)
    except ValueError:
        return None


def _col_year(hy_first: int, month: int) -> int:
    """Calendar year for a month within hydrological year hy_first/hy_first+1."""
    return hy_first if month >= 10 else hy_first + 1


def fetch() -> dict:
    resp = requests.get(URL, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    snapshot_raw(resp.content, "zra_river_flows", "html")
    soup = BeautifulSoup(resp.text, "html.parser")

    out = {}
    # station heading (h2) is followed by its table
    for h2 in soup.find_all("h2"):
        name = h2.get_text(strip=True).lower()
        station = next(
            (sid for key, sid in STATION_IDS.items() if key in name), None
        )
        if station is None:
            continue
        table = h2.find_next("table")
        if table is None:
            continue
        trs = table.find_all("tr")
        header = [c.get_text(strip=True) for c in trs[0].find_all(["th", "td"])]
        col_hy = []
        for cell in header[1:]:
            m = _HY_RE.search(cell)
            col_hy.append(int(m[1]) if m else None)
        rows = []
        for tr in trs[1:]:
            cells = [c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
            if len(cells) < 2:
                continue
            try:
                day, mon = cells[0].split("-")
                month = datetime.strptime(mon, "%b").month
            except ValueError:
                continue
            for j, hy in enumerate(col_hy):
                if hy is None or j + 1 >= len(cells):
                    continue
                flow = _num(cells[j + 1])
                if flow is None:
                    continue
                try:
                    date = datetime(_col_year(hy, month), month, int(day))
                except ValueError:
                    continue
                rows.append({"date": date, "flow_m3s": flow})
        if rows:
            out[station] = pd.DataFrame(rows)
    if not out:
        raise ValueError("ZRA river-flows: no station tables parsed")
    return out


def run():
    frames = fetch()
    out = {}
    for station, df in frames.items():
        saved = save_series(df, f"river_flow_{station}")
        last = saved.iloc[-1]
        out[station] = (f"{len(saved)} days, latest {last['date'].date()} "
                        f"= {last['flow_m3s']:.0f} m3/s")
    return out


if __name__ == "__main__":
    print(run())

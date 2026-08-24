"""Zimbabwe-side Kariba generation from the ZPC homepage widget.

zpc.co.zw carries a server-rendered Elementor "generation statistics" widget:
one icon-box title per station (Kariba, Hwange Power Station, Hwange
Expansion) each followed by a heading like "538MW". It is a point-in-time
snapshot with no history and no stated update cadence, so each scrape saves
one dated observation and the series builds forward from Aug 2026.

Why: ZRA's turbine discharge is both banks combined and hides which utility
is spending the buffer (ZESCO overran its 2025 allocation by ~4.7 BCM; ZPC
did not). Kariba South MW converts to an implied discharge share via the
same head/efficiency constants as model.implied_generation, letting the
dashboard split ZESCO vs ZPC draw once enough observations accumulate.
"""
import re
from datetime import datetime, timezone

import pandas as pd
import requests
from bs4 import BeautifulSoup

from config import USER_AGENT
from model import KARIBA_EFF, KARIBA_TAILWATER_M
from storage import load_series, save_series, snapshot_raw

URL = "https://www.zpc.co.zw/"

STATIONS = {
    "kariba": "kariba_south_mw",
    "hwange power station": "hwange_mw",
    "hwange expansion": "hwange_expansion_mw",
}

_MW_RE = re.compile(r"^\s*([\d,]+)\s*MW\s*$", re.I)


def parse(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for title in soup.select(".elementor-icon-box-title"):
        name = title.get_text(strip=True).lower()
        col = STATIONS.get(name)
        if not col:
            continue
        # the MW figure is the next heading widget after the icon-box
        for h in title.find_all_next(class_="elementor-heading-title"):
            m = _MW_RE.match(h.get_text(strip=True))
            if m:
                out[col] = float(m[1].replace(",", ""))
                break
    return out


def _implied_discharge(mw):
    """Kariba South MW -> m3/s at the current lake head (model constants)."""
    lvl = load_series("kariba_reservoir_zra")
    if lvl.empty:
        return None
    lvl = lvl.dropna(subset=["level_m"])
    head = lvl.iloc[-1]["level_m"] - KARIBA_TAILWATER_M
    if head <= 0:
        return None
    return round(mw * 1000.0 / (9.81 * head * KARIBA_EFF), 0)


def run():
    resp = requests.get(URL, headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    snapshot_raw(resp.content, "zpc_homepage", "html")
    vals = parse(resp.text)
    if "kariba_south_mw" not in vals:
        raise ValueError("ZPC: Kariba figure not found — widget layout changed?")
    row = {"date": pd.Timestamp(datetime.now(timezone.utc).date()), **vals}
    q = _implied_discharge(vals["kariba_south_mw"])
    if q is not None:
        row["kariba_south_implied_m3s"] = q
    saved = save_series(pd.DataFrame([row]), "zpc_generation_zw")
    return {
        "obs": len(saved),
        "kariba_south_mw": vals["kariba_south_mw"],
        "implied_m3s": q,
        "hwange_total_mw": (vals.get("hwange_mw", 0)
                            + vals.get("hwange_expansion_mw", 0)) or None,
    }


if __name__ == "__main__":
    print(run())

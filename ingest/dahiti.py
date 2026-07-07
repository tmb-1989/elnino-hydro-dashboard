"""DAHITI (DGFI-TUM) satellite-altimetry water levels.

Requires a free API key: register at https://dahiti.dgfi.tum.de/en/, then put
DAHITI_API_KEY=<key> in the environment or in a `.env` file at the repo root.

API: https://dahiti.dgfi.tum.de/en/api/doc/
"""
import json

import pandas as pd
import requests

from config import SERIES, USER_AGENT, WATCHLIST, dahiti_api_key
from storage import save_series

BASE = "https://dahiti.dgfi.tum.de/api/v2"

# v2 API takes TLD country codes; cd = DR Congo
COUNTRIES = ["zm", "zw", "mz", "mw", "cd", "tz"]

# Curated virtual stations (from coverage_audit + coordinate checks, Jul 2026).
# Name-matching is unreliable: e.g. "Kafue, River" has 25+ stations and
# "Mweru Mantipa" is a different lake. dahiti_id -> series name suffix.
STATIONS = {
    "kariba": [31],
    "cahora_bassa": [209],
    "mweru": [217],
    "malawi": [23],
    "tanganyika": [25],
    # No station on the Itezhi-Tezhi reservoir surface (candidates read
    # ~985m = tailwater below the dam vs reservoir band 1006-1031m).
    # 38838 is dense (2008-, multi-mission) just below the dam: a proxy for
    # ITT releases into the Kafue cascade, not for storage.
    "itezhi_tezhi_tailwater": [38838],
    # Upper Zambezi flood signal; leads Kariba inflows by weeks-months.
    # (5174/5175 dropped: dead missions, series end 2016 and 2010.)
    "barotse_floodplain": [3241],
}


class MissingKey(RuntimeError):
    pass


def _post(endpoint: str, **params):
    key = dahiti_api_key()
    if not key:
        raise MissingKey(
            "No DAHITI_API_KEY set. Register (free) at https://dahiti.dgfi.tum.de/en/ "
            "and add DAHITI_API_KEY=<key> to .env"
        )
    resp = requests.post(
        f"{BASE}/{endpoint}/",
        data={"api_key": key, **params},
        headers={"User-Agent": USER_AGENT},
        timeout=120,
    )
    resp.raise_for_status()
    try:
        payload = resp.json()
    except json.JSONDecodeError:
        raise RuntimeError(
            f"DAHITI {endpoint}: non-JSON response (bad API key?): "
            f"{resp.text[:200]!r}"
        )
    if isinstance(payload, dict) and payload.get("code") not in (None, 200):
        raise RuntimeError(f"DAHITI {endpoint}: {payload.get('message')}")
    return payload


def list_targets(**filters) -> pd.DataFrame:
    data = _post("list-targets", **filters)
    return pd.DataFrame(data.get("data", data) if isinstance(data, dict) else data)


def water_level(dahiti_id) -> pd.DataFrame:
    data = _post("download-water-level", dahiti_id=dahiti_id, format="json")
    payload = data.get("data", data) if isinstance(data, dict) else data
    df = pd.DataFrame(payload)
    df = df.rename(
        columns={
            "datetime": "date",
            "wse": "level_m",        # water surface elevation (v2)
            "wse_u": "error_m",
            "water_level": "level_m",  # older field name, just in case
        }
    )
    df["date"] = pd.to_datetime(df["date"])
    return df[["date", "level_m"] + (["error_m"] if "error_m" in df.columns else [])]


def coverage_audit() -> pd.DataFrame:
    """Which watchlist water bodies does DAHITI cover, and how fresh?"""
    if not dahiti_api_key():
        raise MissingKey(
            "No DAHITI_API_KEY set. Register (free) at https://dahiti.dgfi.tum.de/en/ "
            "and add DAHITI_API_KEY=<key> to .env"
        )
    frames = []
    for country in COUNTRIES:
        try:
            frames.append(list_targets(country=country))
        except Exception as exc:  # keep going; report per-country failures
            print(f"  list-targets({country}) failed: {exc}")
    if not frames:
        return pd.DataFrame()
    targets = pd.concat(frames, ignore_index=True).drop_duplicates(
        subset=["dahiti_id"]
    )
    matches = []
    for item in WATCHLIST:
        hits = targets[
            targets["target_name"]
            .str.lower()
            .str.contains("|".join(item["dahiti_names"]), na=False)
        ]
        for _, hit in hits.iterrows():
            matches.append({"watchlist_id": item["id"], **hit.to_dict()})
    audit = pd.DataFrame(matches)
    audit.to_csv(SERIES.parent / "dahiti_coverage_audit.csv", index=False)
    return audit


def run():
    out = {}
    for wid, ids in STATIONS.items():
        for did in ids:
            name = f"altimetry_dahiti_{wid}_{did}"
            try:
                df = water_level(did)
            except Exception as exc:
                out[name] = f"FAILED: {exc}"
                continue
            saved = save_series(df, name)
            last = saved.iloc[-1]
            out[name] = (
                f"{len(saved)} rows, last {last['date'].date()} = {last['level_m']:.2f}m"
            )
    return out


if __name__ == "__main__":
    print(run())

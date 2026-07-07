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

BASE = "https://dahiti.dgfi.tum.de/api/v1"

COUNTRIES = ["Zambia", "Zimbabwe", "Mozambique", "Malawi", "Congo", "Tanzania"]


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
        return resp.json()
    except json.JSONDecodeError:
        raise RuntimeError(
            f"DAHITI {endpoint}: non-JSON response (bad API key?): "
            f"{resp.text[:200]!r}"
        )


def list_targets(**filters) -> pd.DataFrame:
    data = _post("list-targets", **filters)
    return pd.DataFrame(data.get("data", data) if isinstance(data, dict) else data)


def water_level(dahiti_id) -> pd.DataFrame:
    data = _post("download-water-level", dahiti_id=dahiti_id, format="json")
    payload = data.get("data", data) if isinstance(data, dict) else data
    df = pd.DataFrame(payload)
    df = df.rename(columns={"datetime": "date", "water_level": "level_m"})
    df["date"] = pd.to_datetime(df["date"])
    return df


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
    audit = coverage_audit()
    if audit.empty:
        return {"status": "no matches / no key"}
    pulled = []
    for _, row in audit.iterrows():
        df = water_level(row["dahiti_id"])
        name = f"altimetry_dahiti_{row['watchlist_id']}_{row['dahiti_id']}"
        save_series(df, name)
        pulled.append({"series": name, "rows": len(df), "last": str(df["date"].max())})
    return {"targets_matched": len(audit), "pulled": pulled}


if __name__ == "__main__":
    print(run())

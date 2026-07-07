"""Project configuration: paths, API keys, and the water-body watchlist."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RAW = DATA / "raw"          # timestamped source snapshots (provenance)
SERIES = DATA / "series"    # tidy parquet time series
OUTPUT = ROOT / "output"

for _p in (RAW, SERIES, OUTPUT):
    _p.mkdir(parents=True, exist_ok=True)

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


def dahiti_api_key():
    """DAHITI key from env var or a `.env` line `DAHITI_API_KEY=...`.

    Free registration: https://dahiti.dgfi.tum.de/en/ -> signup, key shown
    under your profile. Without it the DAHITI ingestor is skipped.
    """
    key = os.environ.get("DAHITI_API_KEY")
    if key:
        return key.strip()
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("DAHITI_API_KEY="):
                return line.split("=", 1)[1].strip()
    return None


# Water bodies that matter for the southern Africa hydro -> mining chain.
# `gwm_names` are candidate name fragments in the NASA Global Water Monitor
# archive (matched case-insensitively); `dahiti_names` likewise for DAHITI.
WATCHLIST = [
    {
        "id": "kariba",
        "label": "Lake Kariba",
        "countries": "Zambia/Zimbabwe",
        "why": "Kariba North 1,080MW + South 1,050MW; ZRA allocation",
        "gwm_names": ["kariba"],
        "dahiti_names": ["kariba"],
    },
    {
        "id": "itezhi_tezhi",
        "label": "Itezhi-Tezhi",
        "countries": "Zambia",
        "why": "Regulates Kafue cascade (Kafue Gorge Upper 990MW + Lower 750MW)",
        "gwm_names": ["itezhi", "tezhi"],
        "dahiti_names": ["itezhi", "tezhi"],
    },
    {
        "id": "cahora_bassa",
        "label": "Cahora Bassa",
        "countries": "Mozambique",
        "why": "HCB 2,075MW; exports to Eskom/SAPP",
        "gwm_names": ["cahora", "cabora"],
        "dahiti_names": ["cahora", "cabora"],
    },
    {
        "id": "mweru",
        "label": "Lake Mweru",
        "countries": "Zambia/DRC",
        "why": "Luapula basin rainfall proxy for northern Zambia/Katanga",
        "gwm_names": ["mweru"],
        "dahiti_names": ["mweru"],
    },
    {
        "id": "malawi",
        "label": "Lake Malawi",
        "countries": "Malawi",
        "why": "Shire River cascade (Nkula/Tedzani/Kapichira ~390MW)",
        "gwm_names": ["malawi", "nyasa"],
        "dahiti_names": ["malawi", "nyasa"],
    },
    {
        "id": "tanganyika",
        "label": "Lake Tanganyika",
        "countries": "DRC/Zambia/Tanzania/Burundi",
        "why": "Regional rainfall integrator; weak direct hydro link",
        "gwm_names": ["tanganyika"],
        "dahiti_names": ["tanganyika"],
    },
]

# Kariba physical constants (ZRA)
KARIBA_MIN_OPERATING_M = 475.50
KARIBA_MAX_OPERATING_M = 488.50

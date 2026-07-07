# El Niño → southern Africa hydropower monitor

Tracks the transmission chain from ENSO conditions to reservoir levels,
hydropower generation, and mining/credit exposure in Zambia, DRC, Zimbabwe,
Mozambique, and Malawi.

Causal chain (and where each stage's data comes from):

    ENSO state (CPC Niño 3.4, ONI)                    3–9 month lead
      → rainy-season rainfall Nov–Mar (CHIRPS, planned)
      → river inflows (GloFAS, planned)               Kariba inflows peak Mar–May
      → reservoir storage (ZRA gauge, satellite altimetry)   level peaks Jun–Jul
      → generation & load shedding (ZRA allocation, ZESCO/SAPP, planned)
      → mining output (ZamStats, BCC, planned) → FX / fiscal / spreads

## Usage

    python3 run_weekly.py        # pull all sources, rebuild dashboard
    open output/dashboard.html

Individual ingestors run standalone: `python3 -m ingest.enso`, etc.

## Sources wired in

| Series | Source | Cadence | Auth |
|---|---|---|---|
| Niño SST indices (weekly, from 1981) | NOAA CPC text files | weekly | none |
| ONI (seasonal, from 1950) | NOAA CPC | monthly | none |
| Lake Kariba level, % usable storage, turbine discharge | Zambezi River Authority (scraped; history accrues per run + same-month prior-year columns) | daily data, scrape weekly | none |
| Lake/reservoir altimetry (Kariba, Itezhi-Tezhi, Cahora Bassa, Mweru, Malawi, Tanganyika) | NASA GSFC Global Water Monitor (G-REALM successor), 10-day product | ~10-day | none |
| Same, higher precision + rivers | DAHITI (DGFI-TUM) API | varies by mission | free key in `.env`: `DAHITI_API_KEY=...` |
| Basin rainfall, Kariba + Kafue catchments (daily, from 1981) | CHIRPS via ClimateSERV zonal averaging; basin polygons from HydroBASINS (data/basins/, derived via upstream topology walk) | prelim ~days, final ~6 weeks (trailing 60d re-fetched each run) | none |
| Kariba daily incl. turbine discharge, 2017/2019–present | Internet Archive snapshots of the ZRA page (`ingest/zra_wayback.py`, one-off backfill; re-run occasionally) | archive-dependent | none |

## Planned (phase 2)

- ECMWF SEAS5 seasonal precipitation via Copernicus CDS API (needs account)
- Hydroweb.next (SWOT river/lake levels; needs Theia account)
- ZESCO/SAPP generation + load shedding, ZamStats/BCC copper & cobalt output
- Analogue-year conditional storage projection (1982/97/2015/23 templates)

## Layout

- `ingest/` — one module per source, each with a `run()` returning a summary
- `data/series/` — tidy parquet, one file per series (append + dedup)
- `data/raw/` — timestamped source snapshots for provenance
- `build_dashboard.py` — renders `output/dashboard.html` (self-contained)

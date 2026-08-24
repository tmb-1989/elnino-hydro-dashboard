"""Weekly refresh: pull all sources, rebuild the dashboard.

Each ingestor fails independently — a broken scraper must not block the rest.
"""
import traceback

import build_dashboard
from ingest import (bcc, chirps, chirps_prelim, chirps_zones,
                    chirps_zones_prelim, dahiti, enso, erb, iod, iod_oisst,
                    nasa_gwm, zamstats, zpc, zra, zra_annual, zra_flows,
                    zra_water_usage)
from storage import status


def main():
    results = {}
    for name, module in [
        ("enso", enso),
        ("iod", iod),                # DMI from HadISST: long, but ~100d late
        ("iod_oisst", iod_oisst),    # DMI from OISST: ~40d late, the usable one
        ("zra", zra),
        ("zra_flows", zra_flows),
        ("zra_annual", zra_annual),  # idempotent; picks up new reports
        ("zra_water_usage", zra_water_usage),  # per-utility monthly, annual lag
        ("zpc", zpc),                # ZW-side Kariba MW; snapshot, no history
        ("erb", erb),                # idempotent; annual sector reports
        ("nasa_gwm", nasa_gwm),
        ("dahiti", dahiti),
        ("chirps", chirps),
        ("chirps_prelim", chirps_prelim),
        ("chirps_zones", chirps_zones),              # East Africa crop zones
        ("chirps_zones_prelim", chirps_zones_prelim),
        ("zamstats", zamstats),
        ("bcc", bcc),
    ]:
        try:
            results[name] = module.run()
            print(f"[ok]   {name}: {results[name]}")
        except dahiti.MissingKey as exc:
            print(f"[skip] {name}: {exc}")
        except Exception:
            print(f"[FAIL] {name}:")
            traceback.print_exc()

    try:
        import risk
        scores = risk.snapshot()
        print("[ok]   risk:", {c: f"{s['composite']} ({s['band']})"
                               for c, s in scores.items()})
    except Exception:
        print("[FAIL] risk:")
        traceback.print_exc()

    path = build_dashboard.build()
    print(f"[ok]   dashboard -> {path}")
    print(status().to_string(index=False))


if __name__ == "__main__":
    main()

# Southern Africa maize zones — validation, 11 Aug 2026

Three boxes added to `ingest/chirps_zones.py` (`zaf_maize_triangle`,
`zmb_south_maize`, `zwe_mashonaland`), tested with
`validate_southern_zones.py` against the DJF ONI over 45 seasons
(1981/82–2025/26), with the Kariba catchment as control. Two windows per
zone: the Nov–Mar season total and the Jan–Feb flowering window.

## Results

| Zone | corr (season) | corr (flower) | El Niño composite (season/flower, % of median) |
|---|---|---|---|
| zwe_mashonaland | **−0.64** | **−0.57** | 78 / 67 |
| zmb_south_maize | **−0.58** | **−0.52** | 86 / 74 |
| zaf_maize_triangle | −0.41 | −0.19 | 89 / 100 |
| kariba (control) | −0.48 | −0.52 | 90 / 80 |

Composite = mean rainfall across the 7 seasons with DJF ONI ≥ +1.0.

## Verdicts

**Zimbabwe and Zambia: premise confirmed.** Both belts beat the control,
Mashonaland decisively (−0.64 matches eth_kiremt, the strongest zone in the
book). The flowering-window composites (67%, 74%) say El Niño reaches the
part of the season that sets yield. Both also pass the onset/dry-spell
applicability test (30–41% dry days, onset corr −0.25/−0.35), so the full
season_metrics machinery applies. These two zones may carry ENSO-driven
weight in a risk score.

**South Africa: premise refuted for this box.** Weaker than the control on
the season total, and no flowering-window signal at all (−0.19; El Niño
composite 100% of median). The famous failures do not show up in box-mean
rainfall: 2015/16 flowering rainfall was 97% of median and the crop still
failed; 2023/24 reads 108% because a wet January masks the February
collapse inside a two-month total. The SA crop damage mechanism is heat +
intra-month timing at flowering, which a monthly box-mean rainfall total
cannot see. It also fails the onset applicability test (onset does not
predict its own season total, corr −0.18).
DO NOT wire zaf_maize_triangle into any ENSO-weighted score on rainfall
alone. To make the SA zone useful it needs daily-resolution dry-spell
metrics restricted to the flowering window plus a temperature series
(ERA5 Tmax would do); rainfall totals here are context, not signal.

## What the analogue years actually show

% of own median, season/flowering:

| Season | ONI | SA | ZM south | ZW Mash. | Kariba |
|---|---|---|---|---|---|
| 1982/83 | +2.2 | 67/73 | 81/80 | 71/67 | 87/77 |
| 1991/92 | +1.5 | 65/65 | 69/**39** | 61/**38** | 86/59 |
| 1997/98 | +2.2 | 104/123 | 91/91 | 99/100 | 97/99 |
| 2009/10 | +1.5 | 114/138 | 118/107 | 100/97 | 111/101 |
| 2015/16 | +2.5 | 76/97 | 94/82 | 80/66 | 98/89 |
| 2023/24 | +1.8 | 93/108 | 71/56 | 61/46 | 64/56 |

Two lessons. First, the crop signal is real but NOT strength-ordered: the
two catastrophic crop years (1991/92, 2023/24) came from ONI +1.5 and +1.8,
while both +2.2/+2.5 super events left the maize belts near normal
(1997/98 entirely so). Event strength does not predict impact; treat every
El Niño as a conditional risk, not a graded one. Second, the maize belts
and the Kariba catchment CAN decouple in either direction (1991/92 hurt the
crops far more than the headwaters; 2023/24 hurt both), which is exactly
why these zones needed separate series.

## Status

- Series: `rain_{zone}_daily`, 1981–present, ClimateSERV final CHIRPS
  (~5-week lag). Prelim daily tail via chirps_zones_prelim covers in-season.
- season_metrics: `summer` season defined for all three (search Oct 15–
  Dec 31, season end Apr 30); APPLICABILITY updated.
- NOT yet wired into risk.py or the dashboard — pending a decision on
  how crop risk should enter the country scores (and the SA heat gap).
- Omitted: Zambia Eastern Province (Chipata) — a fourth box if wanted.

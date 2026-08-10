# East Africa rainfall zones — draft spec v1

Status: **draft for review, no code written.** Geometry is first-pass bounding
boxes, not digitised crop masks — see "Polygon constraint" below for why.

Coordinates are `lon_min, lat_min, lon_max, lat_max` in WGS84 degrees.

---

## Polygon constraint (drives the whole design)

`ingest/chirps.py` sends the polygon **inside the ClimateSERV request URL**.
Three hard limits follow:

1. Single exterior ring only — the code does `Polygon(union.exterior)` and keeps
   only the largest part of a MultiPolygon. Holes and multipart unions are lost.
2. <= 120 vertices, coordinates rounded to 3 dp, or the URL exceeds ~4k and
   ClimateSERV returns 400.
3. No raster masking server-side — ClimateSERV averages CHIRPS over whatever
   polygon it is given, cropland or not.

**Consequence:** a cropland-masked admin union cannot be used through this path.
Zones must be compact, convex-ish hulls. Rectangles are a legitimate v1 for a
zonal rainfall mean over a contiguous crop belt; refine to 8–12 vertex hulls
later by eye against a cropland layer.

The alternative — download gridded CHIRPS and mask locally — costs ~2 GB/decade
and a new ingest path. Not worth it until the box approximation demonstrably
fails against a known event (test: does the ETH kiremt zone reproduce the 2015
deficit?).

---

## Build now — 5 zones, ranked by credit tradability

### 1. `eth_kiremt` — Ethiopian NW/central highlands
- **Box:** `36.0, 8.0, 40.0, 15.0` — **decision: Tigray included** (10 Aug 2026).
  The earlier 14.0N edge clipped Tigray in half; 15.0N takes all of it.
  Pending the A-vs-C validation result before this is final.
- **Covers:** Amhara, west/central Oromia, all Tigray, east Benishangul.
  Bahir Dar, Gondar, Dessie, Addis, Nekemte, Mekelle, Aksum, Adigrat inside.
- **Consequence of including Tigray:** the conflict control in "Open questions"
  below is now mandatory, not optional. Tigray's 2020–22 output collapse was
  driven by inaccessibility and input denial, not rainfall. Left uncontrolled
  it will load onto the rainfall coefficient and inflate the apparent
  weather sensitivity of Ethiopian cereal output.
- **Seasons:** *belg* rains Feb–May (harvest Jun–Jul, ~8–10% of cereal);
  *kiremt* rains Jun–Sep (*meher* harvest Oct–Jan, ~90–95% of cereal).
- **ENSO sign:** El Niño **suppresses** kiremt. Strong historical signal —
  1984, 1987, 2002, 2009, 2015 were all El Niño kiremt failures.
- **Credit hook:** Ethiopia is mid-restructuring; external liquidity binds.
  Coffee (~$1.4–2bn) is the FX line that matters, plus sesame and khat.
  Secondary: fertiliser import bill, wheat self-sufficiency programme.
- **Caveat:** CHIRPS has known dry bias and orographic failure in these
  highlands at 5 km. Validate against the 2015 deficit before trusting levels;
  anomalies will be more reliable than absolutes.

### 2. `ken_rift_maize` — Kenyan western / Rift maize belt
- **Box:** `34.2, -0.5, 36.2, 1.6`
- **Covers:** Trans Nzoia, Uasin Gishu, Bungoma, Kakamega, Nandi, Nakuru.
  Kitale, Eldoret, Bungoma, Kakamega inside. ~60–70% of Kenyan maize.
- **Seasons:** long rains MAM — plant Mar–Apr, harvest Sep–Oct (long-maturing
  varieties, so the growing window runs most of the year).
- **ENSO sign:** weak for MAM. The bigger structural risk is the secular drying
  of the long rains (the "East African climate paradox").
- **Credit hook:** food CPI weight ~32% in Kenya — **plugs straight into the
  existing Kenya CPI model**. Harvest failure drives maize imports (FX) plus
  NCPB purchase cost (fiscal).
- **Caveat:** Kericho tea sits inside this box, so the zone mixes maize and tea
  catchments. Acceptable for rainfall; do not read it as a pure maize signal.

### 3. `ken_asal` — Kenyan eastern / northeastern marginal + pastoral
- **Box:** `37.0, -3.0, 41.0, 2.0`
- **Covers:** Kitui, Machakos, Makueni, Tharaka, Isiolo, Garissa, Marsabit.
- **Seasons:** short rains OND dominant — plant Oct, harvest Jan–Feb.
  Secondary MAM long rains, unreliable.
- **ENSO sign:** El Niño pushes OND **wet** (1997/98, 2015, 2023). Flood and
  livestock-disease risk, not drought risk. **Opposite sign to zone 1.**
- **Driver note:** IOD/DMI is a stronger OND predictor here than ENSO.
  The 2020–22 five-season failure was triple-dip La Niña plus negative IOD.
- **Credit hook:** IPC crisis zone → emergency spending, and the swing factor
  in Kenyan cereal import volumes.

### 4. `tza_south_highlands` — Tanzanian southern highlands
- **Box:** `31.4, -11.0, 36.5, -6.5`
- **Covers:** Mbeya, Iringa, Njombe, Rukwa, Ruvuma, Songwe — the "big four"
  breadbasket, roughly 45% of Tanzanian maize.
- **Seasons:** unimodal *msimu* Nov–Apr, harvest May–Aug.
- **Credit hook:** indirect but strong. Tanzania is the regional maize
  exporter; this zone sets the marginal maize price in Kenya, Malawi and
  Zambia. **Policy risk dominates weather risk** — Tanzania has imposed maize
  export bans repeatedly (2011, 2017), which transmits to Kenyan food CPI
  faster than any rainfall anomaly.

### 5. `ken_central_tea` — Kenyan central highlands tea/coffee
- **Box:** `36.6, -1.2, 37.8, 0.5`
- **Covers:** Nyeri, Murang'a, Kirinyaga, Embu, Meru, Kiambu (Mt Kenya +
  Aberdares slopes).
- **Seasons:** bimodal MAM and OND, but tea is perennial — the relevant metric
  is dry-spell stress and frost/hail events, not seasonal totals.
- **Credit hook:** tea ~$1.2–1.4bn and horticulture ~$1bn of Kenyan FX.
- **Caveat:** NDVI is near-useless here (perennial evergreen canopy). Rainfall
  and soil moisture only.

---

## Second wave — 3 zones

### 6. `eth_southeast` — Somali / Bale / Borena pastoral lowlands
- **Box:** `39.5, 4.0, 44.0, 9.0`
- **Seasons:** *gu* Mar–May, *deyr* Oct–Dec (bimodal, pastoral).
- **Why:** cleanest in-country test of the ENSO sign flip against zone 1 — same
  sovereign, opposite seasonal response. Little direct FX content.

### 7. `uga_coffee_victoria` — Uganda coffee belt + Victoria basin
- **Box:** `29.7, -1.2, 34.3, 2.3`
- **Seasons:** season A Mar–Jun, season B Sep–Dec. Robusta harvest Oct–Feb,
  arabica (Elgon/Rwenzori) Oct–Jan.
- **Why:** coffee ~$1.4bn is now Uganda's top export. Ties to the existing
  altimetry watchlist via Lake Victoria → Nalubaale/Kiira/Bujagali/Karuma.
- **Caveat:** the box includes open water. A rainfall mean over the lake is
  physically fine but dilutes the cropland signal — clip the lake or accept it.

### 8. `tza_north_bimodal` — Tanzanian northern bimodal
- **Box:** `35.5, -7.0, 39.0, -2.5`
- **Seasons:** *vuli* OND (harvest Jan–Feb), *masika* Mar–May (harvest Jun–Aug).
- **Why:** coffee and horticulture; Pangani/Nyumba ya Mungu hydro. Lowest
  credit priority of the eight.

---

## Season table (for the onset/dry-spell model)

| Zone | Season | Rains | Harvest | ENSO sign (El Niño) |
|---|---|---|---|---|
| `eth_kiremt` | belg | Feb–May | Jun–Jul | dry (weak) |
| `eth_kiremt` | kiremt | Jun–Sep | Oct–Jan | **dry (strong)** |
| `ken_rift_maize` | long rains | Mar–May | Sep–Oct | weak / ambiguous |
| `ken_asal` | short rains | Oct–Dec | Jan–Feb | **wet (strong)** |
| `ken_asal` | long rains | Mar–May | Jul–Aug | weak |
| `tza_south_highlands` | msimu | Nov–Apr | May–Aug | weak, slightly wet north |
| `ken_central_tea` | perennial | MAM + OND | year-round | n/a — use dry-spell stress |
| `eth_southeast` | gu | Mar–May | Jun–Jul | dry |
| `eth_southeast` | deyr | Oct–Dec | Jan–Feb | **wet** |
| `uga_coffee_victoria` | season A | Mar–Jun | Jun–Jul | weak wet |
| `uga_coffee_victoria` | season B | Sep–Dec | Dec–Jan | wet |
| `tza_north_bimodal` | vuli | Oct–Dec | Jan–Feb | wet |
| `tza_north_bimodal` | masika | Mar–May | Jun–Aug | weak |

Percentages and season boundaries above are approximate and need sourcing
against FEWS NET crop calendars before they go into the risk weights.

---

## Open questions before coding

1. **Validation event.** Reproduce the 2015 ETH kiremt deficit and the 2023
   OND Kenya flood from the box geometry. If both show up cleanly, the boxes
   are good enough and hull refinement is unnecessary.
2. **Conflict control.** Tigray (zone 1) and Somali region (zone 6) have output
   losses driven by inaccessibility, not rainfall. ACLED as a covariate, or
   exclude the affected admin units from the box.
3. **Season-aware ENSO sign.** `risk.py:z_enso` is currently single-signed.
   It needs a per-zone, per-season sign map plus a DMI/IOD term before any of
   these zones feed the composite.

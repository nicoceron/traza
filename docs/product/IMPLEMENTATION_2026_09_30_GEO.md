# Geo Analytics city-scale checkpoint — September 30, 2026

This record covers the rebuild of `/geo` from a live-envelope preview into a
service over complete, retained city layers. Design and operations are in
[Geo Analytics](../GEO_ANALYTICS.md); source evidence is in the
[30 September verification record](../geo/SOURCES_2026_09_30.md).

## Why it was rebuilt

The preview queried public ArcGIS servers for a small envelope on each map
gesture. Moving the circle outside that envelope produced blank maps, partial
totals and upstream timeouts; population was only 2018 and crashes came from a
per-person Palmira sample. The rebuild retains whole layers per city, computes
every analytical result server-side over the complete layer, and adds current
sources found in a fresh source verification.

## Requirement mapping

| Requirement | Status | Evidence |
| --- | --- | --- |
| C134 new source pack through versioned adapters | Verified (geo pack) | Reviewed specs in `cpdi_geography.city_layers`; spec hash bound into every manifest; changed specs retire old revisions (`test_changed_specification_retires_old_revision`); unknown layers/filters rejected before SQL. |
| R065/R072 honest coverage and counters | Verified for geo layers | Every revision accounts source rows = retained + unparseable + wrong type + collapsed + outside envelope (`GeoLayerQuality`), shown in the UI; damaged revisions listed as unavailable, not hidden. |
| R069 typed views, no metadata execution | Verified | P06 validates identifiers against file schemas and binds values; tests with hostile filter values. |
| R070 refresh, backoff, fail-closed | Verified locally | Keyset paging through P07 with retries; count/schema drift, ArcGIS error envelopes, order violations and deadlines abort without touching the published revision (`ops/tests/test_geo_city.py`). |
| C123 metric classes and denominators | Verified for geo | Census counts labelled 2018; exposure, zone areas and event counts carry units and method notes; schematic heights never feed statistics. |
| R044 synchronized selection | Partial | Map highlight, totals, charts and export share one server selection; investigation-workbench synchronization is covered by the investigations checkpoint. |
| R033–R038 territory context | Partial | Block-level census, 2026 land value/use, stratification, hazards and facilities for Bogotá; census for four more cities. 2026 population by UPZ is pending (see below). |
| R073 accessibility | Partial | axe-core WCAG 2.2 A/AA sweep of `/geo` at 1440/375 px: no violations on the screen itself, no horizontal overflow; keyboard-operable circle handles and filters. Human task review outstanding. |

## Real-data acquisition (Mac, 30 September 2026)

Measured with `ops.runtime.geo_city refresh` against the live public services
from the final specifications (DuckDB bound 1.5 GiB except the three
landslide/torrential/flood hazard rows, measured at 2 GiB). Peak RSS is the
whole refresh process on macOS. Every retained count equals source rows minus
the counted geometry exclusions recorded in that revision's quality block.

| Layer | Source rows | Retained | Pages | Wall time | Peak RSS | Tiles (max raw bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Census 2018 · Bogotá | 43,408 | 43,408 | 22 | 50 s | 0.71 GB | 186 (0.83 MB) |
| Census 2018 · Medellín | 14,328 | 14,328 | 8 | 20 s | 0.61 GB | 87 (0.31 MB) |
| Census 2018 · Cali | 15,658 | 15,658 | 8 | 14 s | 0.42 GB | 104 (0.47 MB) |
| Census 2018 · Barranquilla | 8,984 | 8,981 | 5 | 11 s | 0.39 GB | 59 (0.24 MB) |
| Census 2018 · Bucaramanga | 5,201 | 5,192 | 3 | 8 s | 0.35 GB | 40 (0.10 MB) |
| Buildings · Catastro | 2,422,176 | 2,422,166 | 1,212 | 15.8 min | 1.78 GB | 723 (1.07 MB) |
| Road crashes · SIMUR 2015→ | 461,994 | 461,994 | 231 | 5.5 min | 0.74 GB | 127 (0.32 MB) |
| Land use 2026 | 43,714 | 43,714 | 22 | 44 s | 0.71 GB | 167 (0.72 MB) |
| Land value 2026 | 41,858 | 41,858 | 21 | 40 s | 0.64 GB | 153 (0.84 MB) |
| Stratification | 45,051 | 45,051 | 23 | 38 s | 0.50 GB | 153 (0.85 MB) |
| Facilities 2025 | 9,811 | 9,811 | 5 | 11 s | 0.23 GB | 17 (46 KB) |
| Hazard · flood | 1,702 | 1,662 | 9 | 21 s | 0.35 GB | 100 (0.11 MB) |
| Hazard · ponding | 6,228 | 6,100 | 32 | 18.4 min | 2.51 GB | 145 (1.55 MB) |
| Hazard · landslide | 7,625 | 7,502 | 39 | 2 min | 0.62 GB | 531 (0.39 MB) |
| Hazard · torrential flows | 6,051 | 5,947 | 31 | 5.5 min | 0.92 GB | 532 (0.35 MB) |

The IDIGER hazard services are read with their reviewed 0.25 m server-side
generalization. Releasing each staged copy of the city as soon as it is
accounted cut the ponding build from 2.97 GB to 2.51 GB with byte-identical
output; the cluster Job runs these builds under a 4 GiB limit.

Census exposure is derived once per census/hazard revision pair: the four
Bogotá pairs took 58 s and 0.98 GB, assigning 2,820 (flood), 31,361 (ponding),
43,395 (landslide) and 43,395 (torrential flows) of 43,408 blocks.

## Serving measurements

| Read (real Bogotá layers) | Before | After |
| --- | ---: | ---: |
| Census whole city with four exposure charts | 11.5 s, ponding exposure failed (384 MiB) | 1.2 s, all four |
| Census 1 km / 5 km circle with exposure | 0.7 s / 29 s at 768 MiB | 0.05 s / 0.08 s |
| Ponding zones, 1 km circle | 413 `GEO_QUERY_RESOURCE_LIMIT` | 1.3 s |
| Ponding zones, 3 km / 5 km circle | failed | 7.6 s / 11.6 s |

Figures are identical before and after the derivation change (for example
1,133,891 / 149,386 / 4,569,519 persons in high / medium / low ponding hazard
and 1,284,116 outside, city-wide). Analytical reads run one at a time per API
process with a 768 MiB DuckDB budget; a request that cannot get the slot within
20 s receives the retryable `GEO_QUERY_BUSY`.

## Verification

- P06: 14 runtime tests (build accounting, Hilbert GeoParquet, exact circle
  intersections in EPSG:9377, assignment precedence, circle tallies, forged
  assignment rejection, MVT typing, identifier/value safety, collapse accounting).
- P14: 17 tests (spec uniqueness/hash, staging coercion and derivations,
  publication, tamper isolation, retired and damaged layers listed rather than
  hidden, pruning, exposure pending → derived and bound to both revisions,
  idempotent derivation, tampered derivation reported, derivations pruned with
  their revisions, busy slot fails retryably, zone shares, events and hexbins).
- P20: 4 route tests including the separate vector-tile admission bucket.
- Ops: 10 tests (keyset acquisition with a fake P07 client, source faults,
  schema drift, abandoned staging, adaptive page sizes, generalization, and the
  `derive`/`status` commands over published census and hazard layers).
- Web: BFF gateway tests (7) and client tests (6) including contract parity
  with real service output for a served and a retired layer.
- Headless Chrome against the integrated build and the real published layers:
  every Bogotá layer loads tiles and selections (HTTP 200, no page errors);
  census circle 24,393 persons and whole city 7,136,912 persons / 43,408 blocks
  with all four exposure charts; buildings whole city 2,422,166; crashes 2022+
  73,684 with hexbins; land value circle 305 polygons (67.8 % coverage); ponding
  circle 66 polygons / 314 ha. The September 30 accessibility sweep (axe WCAG
  2.2 A/AA, 24 routes × 4 widths, signed out and as an operator) found no
  violations or horizontal overflow on `/geo` after the contrast fixes.

## Bugs found and fixed during verification

- Catastro `CONALTURA` was read as metres; it is a level offset in floors.
- The gateway relabelled `fetch()`-decoded tiles as gzip; browsers rejected them.
- `promoteId` looked for a property DuckDB writes as the MVT feature id.
- DuckDB `ST_AsMVT` rejects SMALLINT properties; P06 now casts them.
- Hazard polygons that collapse during repair were dropped unaccounted.
- The IDIGER SIRE server returns a gateway error for 1,000-row pages; 200 works.
- One invalid manifest failed the whole catalog; layers are now isolated.
- Retired and damaged revisions vanished from the catalog and the screen never
  rendered unavailable layers; both are now listed with their reason.
- The refresh Job's 2 GiB DuckDB bound under a 3 GiB limit would have killed the
  ponding build (3.3 GB peak); it now runs at 1.5 GiB under 4 GiB.
- Census exposure repeated a full point-in-polygon overlay on every request;
  it is now derived at publication and only tallied when serving.

## Pending, with reasons

- **2026 population by UPZ/localidad (SDP):** the ODS table joins cleanly
  (112 rows ↔ 112 UPZ polygons after integer code normalization), but reading it
  was not shipped in this checkpoint. October 2 correction: the locked P08 parser
  reads the actual ODS correctly with its default first header row; no parser
  workaround is needed. The new [reviewed projection join](../geo/SDP_UPZ_POPULATION_2026.md)
  is implemented and locally verified, with deployment tracked separately.
- Medellín crash points and TransMilenio/SITP: their services declare no
  licence; terms must be confirmed before redistribution.
- MGN 2025 blocks: the complete 2018→2025 code crosswalk is unverified.
- Cluster deployment and in-cluster refresh receipts are recorded in the
  [integration release record](INTEGRATION_2026_09_30.md).

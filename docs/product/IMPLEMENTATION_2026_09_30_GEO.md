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

Measured with `ops.runtime.geo_city refresh` against the live public services.

| Layer | Source rows | Retained | Pages | Wall time | Peak RSS | Tiles (max raw bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Census 2018 · Bogotá | 43,408 | 43,408 | 22 | 45 s | 0.9 GB | 186 (0.83 MB) |
| Land use 2026 | 43,714 | 43,714 | 22 | 45 s | 0.86 GB | 167 (0.72 MB) |
| Land value 2026 | 41,858 | 41,858 | 21 | 34 s | 0.81 GB | 153 (0.84 MB) |
| Stratification | 45,051 | 45,051 | 23 | 33 s | 0.65 GB | 153 (0.85 MB) |
| Facilities 2025 | 9,811 | 9,811 | 5 | 6 s | 0.25 GB | 17 (46 KB) |
| Flood hazard | 1,702 | 1,677 | 9 | 32 s | 0.40 GB | — |

Remaining rows are completed in the final section of this record.

## Verification

- P06: 12 runtime tests (build accounting, Hilbert GeoParquet, exact circle
  intersections in EPSG:9377, overlay precedence, MVT typing, identifier/value
  safety, collapse accounting).
- P14: 12 tests (spec uniqueness/hash, staging coercion and derivations,
  publication, tamper isolation, spec retirement, pruning, census exposure bound
  to both revisions, zone shares, event filters and hexbins).
- P20: 4 route tests including the separate vector-tile admission bucket.
- Ops: 6 acquisition tests with a fake P07 client.
- Web: BFF gateway tests (7) and client tests including contract parity with the
  real service output; full web suite green.
- Headless Chrome against the real published Bogotá census: tiles 200, drag
  moves the selection (24,393 → 20,008 persons), edge handle resizes (to
  2.05 km at 375 px), whole-city totals 7,136,912 persons / 43,408 blocks
  (matching the independent research sum), 3D toggle, no page errors, no
  horizontal overflow at 1440 or 375 px.

## Bugs found and fixed during verification

- Catastro `CONALTURA` was read as metres; it is a level offset in floors.
- The gateway relabelled `fetch()`-decoded tiles as gzip; browsers rejected them.
- `promoteId` looked for a property DuckDB writes as the MVT feature id.
- DuckDB `ST_AsMVT` rejects SMALLINT properties; P06 now casts them.
- Hazard polygons that collapse during repair were dropped unaccounted.
- The IDIGER SIRE server returns a gateway error for 1,000-row pages; 200 works.
- One invalid manifest failed the whole catalog; layers are now isolated.

## Pending, with reasons

- **2026 population by UPZ/localidad (SDP):** the ODS table joins cleanly
  (112 rows ↔ 112 UPZ polygons after integer code normalization), but reading it
  properly needs the P08 spreadsheet parser to accept an explicit header row and
  a reviewed table-join step; not shipped in this checkpoint.
- Medellín crash points and TransMilenio/SITP: their services declare no
  licence; terms must be confirmed before redistribution.
- MGN 2025 blocks: the complete 2018→2025 code crosswalk is unverified.
- Cluster deployment and in-cluster refresh receipts are recorded in the
  integration release record.

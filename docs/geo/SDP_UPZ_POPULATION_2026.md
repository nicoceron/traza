# SDP urban population projections by UPZ, 2026

The reviewed addition uses SDP's March 2025 edition of population projections,
its 2026 rows for Bogotá's **Cabecera Municipal**, and the 112 legacy UPZ polygons
published by SDP through IDECA. This is projected population, not the 2018 census
and not all municipal population including rural areas. It does not replace the
census layer, reallocate people to blocks, or infer households or dwellings.

The current ODS has 3,472 rows and 67 columns in `Hoja1`. The locked P08
SpreadsheetParser reads it correctly using its existing default first header
row. The earlier checkpoint's proposed header workaround is unnecessary.

## Reviewed composition

P22 acquires the allowlisted ODS through P07 with an eight-MiB file bound, parses
one explicit sheet through P08 in strict bounded mode, and passes typed rows to
P14. P14 requires the exact declared schema, Bogotá 11001/department 11, the
published urban scope, integral nonnegative counts, unique year/UPZ rows,
112 rows for each declared2005–2035 year, and reconciled sex/age totals. Only 2026
rows enter the layer. P08 reports `FORMULAS_USE_CACHED_VALUES`; the exact
reviewed edition uses published cached formulas, and that warning is retained in
provenance. Component cells must reconcile with every cached total.
Required-null, duplicate, missing, extra or mismatched
values abort publication; nothing is imputed.

P14 normalizes only decimal integer UPZ codes (leading zeros may differ) and
requires a one-to-one match with all 112 geometry rows. Every polygon needs one
projection and every projection needs one polygon. The normal retained-layer
builder validates geometry, builds tiles and signs the manifest. This particular
layer additionally refuses any dropped polygon or missing/out-of-range projected
value, so geometry exclusions cannot silently reduce published population.

An optional typed table-join receipt binds the ODS URL, hash, bytes, sheet,
projection year, input/selected/matched counts, join fields and normalization,
and the exact boundary source/acquisition. It is included in the manifest hash
and exposed in the catalog/export. Absent optional fields serialize identically
for existing layers and do not change their specification hashes.

## Selection and display

The default is all 112 UPZ in the published urban scope. Circle selection includes
a **whole UPZ** when its interior representative point lies in the circle. The
result is a sum for those whole UPZ; it is never an estimate of people physically
inside the circle. Controls, totals and charts state that method. No area-ratio
population allocation, census comparison or hazard exposure is computed.

The main source link is the projection table; geometry provenance has its own
link and receipt. The map displays UPZ name and projected 2026 population. Sex
and 18age-band distributions sum only the selected whole zones.

## Source review

- [SDP projection publication](https://datosabiertos.bogota.gov.co/dataset/proyecciones-y-retroproyecciones-de-poblacion-2005-2035)
  declares CC BY 4.0; resource 96583ea9-9c0b-40c3-9797-156d173eb734 was modified
  14 May 2025. The checked ODS is 1,954,607bytes,
  SHA256 `a7ad5aad19081af63d85bfc5ff80db5d066030d2a06e6a88df71ba9eb2dbe4eb`.
- [SDP legacy UPZ geometry](https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/ordenamientoterritorial/unidadplaneamientozonal/MapServer/0)
  declares the expected 112polygon scope and `CODIGO_UPZ`/`NOMBRE` attributes.
- [IDECA reference-map publication](https://www.ideca.gov.co/node/2079)
  explicitly includes Unidad de Planeamiento and describes its CC BY 4.0 terms.
- [IDECA Unidad de Planeamiento dataset page](https://www.ideca.gov.co/recursos/mapas/unidad-de-planeamiento-bogota-dc)
  explicitly identifies Secretaría Distrital de Planeación, CC BY 4.0 and a
  30 June 2020 content update. Its description identifies the legacy UPZ under
  Article 49 of Decreto 190 de 2004. The checked HTML is retained as
  `upz-ideca-source.html`. The old exact CKAN UPZ slug returned 403 during this
  check; that failure is retained.

Research responses are under `artifacts/completion-20261002/`. Live publication
and its acceptance boundaries are recorded below. Local tests do not establish
human approval.


## Local normal-refresh proof, October 2

The normal `ops.runtime.geo_city refresh` path fetched both official sources via
P07, parsed through P08 and published 112/112 matched UPZ under
`artifacts/completion-20261002/sdp-geo-local/`. Revision
`20261002T104215Z-910218e562fa` has 159tiles, a 766,508-byte GeoParquet file and
no geometry exclusions. Whole-scope population is 7,902,685; both sex and age
sums reconcile. A 1 km circle at (-74.08, 4.61) selects two whole UPZ totaling 56,829.
That number is not a circle-population estimate. Exact catalog/selection and
manifest evidence is in `sdp-population-local-verification.json`.

All 15 previously reviewed layer specification hashes remain unchanged. The
new optional manifest provenance is omitted from existing serialized manifests,
so this addition does not require refreshing or retiring existing census/other
layers. The schema keeps the publication date distinct from projection year;
no day-level content observation date is fabricated.

## Live LAN publication, October 2

The first live attempt failed before acquisition because its API image omitted
P08. The failed Job and logs are retained. The locked parser closure was added,
tested inside the actual image without networking, and deployed with a fresh
quiesced backup and pre/posttraffic verification. That publication release was
`sha-ef6b7667b0c362199e529b325712c5ee38293808`.

The normal Pegasus refresh published revision `20261002T121829Z-2ddbdbf8da5c`:
112 source/retained zones, zero geometry exclusions, 159 tiles and 766,508 bytes
of GeoParquet. Manifest SHA-256 is
`952dd008d93cfd9e7919da3930fbd0fa451b032bf1460b6134d9648545bd8903`.
The live API confirms 7,902,685 projected residents and reconciled sex/age sums;
the 1 km circle at (-74.08, 4.61) selects two whole UPZ totaling 56,829.
The catalog exposes 16 layers overall and 12 for Bogotá.

The browser displayed the exact revision, original ODS/boundary links, cached
formula warning and whole-zone selection method. Changing scope cleared old
totals while loading. At the UI's default center (-74.0817, 4.6097), a 1,050 m
circle selected one UPZ totaling 37,836. Expanded mobile provenance and the
legend overflowed a 375 px viewport; a follow-up CSS fix still requires deployed
acceptance. Two 40-request load runs had zero HTTP errors, but catalog p95
exceeded its 3 s bound, including a 5.92 s result with browser activity stopped.
Those failed receipts remain evidence. Publication alone did not establish
performance or mobile acceptance. Receipts: `sdp-population-live-r4-verification.json`,
`browser/live-r4-population-receipt.json` and `load-post-r4*.json`.

The forward release `sha-72b56e9f23e01984643e9eee62d99138317c3fdc` subsequently
passed live 375 × 812 layout checks with document width 375, both the wrapped
legend and expanded provenance, and no console errors. The retained revision,
source hash and urban total are unchanged. The default 1 km circle selected one
whole UPZ totaling 37,836; a delayed-response test verified immediate stale-total
clearing and disabled export until completion. The identical 40-request load
plan passed its original bounds: catalog p95 754 ms and population p95 495 ms.
These are bounded LAN observations, not customer or production acceptance.
Receipts: `browser/population-live-r5-mobile.json` and `load-post-r5.json`.

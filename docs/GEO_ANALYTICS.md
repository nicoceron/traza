# Geo Analytics

`/geo` is a city-scale WebGIS service inside the analyst console, benchmarked
against the interactive dashboards reviewed in
[the reference review](geo/research-2026-09-23/REFERENCE_REVIEW.md): circle
selection with linked demographic charts, H3 crash hexbins with hour/date/type
filters, hazard exposure, and 3D building footprints. It keeps the **Pendientes de
revisión** tab for sources not yet incorporated. The service is labelled
*Servicio en revisión*: loading a layer does not approve its source for other uses.

## What changed from the first preview

The September 23 preview fetched small live envelopes from public servers on
every map gesture. That produced loading gaps while dragging, capped areas and
source outages mid-analysis. The service now works on **complete, reconciled
city layers retained on the data node**:

- Every layer revision holds *all* rows of its reviewed source scope, reconciled
  against the source count taken before and after acquisition.
- Browsers draw pre-built vector tiles; they never download raw rows.
- Every total, distribution and hexbin is computed **server-side over the whole
  retained layer**, so a selection never depends on which tiles happened to load.
- A new revision is published atomically; the previous one stays on disk.
- Map tiles and analytical requests use the same explicit revision. Changing the
  circle, filters or viewport immediately invalidates the previous corresponding
  result, including charts, highlights and export, while the new request settles.

## Published layers (Bogotá and four more cities)

| Layer | Source (verified 30 Sep 2026) | Scope | Analytics |
| --- | --- | --- | --- |
| Población proyectada por UPZ · 2026 | SDP March 2025 edition, 112 legacy UPZ boundaries | Bogotá Cabecera Municipal only; 7,902,685 projected residents in locally verified source | Whole UPZ totals; sex and 18 age bands. Local implementation/refresh verified; deployment tracked separately. |
| Población y vivienda · CNPV 2018 | DANE MGN 2018 integrated census blocks | Bogotá 43,408 blocks; Medellín, Cali, Barranquilla, Bucaramanga | Circle/city totals; sex, 9 age bands, education, dwelling type, occupancy, electricity stratum, services; **hazard exposure** |
| Construcciones · Catastro | UAECD construction layer (live; August 2026 cut) | 2.42 M construction blocks | Floors histogram, footprint and estimated floor area, basements, cantilevers, improvements; schematic 3D |
| Siniestros viales · SIMUR | SDM SIGAT/SIMUR public crash layer, daily refresh | 2015 → 27 Sep 2026 (461,994 events) | H3 res. 6–10 by zoom; year/hour/severity/class filters; hour, weekday, year, class, locality charts |
| Valor de referencia del suelo 2026 | UAECD reference land value per block | 41,858 blocks | Area-weighted mean and area by value band inside the circle |
| Uso predominante 2026 | UAECD predominant economic use per block | 43,714 blocks | Area by use group |
| Estratificación | SDP stratification per block | 45,051 blocks | Area by stratum |
| Amenazas POT 2021 | IDIGER flood, ponding, landslide, torrential flows (Decreto 555/2021) | 1,702 / 6,228 / 7,625 / 6,051 zones | Area by hazard level; census exposure by covering level |
| Equipamientos 2025 | DANE MGN 2025 facilities | 9,811 sites | Sites by group and subgroup |

Source details, licences, field meanings and the full verification record are in
[SOURCES_2026_09_30.md](geo/SOURCES_2026_09_30.md). The reviewed specifications
live in code: `packages/cpdi-geography/src/cpdi_geography/city_layers.py`.

### Meaning that matters

- **Projected population is whole UPZ, urban scope only.** The SDP 2026 layer starts
  at all 112 UPZ in Cabecera Municipal. A circle selects whole UPZ by interior point;
  its total never estimates people physically inside that circle. The table and
  geometry have separate typed provenance. See the
  [reviewed projection join](geo/SDP_UPZ_POPULATION_2026.md).
- **Census population is 2018.** It is the latest census count per block; it is
  not current population. The service says so on every census view.
- **Catastro `CONALTURA` is not metres.** It is the block's starting level in
  floors (−10…2; most non-zero values are cantilevers). 3D height is schematic:
  (starting level + floors) × 3 m. Catastro publishes no metric heights.
- **Crash counts are events**, one IPAT form per crash, not victims or risk.
  Damage-only crashes largely stopped being recorded in 2023, so the default
  filter shows 2022 onwards and year comparisons should use injury/fatal crashes.
- **Zones** (land value, use, stratum, hazards) are measured as exact
  intersections of each polygon with a metric circle in MAGNA-SIRGAS origen
  nacional (EPSG:9377).
- **Census and building selections** include whole features whose point on
  surface lies inside the circle; values are not apportioned by partial overlap.
- **Exposure** assigns each census block to the highest hazard level of the zone
  containing its interior point. The assignment depends only on the two retained
  revisions, so it is derived once when either layer is published and stored
  under `.derived/exposure/` with a receipt binding it by hash to both exact
  revisions; a selection only tallies it. Until a pair is derived the chart says
  so ("Pendiente") instead of computing it per request.
- Nulls, published sentinels and out-of-range values stay missing and are counted
  in each revision's quality record; nothing is clamped or imputed.

## Architecture

```
public ArcGIS layers ──P07 fetch── ops.runtime.geo_city (operator Job, Pegasus)
                                     │ keyset paging, count + schema reconciliation
                                     ▼
                     P14 FeatureStager → P06 GeoLayerRuntime (DuckDB spatial)
                     Hilbert-ordered GeoParquet + MVT tiles (MBTiles) + signed manifest
                                     │ atomic publish, previous revision retained
                                     ▼
                     /srv/cpdi/work/geo/<layer>/revisions/<revision>/
                                     │
          P20 /v1/geo/* (geography:read) ← P14 CityGeoService (integrity-checked reads)
                                     │
          web BFF api/cpdi-geo.js (allowlisted, gzip tiles, bounded LRU)
                                     │
          /geo (MapLibre vector tiles, feature-state highlight, ECharts)
```

- **P06** (`cpdi_lakehouse.geo_layers`) owns DuckDB: build, per-zoom MVT
  generation in memory-bounded strips with one-tile-unit generalization,
  block-to-zone assignment, and bounded aggregate / zone-intersection / tally /
  hexbin reads. Identifiers are validated against the file schema; values are
  bound parameters.
- **P14** (`cpdi_geography.city_*`) owns meaning: reviewed specs, analytics
  profiles, validated staging with missing vs. out-of-range accounting, H3 cells,
  manifests signed over their exact serialized form, publication, derivation and
  serving. Analytical reads run one at a time per API process with a 768 MiB
  DuckDB budget (measured sufficient for 5 km circles over the IDIGER ponding
  polygons); a request that cannot get the slot within 20 s gets the retryable
  `GEO_QUERY_BUSY` instead of stacking budgets inside the 2 GiB API container.
- **P20** exposes `GET /v1/geo/catalog`, `…/layers/{id}/tiles/{revision}/{z}/{x}/{y}`,
  `…/selection` and `…/hexbins`. Immutable tiles use their own admission bucket so
  a map view's tile burst cannot exhaust the API's ordinary request limit.
  Selection and hexbin reads accept an optional `revision` query parameter; the
  browser always supplies it to match the map. A retained older revision remains
  readable after publication, while pruned or retired revisions fail explicitly.
- The **web BFF** forwards only declared views and parameters, re-gzips tiles
  that `fetch()` decoded, rechecks upstream serving authority on every tile
  request and forwards only error codes. Managed tiles and analytics use
  `no-store`; versioned client URLs avoid previously cached delivery URLs.
  See [per-layer source controls](product/GEO_SOURCE_CONTROLS.md).
  Its analytical timeout is 60 s,
  allowing the core's bounded 20 s slot wait plus query execution. The review
  inventory remains a hash-verified static artifact.

Crash vector tiles carry year, hour, severity and class so individual points and
H3 cells obey the same filters. This tile schema change requires a normal
`bogota-crashes` refresh; older revisions are listed as retired until rebuilt.
Facilities begin drawing at their declared tile zoom (12), including the initial
map view. Building floor filters apply to both the map and analytical results.

## Operations

Refresh one or more layers on Pegasus with the running API image:

```bash
ops/kubernetes/run-geo-refresh.sh bogota-hazard-flood bogota-census-2018 bogota-crashes
```

That image includes P22's locked acquisition and parser dependencies as well as
the API dependency closure. Population refresh uses P08 to read the reviewed
SDP spreadsheet; both runtime images import that composition during their build.
Workspace tests alone cannot establish an image's non-development dependencies.

Each run is a bounded Job (`ops/kubernetes/geo-city-refresh.yaml`, 4 GiB / 2 CPU,
3 h deadline) that prints one JSON receipt. The launcher requires Python 3 and
kubectl, uses a unique Job name, and never deletes an earlier Job. It refuses a
new run while any earlier Job for that layer is active, terminating, or lacks a
terminal condition. It saves exact Job UID, pod ownership and logs under
`artifacts/geo-refresh/` (or an absolute `--evidence-dir`) before starting another
run. The launcher stops promptly on `Failed` or `FailureTarget`; the latter can
precede pod termination and is never permission to start a replacement. Success
requires `Complete` and terminated owned pods. Missing or replaced Jobs fail
closed. This follows Kubernetes' [Job terminal condition contract](https://kubernetes.io/docs/concepts/workloads/controllers/job/#terminal-job-conditions).
A failure before publication leaves the accepted revision untouched. The durable
refresh journal records admission, the exact prepared candidate and publication
separately from the process exit or later exposure work. An interrupted process
may already have published; reconcile its exact run before another refresh of
that layer. Reconciliation checks retained bytes and pointer bindings without
fetching, publishing or rolling back. Malformed or ambiguous state refuses the
operation. See [refresh outcomes](product/GEO_REFRESH_OUTCOMES.md) for the command,
bounds and recovery limitations. Abandoned staging is removed by the next
admitted run under the root refresh lock. After publishing a census or hazard layer the run
derives every census/hazard pair of that city whose other side is published and
lists them under `exposure`; a pair that fails there stays pending without
touching the published layer, and `python -m ops.runtime.geo_city derive --root
<root>` completes missing pairs. Status of every layer and pair:

```bash
kubectl -n cpdi exec deploy/cpdi-api -c api -- python -m ops.runtime.geo_city status --root /srv/cpdi/work/geo
```

The API enables the service when `CPDI_CITY_GEO_ROOT` is set (ConfigMap
`cpdi-runtime`). A layer whose reviewed specification changed is listed as
unavailable (`GEO_REVISION_RETIRED`) and never served until it is rebuilt, so a
manifest can never describe different code; damaged revisions are listed the
same way with their integrity code.

Local development: publish layers into a canonical absolute directory with
`uv run python -m ops.runtime.geo_city refresh --root /abs/path --layer <id>`.

## Verification

Automated: P06 runtime (build accounting incl. repaired/collapsed geometry, exact
intersection areas, overlay precedence, MVT typing, identifier/value safety),
P14 specs/staging/publication/tamper detection/spec retirement/exposure/events,
P20 routes and admission buckets, ops acquisition (keyset paging, drift, error
envelopes, order violations, schema drift, abandoned staging), BFF gateway and a
browser contract-parity test that parses real service output with the client
schemas.

Real data (30 Sep 2026, Mac acquisition of every Bogotá layer): the release
record `IMPLEMENTATION_2026_09_30_GEO.md` (removed; see git history) holds the
measured counts, timings, memory and tile sizes, and the headless-browser
interaction receipts.

## Not yet incorporated

Listed under *Pendientes de revisión* with their evidence: SDP population
projections by localidad/UPL for 2026 (additional reviewed boundary joins); the
112-UPZ urban layer is now locally implemented and verified as documented above,
DANE MGN 2025 blocks, Medellín crash points (2019–2025), TransMilenio stations
and SITP stops, SED schools / SDS health / IDRD parks as dedicated site layers,
POT 555 treatments and activity areas, and year-over-year block change
(2017–2026). Cali, Barranquilla and Bucaramanga publish no georeferenced crash
points. National IDEAM flood-depth sets cover none of the five cities.

## Serving verification cost

The current catalog resolves each layer pointer once, then uses that exact
manifest for both integrity verification and the response. A publication is
visible on the next request; the catalog itself has no TTL cache. File proofs
bind the manifest SHA plus device/inode/size/mtime/ctime, are bounded to 64 entries,
and are recorded only when both file identities remain stable through hashing.
A changed manifest or file forces verification again; damaged layers remain
explicitly unavailable. The initial read still verifies every served byte.

The October 2 measured API bottleneck also includes per-request Argon2 credential
verification under its 750m CPU limit; see the [bounded bearer proof design and
measurement record](product/BEARER_VERIFICATION_CACHE.md). Local regressions do not
replace the failed live load receipts or the required post-deployment rerun.

### Saved city cases and exact comparisons

The map now previews and saves one exact retained selection or an explicit
compatible pair as an ordinary private market case. It retains source/revision,
filters, circle, method, quality, related hazard revisions and units; the normal
case/report owners handle later reads. See
[Retained geographic briefs](product/RETAINED_GEO_BRIEFS.md) for the bounds,
transactional source gate, recovery and current isolated validation boundary.

# Colombia map-service exploration

Revised on 2026-09-23 after inspecting five reference videos and widening the exploration to sources outside the downloaded subset. The product opportunity is an interactive spatial-analysis service: area/time/category controls that recompute maps, summaries and charts, with thematic 3D, multiscale aggregation and cross-source analysis. A Bogotá location-report pilot is no longer the recommended scope of this exploration.

Read the detailed [reference review](REFERENCE_REVIEW.md) and [broader opportunities and live evidence](BROADER_OPPORTUNITIES.md). These supersede the initial narrow recommendation. The inventory and initial DANE access checks below remain useful evidence.

This is an exploration and product proposal. No application was deployed, no complete city snapshot was downloaded, and no commercial demand, pricing, or end-to-end analytical join was validated.

## What the reference demonstrates

[Mohammad Vahidi's portfolio](https://mohammadvahidi.com/) contains demographic/housing exploration, H3 crime aggregation, urban vulnerability, neighborhood 3D views and accessibility analysis. The core is an analytical interaction: moving a selection or changing a filter updates geometry, totals and distributions together; changing a thematic layer reveals another dimension of the same place.

The embedded demographics, Chicago crashes, crime H3, resilience and neighborhood-twin recordings were played and scrubbed. Their observed behaviors and the boundaries of the review are documented in REFERENCE_REVIEW.md. The 15-minute-city application was also visually inspected earlier; routing accuracy was not tested.

## What we actually have

The current workspace is the standalone Python data-collection project. The ICDE inventory below is in the sibling native-stack repository; it is not a newly downloaded collection in this checkout.

| Collection | Recounted scope | Interpretation |
|---|---:|---|
| Local DANE Geoportal archive | 550 service URLs; 2,828 layer URLs | Includes parallel MapServer/FeatureServer representations and different editions; not 2,828 independent phenomena |
| DANE layers with captured geometry | 1,340 layers; 3,999 sampled geometry objects | Geometry presence only, not validation or full coverage |
| DANE captured feature rows | 5,693 rows across 1,910 layers | The extractor requested three rows per layer; this is mainly an access/schema/sample archive |
| Historical DANE layer errors | 915 | Errors at collection time, not 915 permanently unusable sources |
| Historical Socrata catalog | 8,387 records | Local August 24 snapshot, distinct from the later 8,390-record registry |
| Socrata spatial candidates | 626 | Declared spatial types or exact latitude/longitude field-name matches; heuristic, not exhaustive |
| Socrata candidates with non-null geometry in captured samples | 465 | Object/type presence; exact location, coordinate quality, and statistical grain remain unverified |
| Fully materialized Socrata datasets | 213 datasets; 32,305,529 rows | Existing dated materialization, not all geographic data; 32 IDs intersect the 626 spatial candidates |
| ICDE metadata | 10,003 records | Source descriptions rather than downloaded feature datasets |
| ICDE service locators | 1,675 WFS; 1,883 WMS; 97 WMTS | WFS candidates can expose features; WMS/WMTS principally serve rendered maps/tiles; their advertised interfaces still need checking |

DANE's declared geometry types include 1,984 polygon layers, 827 point layers, four polyline layers and 13 without a declared geometry type. The archive contains 310 population, 256 housing, 138 household and 118 education indicator-layer entries, plus economic-unit counts, facilities, administrative boundaries and several editions of census geography. These are catalog family counts with overlapping services, not unique validated indicators.

## Live feasibility check: Bogotá

Read-only official ArcGIS queries were made on September 23. Counts were requested separately from bounded samples. Three sample features were requested for each successful geometry probe, projected by the service to WGS84 (EPSG:4326). Counts mean records in a selected layer, not counts of inhabitants, businesses, or buildings.

| Layer | Bogotá records returned by count | Bounded feature result | Potential use |
|---|---:|---|---|
| CNPV 2018 census blocks | 43,408 | 3/3 with geometry and non-null population/household/dwelling fields | Historical neighborhood and service-demand profiles |
| Economic-unit classification by block | 43,408 | 3/3 with geometry and non-null selected category fields | Historical business concentration and area context |
| Facilities, MGN 2025 service | 9,811 | 3/3 with geometry and category fields | Nearby-service exploration and coverage research |
| MGN 2025 block boundaries | 44,374 | 3/3 with geometry through object-ID queries | Newer reference geography; no implication of 2025 census population |

Official endpoints:

- [CNPV 2018 block geometry and attributes](https://geoportal.dane.gov.co/mparcgis/rest/services/MGN2018/Serv_CapaManzanaInt_2018/MapServer/0)
- [Economic-unit categories by block](https://geoportal.dane.gov.co/mparcgis/rest/services/CONTEO_UNIDADES_ECONOMICAS/Serv_MGN2020_Integrado_Puntos_ConteoUE/FeatureServer/5)
- [2025 facilities](https://geoportal.dane.gov.co/mparcgis/rest/services/Equipamientos/Serv_Equipamientos_MGN_2025/FeatureServer/1)
- [2025 blocks](https://geoportal.dane.gov.co/mparcgis/rest/services/MGN2025/Serv_CapasMGN_2025/FeatureServer/215)

The economic-unit schema includes restaurants, a combined bakery/pastry/café/cigarette-shop category, pharmacies, accommodation, educational activities, supermarkets/minimarkets, and other categories. These are counts by classification, not a current, named competitor directory. The [official CNUE methodological note](https://geoportal.dane.gov.co/descargas/CNUE/NotaMetodologica_CNUE.pdf) identifies the 2021 count; a service path containing MGN2020 describes its geographic framework, not necessarily its observation year. Category definitions and the precise source edition must accompany any derived metric.

### Useful extraction findings

- 282 historical layer errors explicitly said pagination was unsupported. This is a client-query limitation worth addressing, not evidence that the underlying data is absent.
- The 2025 blocks endpoint advertised `supportsPagination=false`. A paginated sample failed; a documented `returnIdsOnly` query returned 44,374 IDs, and a second request restricted to three IDs returned geometry successfully.
- In the economic-unit layer, `COD_MPIO` contains the full five-digit municipality code, despite a generic municipality-code label. An initial `001` filter returned zero. Observed values established `11001`; the corrected query returned 43,408 records. Initial receipts are retained.
- A second integrated CNPV layer returned population attributes but no geometry in the tested sample. The working census-block layer above returned both; layer names alone are insufficient for selecting an endpoint.
- A follow-up using Python's default HTTP client identification was rejected with HTTP 403. The explicitly identified research client used by the original probes succeeded. Both results are retained; no authentication or access restriction was bypassed.

The relevant query methods are documented by [Esri for feature layers](https://developers.arcgis.com/rest/services-reference/enterprise/query-feature-service-layer/) and [map layers](https://developers.arcgis.com/rest/services-reference/enterprise/query-map-service-layer/).

## Candidate analytical services

| Service | Customer question and interaction | Existing foundation | Remaining work |
|---|---|---|---|
| **Urban dynamics and neighborhood analysis** | Draw or move an area; update demographics, housing distributions and 3D built-form themes; compare construction changes | Census blocks, economic units and facilities; additionally live-tested cadastral construction geometry and metadata for 2017–2026 built-area changes | Align block/lot identifiers and dates; validate field meaning and coverage; complete bounded acquisition for a demonstrator |
| **Access to everyday services** | “Which areas have poor access to schools, healthcare or other facilities?” Reachability map and service-gap report | Facilities and census geography | Validate facility categories, completeness and operating status; add a routing service/network; account for population only at supported resolution |
| **Hazard exposure and resilience analysis** | Switch hazard scenarios, inspect multidimensional neighborhood profiles and calculate exposed population/infrastructure where inputs overlap | Flood-depth polygons live sampled; cataloged flood velocity/hazard scenarios; national seismic service; census/facility geometry | Match locations and model editions; distinguish exposure from vulnerability; document composite-index methods |
| **Agricultural and land-suitability analysis** | Select a region, switch crop-suitability themes, compare suitable area and environmental constraints | Live-sampled cacao suitability polygons; many additional crop themes in the catalog; weather observations and road geometry | Respect source map scale; inspect updated editions and compatible constraint layers; validate joins and aggregation |
| **Mobility and safety analysis** | Hour/date/type filters recompute H3 counts, 3D heights, totals and charts; compare periods and places | Live-sampled Palmira 2024 records and Bogotá 2015–2021 records with locations/time/categories | Distinguish event counts from victim counts; validate coordinates and reporting coverage; obtain newer sources for current claims |

These customer segments and revenue models are hypotheses. The audit establishes plausible inputs, not willingness to pay or business outcomes.

## Product direction to investigate

Working concept: a Colombian spatial-analysis workspace with reusable selection, time/category filtering, linked charts, thematic 3D, geographic aggregation and comparison. Domain modules can specialize those capabilities for urban dynamics, hazard exposure, accessibility, mobility or agricultural suitability. The candidate inputs should be chosen from the whole accessible catalog; local download status is an acquisition consideration, not a reason to exclude a service idea.

The next demonstrator should implement a complete analytical interaction from the reference: a moving/resizing selection with synchronized demographic charts, or event filters with recomputed 3D hexagons, or a footprint-based urban view with linked floor/use statistics. Cross-source exposure and construction-change analysis are additional promising combinations. Selecting a demonstrator requires comparing actual compatible coverage and interaction value, not assuming a report product or one city is the only viable outcome.

Native census blocks are the appropriate first visualization for census measures. Hexagons are an optional aggregation view when the data supports it; they must not imply fine-grained knowledge from municipality-level records. When an area cuts through census blocks, show whole-block inclusion or explicitly label an estimation method rather than presenting exact catchment population.

Delivery as commissioned applications, a hosted workspace or domain-specific products remains open. No price, demand, timeline or subscription viability has been validated by this data exploration.

## Why customers would pay

DANE offers free [census area analysis](https://geoportal.dane.gov.co/geovisores/territorio/analisis-cnpv-2018/). Its existence does not establish parity with the supplied references, and a feature-by-feature comparison of official products has not been completed. The useful product hypothesis is a coherent analytical workflow spanning compatible sources, with responsive interactions and explainable calculations.

The service should make a specific decision easier: combine compatible sources, compare candidate sites consistently, incorporate a client's own locations and costs, and deliver an understandable report with reproducible calculations. Source dates and missing inputs should be visible. Historical population and business counts cannot establish current footfall, sales, rent, exact current competition, or profitability.

## Practical implementation path

Reuse the current Python/DuckDB data workflow. Acquire a bounded, curated city bundle; preserve provenance and versions; validate geography before joining.

[MapLibre GL JS](https://maplibre.org/maplibre-gl-js/docs/) is a suitable browser map renderer. Small pilot layers can start as bounded GeoJSON. [PMTiles](https://docs.protomaps.com/pmtiles/) is an option when vector layers become large enough to benefit from tiled delivery; the format supports loading tiles from an archive through HTTP range requests. These are proposed components, not installed or implemented features.

Travel-time contours require a routing source in addition to demographic data. For example, the documented [Mapbox Isochrone API](https://docs.mapbox.com/api/navigation/isochrone/) accepts walking, cycling and driving profiles and returns reachable-area contours. Provider coverage, terms, cost and route quality would be checked for the pilot. A distance circle must not be labelled a 15-minute travel area.

## Readiness boundaries

- Most geo inputs are catalog/schema/sample records, not complete local feature collections.
- Census 2018 measures, CNUE 2021 business counts and MGN 2025 geometry describe different things and dates. Equal row counts do not prove a join; new geometry does not update older statistics.
- Public facility records do not by themselves establish that a facility is currently open or has available capacity.
- Some ICDE metadata explicitly contains reuse/commercial-use restrictions; verify the terms of selected layers rather than assuming a uniform license.
- WMS rendering is useful as visual context but cannot substitute for feature-level evidence in counts or spatial overlays.
- Live count/sample access is proven only for the tested endpoints and filters. Full download completeness, coordinate validity, topology, performance, report accuracy and deployment remain future validation steps.

## Evidence files

- `summary.json`: inventory counts and scope.
- `dane-layer-inventory.json`: all 2,828 layer URLs, field definitions, sample/geometry counts and historical errors; no feature values copied.
- `dane-service-inventory.json`: 550 service identities and capture dates.
- `socrata-geo-candidates.json`: 626 schema-based candidates.
- `icde-candidates.json`: 110 keyword-selected service locators for further review, not certified coverage.
- `live-layer-probes.json`: initial live metadata/count/sample receipts and hashes.
- `adapted-layer-probes.json`: retained HTTP 403 observations from the default-client attempt.
- `adapted-layer-probes-with-client.json`: corrected municipality filter and successful object-ID method, with receipts and hashes.
- `profile_geo.py`, `probe_layers.py`, `probe_adapted.py`: focused exploration scripts. `profile_geo.py` regenerates the DANE inventory and base summary; the cross-source summary fields were added during this exploration.

Original inputs remain unchanged. Existing untracked opportunity-audit files were preserved.

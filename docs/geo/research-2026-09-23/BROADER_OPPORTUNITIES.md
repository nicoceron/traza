# Colombian spatial-analysis service: broader opportunity assessment

Explored 2026-09-23. This assessment follows the [review of five reference videos](REFERENCE_REVIEW.md). It includes metadata-only sources and cataloged datasets absent from the existing full-download manifest. No application or production dataset was deployed.

## What the service could do

The references suggest a shared analytical workspace: choose an area or location, adjust time/categories, and see the selected geometry, totals and distributions recompute together. The same interaction can support several services rather than limiting the product to location reports.

| Candidate service | Concrete analytical interaction | Relevant inputs and current evidence |
|---|---|---|
| Urban dynamics | Move a selection across neighborhoods; update age/housing profiles and floor/use distributions; compare built-area change over time; switch 2D/3D themes | DANE census and economic-unit layers from the initial checks; cadastral construction footprints/floors/height live sampled; built-area-change schema advertises 2017–2026 |
| Mobility and safety | Adjust hour/date/severity/type; recompute H3 concentrations, extruded heights and linked charts; compare intervals | Palmira incident records live sampled; Bogotá historical crash layer counted and sampled with date range checked |
| Hazard exposure and resilience | Compare flood scenarios where their footprints overlap; summarize population, buildings and facilities intersecting a scenario; inspect component indicators and a documented composite profile | Flood-depth polygons live sampled; cataloged flood hazard/velocity for different return periods; national seismic service checked; census/facility inputs available for compatible areas |
| Environmental monitoring | Select station groups and time windows; compare rainfall, temperature and other observations; inspect temporal patterns alongside mapped catchments/settlements | National precipitation and CAM station observations live sampled; CVC observations and national air-quality fields cataloged |
| Agricultural and land suitability | Select a region; switch suitability by crop; calculate area by suitability class; compare weather and mapped constraints | Cacao suitability polygons live sampled; multiple additional crop themes in the catalog; weather and national road geometry checked |
| Accessibility and service gaps | Change travel mode/time/origin; update reachable facilities and supported demographic summaries | DANE facilities and census inputs; road geometry available, but a suitable urban walking/cycling/driving network and routing model are still needed |

These are proposed combinations. Cross-source joins, index methods, exposure totals, routing and full interactive performance were not implemented or validated. The source footprints may not overlap: Bogotá buildings must not be assumed to cover the settlements in a national flood collection. Cross-source analysis starts with coverage intersection.

## Sources outside the downloaded subset

The eleven selected Socrata IDs in `broader-source-shortlist.json` are absent from `outputs/materialized-socrata-20260827/materialized-datasets.csv`. They are already cataloged locally; that is different from having full feature data downloaded. The cadastral service locators were found in the sibling native-stack external registry as `tier0_metadata`. Six Socrata datasets and three ArcGIS layers were selected for bounded live checks.

### Building geometry and urban change

[Catastro construction layer](https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/catastro/construccion/MapServer/0):

- Live count: **2,422,230 construction records**. This is a service row count, not a validated count of distinct physical buildings.
- Polygon geometry; fields include `CONNPISOS` (floor count), `CONALTURA` (height), `CONELEVACI` (elevation) and a lot identifier.
- A bounded three-feature query returned geometry and non-null floor/height/elevation fields for all three. Non-null values do not establish measurement quality across the layer.
- This supplies a direct path to reference-like footprint extrusion and floor-count themes. Building condition/ownership from the reference are separate attributes that have not been established in this layer.
- The [official construction object catalog](https://www.ideca.gov.co/sites/default/files/CO_Construccion_MR.pdf) documents these attributes. Units, measurement methods and sentinel values need checking before presenting accurate physical heights.

[Built-area change by block](https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/catastro/variacionareaconstruida/MapServer/1): metadata describes 2017–2026 and exposes initial/final constructed area, absolute/percentage change and period. Metadata loaded, but both live count and sample queries timed out. It remains a concrete candidate, not a successfully acquired time series.

[Weighted floors by block](https://www.ideca.gov.co/recursos/mapas/numero-de-pisos-ponderado-por-manzana) is a different layer from individual building floors. The catalog lists an update of 2026-01-01. Additional registry locators include residential/commercial built area, predominant use, cadastral valuations, lots, blocks and density. They were identified, not all individually probed.

### Flood scenarios and broader hazards

[Flood depth, 100-year return period, 79 settlements](https://www.datos.gov.co/d/68kh-mum7) (`68kh-mum7`):

- Catalog describes a 1:2,000 flood-depth map; the live sample returned three MultiPolygon records with non-null depth attributes.
- Last row-update metadata: 2025-07-30. This timestamp is not the observation/model date.
- The broader catalog includes depth, velocity and hazard layers for 2-, 10-, 20-, 50- and 100-year return periods. Some collections cover 79 settlements, others 35, 25 or 36. They cannot be compared as if all were a single matched scenario set.
- A useful workflow would identify matched geography/model versions first, then let users compare the exposed area and intersecting assets across published scenarios. This would consume existing modeled outputs; it would not constitute a newly validated flood simulator.
- The selected flood metadata contains a generic sensor-data clause alongside a polygon-map description. That inconsistency requires consulting the owning source documentation before adopting its methodology or terms.

[SGC national seismic hazard service](https://srvags.sgc.gov.co/arcgis/rest/services/Amenaza_Sismica/Amenaza_Sismica_Nacional/MapServer) responded and lists hazard, seismic-source and PGA layers. Feature extraction and analytical suitability were not tested. A CVC vulnerability-service web fetch returned HTTP 403; its catalog entry alone is not proof of current accessible features.

### Time-resolved environmental observations

- [National precipitation](https://www.datos.gov.co/d/s54a-sgyg) (`s54a-sgyg`): source describes ten-minute station observations. Live sample returned observation timestamps and latitude/longitude for three rows. Metadata reports its rows updated **2026-09-23**, showing an actively updated source beyond the downloaded selection. This is not proof of each station's freshness or data completeness.
- [CAM hydrometeorological stations](https://www.datos.gov.co/d/2jrp-f4m5) (`2jrp-f4m5`): schema covers rainfall, water level, temperature, humidity, solar radiation, wind and pressure. Three sampled records contained station coordinates and timestamps. Row-update metadata is 2026-05-15.
- [CVC station observations](https://www.datos.gov.co/d/avya-p282) (`avya-p282`): catalog fields include station, time, coordinates, parameter, value and units; not live sampled in this pass.
- [Air quality in Colombia](https://www.datos.gov.co/d/g4t8-zkc3) (`g4t8-zkc3`): catalog includes station coordinates, measurement interval, pollutant code, concentration and units; not live sampled in this pass. Source-specific terms and measurement definitions need review before commercial incorporation.

Station measurements support linked maps/time series. Continuous neighborhood surfaces or population exposure estimates would require additional modeling and validation; they are not automatically present because stations have coordinates.

### Agricultural suitability and network context

[Cacao suitability](https://www.datos.gov.co/d/jdjx-qer4) (`jdjx-qer4`) returned three MultiPolygon records with non-null suitability and area fields. The source describes a 1:100,000 model incorporating physical, socioecosystem and socioeconomic criteria. Row-update metadata is 2020-09-10. Its scale supports regional screening; precise parcel-level suitability would exceed the checked evidence.

The catalog also includes crop-specific suitability for maize, rice, pineapple, potato, soybean, passionfruit and other uses. Those offer thematic comparison candidates, subject to model/edition compatibility.

[National road network](https://www.datos.gov.co/d/ie7y-asdn) (`ie7y-asdn`) returned three MultiLineString records; row-update metadata is 2026-09-19. Its description concerns national roads. It is contextual network geometry, not proof of complete urban pedestrian routing topology, speeds or restrictions.

### Crash events suitable for reference-style filtering

- [Palmira road incidents](https://www.datos.gov.co/d/sjpx-eqfp) (`sjpx-eqfp`): source description specifies **2024**, although metadata was updated in 2025. Live samples contained class, date, hour and coordinates. Schema also has victim attributes, so event uniqueness and victim/event grain must be resolved before counting incidents.
- [Bogotá historical incidents](https://services2.arcgis.com/NEwhEo9GGSHXcRXV/arcgis/rest/services/HistoricoSiniestros/FeatureServer/0): live count **209,861 records**; aggregate date range **2015-01-01 to 2021-12-31**. Three sampled records returned point geometry, date, hour, severity and class. Suitable for a historical analytical demonstration; a current dashboard requires a newer source.

## Product assessment

The strongest direct reference matches established here are building-footprint analysis and time/category-filtered incident exploration, alongside the previously checked demographic inputs. Flood, weather and crop-suitability sources broaden the opportunity considerably and should remain in the service exploration even though they were not fully downloaded.

For a demonstrator, evaluate complete interactions rather than accumulating layer toggles: one spatial/time selection should drive every displayed total, chart and map. Possible extensions include compatible cross-source exposure calculations, period comparison and transparent composite indices. Do not label an attractive extrusion a calibrated digital twin or a weighted score a predictive model without the corresponding methods and validation.

The exploration has not established buyer demand, pricing, a city restriction or a preferred business model. A commissioned WebGIS service, hosted analytical workspace and specialized domain tools remain plausible product directions.

## Evidence and reproducibility

- `REFERENCE_REVIEW.md`: observed recording interactions, approximate timestamps and source-claim boundaries.
- `broader-external-candidates.json`: overlapping keyword-routed external metadata candidates. Keyword counts are not unique datasets or validated thematic coverage.
- `broader-socrata-candidates.json`: 122 title-routed metadata candidates; contains false positives such as financial insurance claims and is not an approved dataset list.
- `broader-source-shortlist.json`: eleven selected schemas with full-download-manifest status.
- `broader-live-probes.json`: ArcGIS metadata, counts, bounded sample profiles, date aggregates, HTTP receipts, hashes and failures.
- `broader-socrata-live-probes.json`: six live metadata/sample profiles and response hashes. No sampled incident addresses, personal attributes or feature values were retained.
- `probe_broader.py`, `probe_broader_socrata.py`: bounded public-source probes. The ArcGIS queries follow the [documented query API](https://developers.arcgis.com/rest/services-reference/enterprise/query-map-service-layer/). Socrata probes use the existing public resource endpoints, three-row limits and the repository's metadata/audit pattern.

All source archives and the pre-existing opportunity audit remain unchanged. These artifacts document research, not full data acquisition or a working product.

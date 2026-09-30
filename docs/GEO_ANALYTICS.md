# Geo Analytics (pending review)

`/geo` is a separate analyst-console service with **Explorar mapa** and
**Pendientes de revisión** tabs. It is reachable from the sidebar, command
palette and home screen. The service is exploratory and marked **Servicio en
revisión**; loading a map does not approve a source or complete its ingestion.

## Working analyses

| View | Published source | Interactive analysis |
| --- | --- | --- |
| Population and housing | DANE CNPV 2018 integrated census blocks | Move/resize a circle; recompute population, households, age, sex and housing distributions; 2D/3D population rendering. |
| Constructions | Catastro Bogotá, construction layer 0 | Real footprint extrusion, minimum-floor filter, floor distribution and height availability. |
| Road records | Palmira 2024, Socrata `sjpx-eqfp` | H3 resolutions 8–10, date/hour/class filters, optional circle selection, synchronized histograms and 3D cell counts. |

The census selection includes entire blocks whose Turf vertex-mean center lies
inside the circle. It does not allocate population to the exact intersection.
Population remains **2018**, regardless of the retrieval date. Published positive
construction heights take precedence; otherwise floors × 3 m is explicitly
schematic. Construction records are not guaranteed unique physical buildings.
Crash heights are relative to the visible maximum. Counts represent source rows,
not deduplicated events, unique victims, risk scores or predictions. Null values
remain missing; observed zeros remain zero. The exported JSON contains the
source receipt, filters, method and aggregate indicators, not raw source rows.

The reference interaction patterns were reviewed at
[Vahidi's demographics dashboard](https://mohammadvahidi.com/webgis/2735/) and
[Chicago crash dashboard](https://mohammadvahidi.com/webgis/chicago-urban-traffic-crash-dashboard/).
This release implements the three analyses above. It does not claim to implement
resilience modeling, isochrones, predictive safety analysis or a complete digital twin.

## Full inventory and review semantics

The generated queue preserves **121,714 distinct source-foundation resource
identities**, including datasets, layers, services, metadata and historical
references. These are not 121,714 independent usable datasets. The current
projection flags **40,042 geo candidates** using spatial fields, geospatial
catalog kinds and thematic terms. This classification is a discovery aid, not
semantic validation. **Todo el inventario** includes records without these signals.
Current resources with spatial evidence appear before historical references.

Download status is independent of review:

- **Descarga registrada**: 213 records with `materialized_snapshot.available=true`.
- **Sin descarga completa**: 8,177 records explicitly marked `available=false`.
- **Descarga por confirmar**: 113,324 records without that evidence. This does not
  assert that no copy exists elsewhere.

These counts cover the entire inventory, not just geo candidates. Every record
starts at `pending_review`. Search, topic, download and pagination filters expose
the queue; there is no automatic approval or download operation. This projection
is separate from the existing tenant case-review workflow. Approval persistence
and additional analytical adapters remain future work.

Regenerate from the existing release ledgers at repository root:

```sh
python3 scripts/build_geo_review_catalog.py
```

The deterministic gzip and manifest live in
`releases/native_stack_r1/data/geo-analytics/`. The manifest binds all input hashes
and the output hash. The BFF verifies the output hash before serving any page.
Only public metadata is copied; sample values, source row payloads and credentials
are excluded. Identical inputs and generator logic produce identical artifacts.

## Delivery and limits

`api/cpdi-geo.js` is a same-origin, read-only BFF using fixed official hosts and
field allowlists. It accepts GET/HEAD and bounded query parameters only. Catalog
pages stream the gzip on the server and return at most 40 records. No browser
loads the full catalog.

Polygon queries first enumerate object IDs for a bounded envelope and then
fetch every ID in batches, at most two pages concurrently per query. Small ID
batches avoid the provider's URL-length ceiling. IDs, counts and transfer-limit flags are reconciled.
A selection extending beyond the loaded envelope suppresses totals and automatically
loads its new location after a short debounce. With selection disabled, panning
outside the loaded envelope loads the new map center. Census queries cover
Colombia; construction queries cover Bogotá, including its published southern extent.
An over-dense area or incomplete response
fails rather than silently truncating. The current caps are 10,000 polygons,
6,000 road records, 8 MB per upstream response, 4 MB for the outgoing JSON and
55 seconds for an entire source operation. Four unique queries may run at once;
eight completed results are cached for ten minutes per process.

OSM raster tiles use ordinary browser requests, attribution and cache semantics;
there is no offline prefetch. See the
[OSM tile policy](https://operations.osmfoundation.org/policies/tiles/).
MapLibre, Turf and H3 load in the lazy Geo route. Vercel includes only the new
public catalog artifacts with this function; the Docker web image includes the
same adapter/artifacts. Deployment remains a separate operation.

Local run:

```sh
cd apps/web
NEXT_PUBLIC_CPDI_API_BASE_URL=https://api.cpdi.test NEXT_PUBLIC_CPDI_RELEASE_ID=geo-local npm run build
PORT=3018 node server.mjs
```

The Geo sources work directly through their public adapters. The existing sidebar
core-API health indicator can be unavailable without a configured core backend.

Validation: `npm run typecheck`, `npm test` in `apps/web`, and Ruff for the catalog
generator. Geo-specific tests cover H3 count preservation, missing values,
composed filters, envelope coverage, schematic heights, source allowlists,
complete pagination, unstable/incomplete responses and non-downloaded inventory.

## Rendering and freshness correction (23 September 2026)

The original donut charts were blank: the shared tree-shaken ECharts runtime
registered bar/line series but omitted `PieChart`. It now registers pie charts,
keeps the chart instance during option changes, and has a regression test that
renders actual SVG arcs using that runtime. Map dragging publishes the selection
each animation frame; a second draggable marker resizes the circle in 50 m steps,
with the slider and keyboard controls using the same range. Active dragging does
not reset the marker position on React updates. Newly selected areas load automatically. The initial
Bogotá-only restriction on national census queries was removed.

Each active view now shows its observation/content date separately from retrieval.
The census is explicitly historical. IDECA reports **30 November 2025** as the
[construction content date](https://www.ideca.gov.co/recursos/mapas/construccion)
and links the exact service used by the adapter.

The review tab also lists these newly verified references, separately from the
original inventory counts. They are **not yet analytical adapters**:

- [DANE municipal projections](https://www.dane.gov.co/index.php/estadisticas-por-tema/demografia-y-poblacion/proyecciones-de-poblacion), edition 8 August 2025, covering 2018–2042 including 2026 estimates.
- [SDP Bogotá projections](https://datosabiertos.bogota.gov.co/dataset/proyecciones-y-retroproyecciones-de-poblacion-2005-2035), catalog/content date 14 May 2025. Verify the individual locality/UPZ files and corresponding boundaries before integration.
- [DANE MGN 2025 blocks](https://geoportal.dane.gov.co/mparcgis/rest/services/MGN2025/Serv_CapasMGN_2025/MapServer/215), newer geometry/codes without population fields.
- [Bogotá mobility first half 2026](https://observatorio.movilidadbogota.gov.co/publicaciones/infografias/2026-sem-i-siniestralidad-vial), a verified aggregate publication; a usable georeferenced event dataset still needs validation.

The review tab has a dedicated **Publicaciones viales de Bogotá · 2025–2026**
section, linked directly from the crash-map freshness notice. It groups the
[2025 annual publication](https://observatorio.movilidadbogota.gov.co/publicaciones/anuarios)
with direct PDF and Excel links, and the first-half 2026 publication with its
official infographic. All three file endpoints returned HTTP 200 with the
expected content types on 23 September 2026. These are available publication
links; their contents have not been ingested as map events. The 2026 entry is
grouped here instead of being duplicated among the other newer references.

A projection year, publication date, geometry edition and observation date are
different quantities. None of these references turns 2018 block counts into
observed 2026 population.

## City-scale delivery assessment (pending implementation)

Official count-only queries on 23 September 2026 returned **43,408 Bogotá census
blocks** (`DPTO_CCDGO='11'`) and **2,422,230 construction records** (the complete
Catastro layer, `where=1=1`). Both services advertise 2,000 records per page.
Counts are source records, not a count of unique buildings or usable geometries.
These checks did not download either full dataset.

The current bounded live adapter is a preview implementation. The recommended
city-scale path follows the existing selective-materialization architecture:

1. Ingest one named city/source revision in resumable, reconciled batches, retaining
   source receipts and a completeness manifest. Partition census by DIVIPOLA;
   retain Catastro's city-wide scope and spatial partitions for its large geometry.
2. Store the revision in the existing object-store/Parquet/DuckDB stack. Keep full
   geometry and attributes on the data node, outside the web image/BFF memory.
3. Serve simplified/vector tiles for display and query the retained data for
   selection totals. Tiles are a rendering representation, not the basis for
   deduplicated counts or partial-view population totals.
4. Refresh revisions independently of map gestures, publish a complete revision
   atomically, and show its data date and completeness in the UI.

This supports entire cities without sending millions of polygons to every
browser or repeatedly depending on the public API during a drag. It is not
implemented by raising the present 10,000-feature/4 MB response limits. The
existing 300 GiB pilot storage ceiling is documented capacity, not a current free
space measurement; deployment requires measuring available space and representative
geometry bytes. See [pilot operating profile](PILOT_OPERATING_PROFILE.md) and
[selective materialization](demo/DEMO_SCOPE.md).

## Local verification of the interaction correction

On 23 September 2026, actual browser pointer drags moved and resized the circle
in census 2D and construction 3D views. Census edge drags changed 500 m to 800 m
and then 250 m while preserving the center. The 800 m selection crossed the old
envelope and automatically returned 145 selected blocks after loading its new
area. A construction center drag beyond its old envelope automatically loaded
7,408 source rows and selected 2,696 construction records at 500 m. A subsequent
keyboard radius change to 550 m selected 3,272 records. Both donut charts rendered
SVG paths visibly; 2D/3D switching preserved the selection.

Typecheck, production build, 48 Node tests and 212 Vitest tests passed. These are
local checks, not deployment or physical touch-device evidence. One initial
Catastro request failed transiently and succeeded on retry; public-source
availability remains a limitation until retained city snapshots are implemented.

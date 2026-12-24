# geo

`crates/geo`, port 3913, migrations `p05_0054`–`0055`, `messages/geo.tsv`, `e2e/tests/geo.spec.ts`.

People come here to look at a part of a city: **who is around this corner, what is near, what
could happen to this ground?** Old screens: `apps/web/src/screens/GeoScreen.tsx`,
`components/{GeoAnalysisMap,CityBriefPanel,DepartmentBriefPanel,GeoSourceFreshness,
GeoRefreshHistory,GeoReviewCatalog}.tsx`.

## Operations (6)

`geo.` catalog hexbins selection tile. `geo_briefs.` save preview.

## Pages

`/geo` (`?tab=review|map&city&layer` keep working). The map is the page: city and layer on the
side, a legend that explains the units and the date, click or draw an area to read what is inside
in words and figures, save it to a case. The same reading exists as a table without the map, for
keyboards, screen readers and printing. Another tab shows the catalogue of layers with their
freshness and history.

MapLibre GL JS is vendored as a static asset of this crate and loaded only here (pinned version,
licence file beside it; take it from `apps/web/node_modules` or the npm registry, not from a
CDN). The page has its own small script file. No base map from a third party: draw our own quiet
base from the geometry we ship (municipality outlines, water, main roads if a layer has them). The
content policy allows only our own origin; `worker-src blob:` is open for MapLibre.

## Old files

`cpdi_geography/`: city_layers, city_build, city_service, city_refresh, city_population,
city_integrity, city_durability, geometry. `lakehouse/geo_layers`. `ops/runtime/`: geo_city,
geo_integrity, geo_population. `contracts/`: geo_city, geo_briefs, geo_capabilities, geo_integrity,
geo_refresh. `api/`: geo_routes, geo_brief_routes, geo_capability_gate. `reports/geo_briefs`,
`api/cpdi-geo.js`, `releases/native_stack_r1/data/geo-analytics/`.

Tiles are Mapbox vector tiles written in Rust (a small encoder is fine), hexagons are H3 through
`h3o`. Layers live in the lake as tables with geometry in a compact form and an index that answers
a bounding box quickly; decide the shape and document it in the crate. Building a layer from its
source files is a function the locked downloader can call later. Samples: two small invented
neighbourhoods placed over Bogotá and Medellín, enough for every layer type to draw something.

## Others need from you

`Hooks::show` for a saved area, `places` are in `territory`.

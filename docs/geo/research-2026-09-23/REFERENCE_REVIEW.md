# Reference review — demonstrated interactions

Reviewed 2026-09-23. The five embedded recordings below were played, paused and scrubbed in the browser. This documents visible recorded behavior, not hands-on validation of the underlying applications or their calculations. The user's two screenshots were also inspected.

## Demographics and housing

[Project page](https://mohammadvahidi.com/webgis/2735/) · [Embedded recording](https://www.linkedin.com/embed/feed/update/urn:li:ugcPost:7410781911205212160?compact=1)

Inspected frames at approximately 0, 5, 10, 12, 15, 20, 25 and 27 seconds of the 30-second recording.

- A circular analysis area has movable center and radius handles. Moving/resizing it changes the selected blocks and displayed population.
- Linked charts show male/female totals and shares, an age-sex pyramid, literacy/illiteracy and housing-area distributions.
- The topic menu also exposes male/female employment, housing-unit type, building structure and building materials. Their detailed outputs were not all demonstrated in the inspected frames.
- Clear-circle, population-density and parcel-visibility controls are visible; those controls were not tested directly.

Product requirement: selection defines a shared analytical subset. Geometry, totals and distribution charts must update together. A circle clipping a census block requires an explicit inclusion or estimation rule; the video does not establish its statistical accuracy.

## Chicago traffic crashes

[Project page](https://mohammadvahidi.com/webgis/chicago-urban-traffic-crash-dashboard/) · [Embedded recording](https://www.linkedin.com/embed/feed/update/urn:li:ugcPost:7349045558369579010?compact=1)

Inspected approximately 0, 5, 15 and 24 seconds of the 30-second recording.

- Extruded hexagons encode reported incident concentrations through height and color.
- Date inputs, a dual-ended hour slider and crash-type checkboxes filter the result.
- The map, total and legend change together: the recording shows 991 for the all-day view and 87 for an 11:00–16:00 injury/tow selection.
- A hovered cell displays its count.

The project text additionally describes fetching/caching the latest 1,000 records and individual incidents at closer zoom. Those are source claims, not a demonstration that the view represents all Chicago crashes. The inspected frames did not establish the individual-incident detail workflow.

Product requirement: spatial aggregation after time/category filtering, synchronized legend and totals, and drill-down to the underlying records where appropriate.

## Crime and H3

[Project page](https://mohammadvahidi.com/webgis/crime-data-visualization-using-h3-hexbin/) · [Embedded recording](https://www.linkedin.com/embed/feed/update/urn:li:ugcPost:7459638877419458561?compact=1)

Inspected approximately 5, 25, 49 and 71 seconds of the 80-second recording.

- H3 resolution changes with zoom: resolution 7 at zoom 9.5 and resolution 10 at zoom 13 are visible.
- Category and area filters accompany total, leading-area and leading-category summaries.
- A category selection changes the displayed total from the initial 8,000 to 45 in one recorded state.
- The color legend describes counts per cell, including a capped upper color class; exact counts remain conceptually distinct from color saturation.

Product requirement: change spatial granularity while keeping the filtered population of events and count semantics consistent. Temporal filtering is described on the page but was not visibly verified for this particular recording.

## Urban resilience and vulnerability

[Project page](https://mohammadvahidi.com/webgis/urban-resilience-and-vulnerability-webgis-dashboard/) · [Embedded recording](https://www.linkedin.com/embed/feed/update/urn:li:ugcPost:7427639101819867137?compact=1)

Inspected approximately 5, 20, 40 and 54 seconds of the 60-second recording.

- Analytical surfaces can be switched among environmental resilience, economic dynamism, spatial efficiency, social diversity and an integrated resilience measure.
- Selecting a location changes a radar chart showing its multidimensional profile.
- The source associates the application with an urban-resilience study of Damavand.

Product requirement: expose component indicators alongside a composite result, with geography-linked inspection. The recording does not establish interactive reweighting, live prediction or causal simulation; those would be additional work, not reference parity.

## Neighborhood digital twin

[Project page](https://mohammadvahidi.com/webgis/neighborhood-digital-twin/) · [Embedded recording](https://www.linkedin.com/embed/feed/update/urn:li:ugcPost:7362159566505082881?compact=1)

Inspected approximately 5, 20, 31, 40 and 54 seconds of the 60-second recording.

- Extruded footprint polygons switch thematic presentation, including building condition, floor count and ownership.
- Building-condition categories include new construction, maintainable, dilapidated, under construction and vacant land.
- Satellite/background switching and bilingual interface states are visible.
- The analysis view includes neighborhood parcel-count/share and building-quality distributions in tables.
- Map, Data Analysis, Reports and Settings navigation is visible. Report export was not tested.

The page describes energy, air-quality and traffic charts, but the inspected recording states primarily establish building-theme and statistical-table behavior. They do not demonstrate a calibrated simulation or live sensor-connected twin.

Product requirement: preserve real building geometry, link themes and filtering to analytical summaries, and let users inspect multiple scales of urban form.

## Accessibility reference

The [15-minute-city application](https://mohammadvahidi.com/15min-city/) was visually inspected earlier in this exploration. It rendered a travel-area polygon, origin marker, walking/cycling/driving choices and 10/15/30-minute options. This was not a routing-accuracy or complete interaction test. Travel time requires a routable network/model; a distance circle alone does not satisfy that behavior.

## Shared product pattern

These references demonstrate spatial selection, linked charts, temporal/category filtering, multiple geographic resolutions, thematic 3D and composite-indicator inspection. A Colombian service should be assessed against those workflows. Availability of an existing government map viewer alone does not establish equivalent analytical behavior.

Potential extensions—cross-source exposure calculations, comparisons over time, transparent configurable composite indices and scenario comparison—must be labeled as proposed functionality and validated separately.

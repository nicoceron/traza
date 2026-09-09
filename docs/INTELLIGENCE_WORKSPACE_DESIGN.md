# Intelligence workspace: product and UI direction

Decision proposal, 2026-09-04. Rendering corrections and the initial territory
organization are implemented; the larger component migration below is proposed.

This is the historical design proposal. The active product delivery sequence is
the [September 9 product specification](product/PRODUCT_STRATEGY.md), including
[screen contracts and wireframes](product/SCREENS.md).
[`PRODUCT_ROADMAP.md`](PRODUCT_ROADMAP.md) links earlier milestones. The coverage-gap branch now composes
reviewed recipes into browser decision briefs; free-form question execution,
durable collaborative cases and monitoring are still distinct remaining work.

## Product we are building

Ready-to-use software for Colombian company due diligence, territory and market
analysis, and investigations. Users choose a subject and a decision, inspect
evidence, resolve uncertainty, and produce a reusable result.

The reference businesses describe complementary capabilities:

- [Compliance](https://www.compliance.com.co/): company screening, restrictive
  lists, monitoring, APIs and auditable due diligence.
- [Álgebra](https://algebra.com.co/): statistical quality, interoperability,
  microdata and decision-oriented dashboards.
- [DatosCol](https://datoscol.co/es): extraction, OSINT, entity monitoring and
  analytical automation.

These are statements from their public websites, not verified claims of our
feature parity. CPDI's current investigation route performs rule-based planning
and catalog discovery. It does not yet execute a question through a complete
analytical job. Styling that route cannot close this functional gap.

## Recommended tools

| Layer | Choice | Reason |
| --- | --- | --- |
| Application | Keep React + Vite + TanStack Router/Query | Existing typed API and bounded query behavior already work. Next.js or Astro would not improve chart quality by themselves. |
| UI components | Adopt shadcn/ui incrementally | Consistent tabs, comboboxes, sheets, dialogs, menus, resizable panels and keyboard interactions. Build around one token system. |
| Tables | Keep TanStack Table | We already have it. Add visible sorting, column controls, pagination and selection where actions exist. |
| Analytical charts | Keep Apache ECharts | Supports time series, ranking bars, scatterplots, heatmaps and zoom; use one shared theme and SVG for ordinary analytical panels. |
| Territorial map | Keep MapLibre | Official DANE polygons already connect; add comparison/layer controls only when matching observations are available. |
| Relationships | Keep Cytoscape | Use it for evidence-bearing entity links, with a synchronized table and evidence inspector. |
| Pipeline editor, if needed later | React Flow | Appropriate for editing a workflow; unnecessary as a second entity-network renderer. |

[Refine](https://refine.dev/core/docs/) supplies CRUD, auth, access-control and
data-provider abstractions. It is worth reconsidering for a large admin module,
but duplicates much of the current client foundation and does not provide the
investigation domain or its evidence semantics.

[Blueprint](https://blueprintjs.com/) is a real alternative: an open-source UI
toolkit developed at Palantir. Prefer it if a dense desktop-only console becomes
the main priority. For this mixed analyst and decision-maker product, shadcn/ui
offers a more adaptable visual foundation with smaller incremental changes.

[AG Grid](https://www.ag-grid.com/react-data-grid/community-vs-enterprise/) is
another option for a spreadsheet-intensive workflow. Reassess when a specific
table requirement exceeds TanStack; check Community versus Enterprise features
before making paid pivoting or advanced grouping a product dependency.

Shadcn's [chart components](https://ui.shadcn.com/docs/components/chart) use
Recharts. Adopting its UI does not require adding Recharts. Style our existing
ECharts with the same tokens to avoid two chart engines for the same job.

## Local references inspected

Under `Projects/framer-html-exporter/exports-admin`:

- `reui-templates/atlas-admin`: strongest reference for the shell, access/review
  queues, audit timeline, report catalog and detail sheets.
- `reui-templates/verve-crm`: useful company record, activity timeline, task and
  investigation-board patterns.
- `shadcndashboard`: TanStack + shadcn foundation closest to our existing client.
- `evidence-dashboard18/dashboard18.webp`: inspected visual example of compact
  navigation, restrained typography and a dense working table. Its hospitality
  subject matter is irrelevant to CPDI; its information density is useful.

Atlas and Verve explicitly ship mock data and non-functional authentication.
They are visual references, not replacement applications or verified connectors.
Their bundled license allows use in applications under a valid ReUI license but
prohibits publishing substantial template code in public repositories. No
premium source or demo data was copied into CPDI in this change. Component reuse
must retain applicable license notices and follow the purchased terms.

## Workspace organization

| Workspace | Main task | Main surface | Output |
| --- | --- | --- | --- |
| Overview | Decide what needs attention | Recent cases, real alerts, running work and saved reports | Resume a task |
| Companies | Evaluate a supplier or counterparty | Identity header, findings, finances, procurement and relationships | Cited company dossier |
| Territories | Compare locations and sectors | Shared filters, summary, trends, ranking and map | Comparable territory brief |
| Investigations | Answer a bounded question | Subject/period/scope, job stages, evidence table and relationship workspace | Reviewed finding/report |
| Monitoring | Track changes | Watchlist, last successful check and new evidence | Reviewable alert |
| Reports | Reuse and share decisions | Saved versions with scope, author/review and evidence | Reproducible export |
| Sources, secondary | Inspect coverage | Searchable catalog and connector status | Trace a result or identify a gap |

A desktop investigation should have three coordinated regions: a narrow case
outline on the left, a central evidence table/map/graph, and a collapsible source
inspector on the right. Selecting a row or edge updates that inspector without
losing the subject, filters or current view. A readable status strip shows whether
the work is fetching, joining, awaiting review or finished. Those states must
come from a persisted job, not a frontend animation.

Use compact 28–34px page titles, a restrained accent, tabular numbers and quiet
surface boundaries. Reserve red/amber for a defined status. Put source date,
geographic scope and units next to the claim. Technical release hashes belong in
diagnostics, not the primary navigation. Light content with a dark sidebar is
the proposed default; maps and graphs can remain dark. Final palette is an
independent user preference.

## Chart rules

- GDP: distinguish real growth from nominal level; show provisional years.
- Sector composition: sorted horizontal bars, percentages and full labels in
  tooltips. A sector share does not by itself measure demand.
- Population and poverty: period-aligned series with observed/projection status.
- IPC: separate national and city estimates; preserve monthly versus annual units.
- Financials: named series with source currency/scale, straight segments between
  observations, and a supporting table.
- Relationship graph: encode relationship type and review status, and expose
  evidence on selection. Connection alone is not misconduct.

## Implementation sequence and acceptance

1. Repair rendering and organize the current territory view. Verify actual
   polygons, map selection, all sector/IPC bars, responsive sizing and fallbacks.
2. Adopt the shared component/token system and shell. Port navigation, filters,
   table controls, details and command search while retaining the API contracts.
3. Finish Company 360 as a work surface: source coverage matrix, evidence
   inspector, sortable relationships, clear matches/review, cited report.
4. Add territory comparison: same metric, year, units and territorial level;
   rankings and side-by-side explanations with evidence.
5. Implement persisted investigations: bounded job submission, progress,
   cancellation, result/evidence retention and scratch cleanup. Source discovery
   alone must never mark the job complete.
6. Expose monitoring and saved reports once their scheduling, persistence and
   ownership actually exist. Keep unsupported controls out of the working flow.

Acceptance uses live data and user journeys: choose a company, inspect a finding,
open its evidence, navigate its network, produce a dossier; select/compare
territories with consistent periods; run a bounded investigation and verify its
result plus cleanup. Check desktop and narrow-screen layouts, keyboard access,
empty/error states and back navigation.

The resource model stays the same: Pegasus stores shared indicators and durable
evidence; on-demand retrieval loads relevant partitions; temporary processing is
cleaned. UI components and interactive charts run primarily in the browser. This
proposal requires no additional always-on analytics server.

## Rendering defects fixed in this change

MapLibre 6 requires a separately bundled worker. The production build omitted
it and tried to load a nonexistent sibling asset. The correction follows the
[official Vite integration](https://maplibre.org/maplibre-gl-js/docs/): import
`maplibre-gl-worker.mjs?worker&url` and call `setWorkerUrl` before creating a map.
Resize, load/selection races and visible error state are handled in the component.

The modular ECharts runtime registered only LineChart while territory options
requested bars. Registering BarChart restores sector composition and IPC division
plots. A server-rendered regression test checks actual bar geometry, and a built
server test checks the worker exists and is served as JavaScript. These failures
show why a chart container or HTTP 200 cannot be treated as visual acceptance.

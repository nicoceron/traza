# CPDI: self-service Colombian intelligence

Current product/design direction: [Colombian intelligence workspace](product/PRODUCT_STRATEGY.md),
with [competitive research](product/COMPETITIVE_RESEARCH.md),
[80 requirements](product/REQUIREMENTS.md), [40 target screens](product/SCREENS.md),
[future-source architecture](product/SOURCE_PLATFORM.md) and
[delivery gates](product/DELIVERY.md). This September 9 research-led plan
supersedes conflicting future priorities below, not historical acceptance.

The earlier roadmap below records the September 5 direction and subsequent
incremental notes. Its milestone boundary column contains historical states;
use [current delivery](PRODUCT_DELIVERY_2026_09_09.md) for deployed capability.
Inventory and test counts are not a measure of product completion. Work remains
on `codex/coverage-gap-resolution`.

## Outcome

A decision-maker should be able to select a company, territory or business
question and get a useful, reviewable answer without hiring us to build a
custom pipeline. A complete workflow has explicit scope, executable sources,
validated joins, meaningful observations, evidence, unanswered questions and a
reusable report. The catalog stays in **Explore sources**, not the main product.

The reference businesses overlap; it would be wrong to describe all three as
consultancies without software. Their current public pages advertise:

- [Compliance](https://www.compliance.com.co/): screening, batch validation,
  KYC, monitoring, roles, APIs and auditable due diligence.
- [Álgebra](https://algebra.com.co/): statistical quality, interoperability,
  microdata analysis and decision dashboards; it also describes Algebra Data.
- [DatosCol](https://datoscol.co/es): extraction, OSINT, analytical agents and
  knowledge capture.

Those are vendor descriptions, not independently tested capabilities, licensed
data sources or evidence that CPDI has parity. We productize the repeated
decision workflows, not every bespoke consulting service or unsupported claim.

## One engine, three customer products

| Product | Customer input | Useful output | Important boundary |
| --- | --- | --- | --- |
| Counterparty intelligence and screening | Company/NIT; later approved person checks | Identity candidates, finances, procurement, source findings, relationships, review queue and dossier | No name-only identity merge; unavailable checks are not negative results or clearance |
| Territory and market intelligence | Locations, industry/product and period | Comparable economic/demographic context, public purchasing, supply/price indicators, opportunities to investigate and a brief | Production, registrations and procurement are different proxies, not proof of customer demand |
| Guided investigation | Business question and explicit scope | A bounded plan that actually executes supported tools, gathers evidence, exposes gaps and creates a reviewable result | Unsupported questions must remain unanswered; catalog matches are not answers |

Batch screening, saved cases/reports, alerts and APIs are shared product layers,
not a fourth separate data engine. Organization screening comes before natural
persons and customer-supplied KYC documents.

## Delivery order and definition of done

Current delivery update: [search, market briefs and retained-data provisioning](PRODUCT_DELIVERY_2026_09_09.md).
The owner now requests functional product delivery alongside source completion.
Reviewed projections may ship while unresolved resources stay explicitly blocked;
there is no requirement to falsely approve every source before serving a useful
question. [Underused data priorities](UNDERUSED_DATA_PRODUCT_MATRIX.md) bind the
next additions to actual fields, units, populations and evidence.

Historical priority on 2026-09-05 was **finish the source foundation first**.
That priority paused new customer-feature work pending inventory reconciliation,
exact resource/field bindings and explicit semantic/access dispositions.
The evidence requirements remain; the blanket feature pause is superseded.
Catalog completeness is not semantic readiness.
The acceptance contract and batch evidence are in
[SOURCE_FOUNDATION_CONTRACT.md](SOURCE_FOUNDATION_CONTRACT.md).

| Milestone | Work | Acceptance | Current boundary |
| --- | --- | --- | --- |
| 0. Complete source foundation | Reconcile every known inventory, recover actual distributions/layers, bind observed fields to exact source keys, review meanings/units/grain and test retrieval/join contracts | Exact resource accounting, pinned evidence and field coverage; explicit unresolved/access-blocked resources; no whole-layer completion while any eligible dataset remains unmapped | In progress. Separate DANE inventories and ICDE distributions must be reconciled, not treated as already covered by Socrata. Four executable projections are not whole-dataset semantic approval |
| 1. Decision-to-result workflows | Join the existing company, territory and bounded analysis tools into guided briefs; expose supported and unanswered parts | User chooses scope, runs real sources, inspects a claim and evidence, exports, cancels and handles a source failure without false success | Working components exist; new aggregate/comparison code is branch-only. Browser brief composition is not a durable server case |
| 2. Counterparty coverage | Organization-only on-demand discovery/refresh, source-by-source screening integrations, ambiguity review and freshness | Exact identifier bridge; positive/negative/ambiguous/unavailable scenarios; results cite checked list/version/date and retained evidence | Branch adds bounded Supersociedades name/NIT discovery and OFAC organization primary/strong-alias candidates. Neither is universal company lookup or complete screening; PEP/judicial/media/ownership remain missing |
| 3. Market breadth | Executable sector/product definitions and reviewed CIIU/UNSPSC/product crosswalks; geographic/year comparators; selected trade/labor/price sources | Same unit, statistical universe, reference period and geography; no silent proxy substitution; replay against pinned revisions | More source profiles exist than executable recipes. Five recipe views use three datasets, not the whole inventory |
| 4. Durable collaboration | Authenticated cases, report versions, saved queries, review decisions, comments, provenance and HTML/PDF generation through existing services | Tenant/role isolation, restart persistence, immutable evidence and report replay; approve/reject has a real audit trail | Branch now saves/reopens tenant cases and analyst-submitted source notes through real P05 persistence; not certified reports, reviewed relationship decisions or SSO |
| 5. Batch and monitoring | Bounded upload/deduplication, progress/retry/cancellation; watchlists, revision diffs, alerts and acknowledgement | Resumable idempotent batches; no cross-tenant leakage; only meaningful new evidence alerts; delivery receipts | Dagster can orchestrate work; that does not make the customer-facing monitoring workflow finished |
| 6. Customer release | Coordinated API/web promotion, representative scenarios, access/tenant limits, source terms and operational acceptance | Real browser/API/provider/persistence checks; measured latency/cost; accepted security and release gates | LAN pilot, no production-parity claim. Backups/governance remain explicitly deferred by the owner, not silently passed |

The order is a dependency guide, not an excuse to delay real source work until
every screen is finished. Each slice must close a customer-visible gap and name
what it still cannot answer. No success metric based on number of charts, tabs,
connectors listed or tests alone. No percentage-complete invented from these rows.

## Architecture and cost rules

Keep the existing React/Vite/TanStack application, ECharts, MapLibre and
Cytoscape; Python/FastAPI/Pydantic, Dagster and bounded DuckDB/lakehouse services.
Do not replace them with another dashboard or orchestration framework unless a
measured requirement cannot be met. No giant trained model is required for this
roadmap: deterministic query/identity/statistics produce facts; an optional LLM
may propose a plan or explain cited outputs, never invent evidence.

- Keep source metadata and executable coverage contracts.
- Share revision-pinned common DANE/BanRep/SIPSA and reference data across users.
- Fetch only the selected source partitions/aggregates; reuse matching requests.
- Validate schema, grain, units, identifiers, periods and geographic versions.
- Retain source receipts, evidence and reviewed outputs; remove scratch work.
- Keep public aggregate cache state separate from future tenant-private inputs.
- Keep existing Pegasus state readers co-located with its retained local data;
  keep Thinker light. No new daemon, paid service or full-catalog ingestion is
  needed for the current guided-brief slice.

## Data/ontology workstream (continuous)

All catalog entries remain discoverable. Promotion is separate: discovered →
access tested → content profiled → semantic mapping reviewed → join tested →
executable workflow → live accepted. Store failures and missing access rather
than guessing. Common names and identical schemas do not prove common entities,
records or semantics. Revalidate currency/scale, temporal validity and evidence
before using a proposed relationship in a conclusion.

The earlier 6,036 unknown-domain entries, 150 partial and 10 blocked historical
profiles remain a review queue, not useless data or universally resolved data.
Prioritize review by the product question it unlocks while retaining coverage of
the complete inventory. The 108 individual/20 combined proposals are hypotheses,
not shipped functionality.

## Previous slice: a bounded decision brief (superseded priority)

Compose reviewed procurement-market, agricultural-supply and tourism-registration
questions into sequential, allowlisted reads and one export. At most two
departments and four recipe reads; no arbitrary SQL/URL or automatic industry
filter from prose. Show real completion/error/cancellation per read, keep partial
results, require matching comparison scope and list unsupported decisions.

Explicitly unresolved: this does not add missing screening lists, buyer-level
SECOP concentration, demand forecasts, saved private cases or server PDF reports.
The prior buyer-identity source probe timed out; no recipe was promoted for it.
Deployment and browser verification remain distinct from source-service and
offline tests. See `COVERAGE_GAP_PROGRESS.md` for measured prior-slice evidence.

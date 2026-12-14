# Global product benchmark and implementation decisions

Research cutoff: 2026-09-11. Final direction: [product plan](FINAL_PRODUCT_PLAN.md).
This review covers the 16 global products in the supplied research and the three
Colombian references. Official documentation establishes documented behavior;
product pages establish vendor claims. Neither is a hands-on test, a licence,
measured accuracy, nor proof of complete Colombia coverage. No trials, purchases,
contact forms or authenticated vendor APIs were used.

The user-supplied [shared research](https://chatgpt.com/share/6aa4c798-57a4-83e9-8af3-dd31aa127a91)
was read as a design input. Its simulated prototype is excluded from runtime.
The company and procurement appendices below contain detailed inputs, outputs,
filters, lifecycle distinctions, API/export behavior, evidence limits, proposed
acceptance tests and exact primary-source registers—not just landing-page summaries.

## 19-product decision matrix

| Product | Documented pattern or qualified claim | Specific CPDI decision |
| --- | --- | --- |
| D&B Hoovers / Direct+ | Static lists differ from criteria-driven SmartLists; discovery, matching and enrichment are separate | Separate selected portfolios from saved queries; preserve per-row import reconciliation |
| Moody's Orbis | Financial comparison, reported/modelled data and registered/calculated ownership have different meanings | Currency/period/accounting basis gates; no missing-to-zero conversion or inferred public UBO completeness |
| LSEG World-Check | Durable provider cases, screening configuration, resolution and ongoing screening | Local/provider ID mapping, per-check outcomes, reviewer disposition and append-only history |
| LexisNexis Bridger / WorldCompliance | Workflow software and licensed content are separate; category and purpose restrictions matter | Connector entitlement and review policy are independent; no automatic eligibility decisions |
| Sayari | Resolution candidates, typed relationships and source records | Candidate explanations and source-backed dated edges, never name-only ownership |
| OpenSanctions | Search differs from structured matching; similarity is not risk; monitoring requires re-screening | Separate identity, relevance and disposition; detect merges, changes and newly listed entities |
| Beroe Live.ai | Requirement-led discovery, comparison, monitoring; full approval semantics not established | Supplier shortlist with supported/contradicted/unknown requirements |
| Trademo | Trade prospecting and sourcing; outreach/RFQ features explicitly forthcoming on reviewed pages | Buyer/supplier views from scoped evidence; no shipping activity presented as an inbound lead |
| Craft | Portfolios, investigation, tasks and ownership handoffs | Cases with owners, unresolved evidence and reopening history |
| GovSpend | Product search pivots to matching purchases, buyers and sellers; amendments and exports have distinct states | Source-local purchasing records first; matched grain and date basis visible; no order-total allocation to one item |
| Stotles | Notices/signals become opportunities with manual pursuit stages | Internal commercial stage stays independent of procurement source status |
| Deltek GovWin IQ | Forecasts, fit research, capture and integration | Separate estimated milestone from official dates; reproducible bid/no-bid rationale |
| S&P Panjiva | Matching shipments generate company groups; country/item/shipment grains and entitlements differ | Scope-preserving pivots; no company-wide totals from a bounded matching result |
| NIQ Discover / RMS | Retail measurement plus guided reporting and alerts; commercial measurement is not public proxy data | Denominator-aware market views, explicit observed/estimated status; no invented retail share |
| Euromonitor Passport | Category/country/consumer comparisons, research and integration; 2026 AI announcement has staged availability | Reusable category and audience briefs, cited assumptions, no proprietary coverage claims |
| Veridion | Capability-oriented company search with matched evidence, separate match/enrichment APIs | Distinguish name/identity search from product capability discovery; require evidence before qualifying suppliers |
| Compliance Colombia | Advertises configurable screening, batches, APIs, private lists and review reports | Ready-made counterparty workflow, not a source catalog or a universal clearance score |
| Álgebra Data | Advertises territorial profiles, microdata-derived research and structured answers | Reusable market decisions with statistical populations, periods and uncertainty preserved |
| DatosCol | Describes OSINT, extraction, MCP/agents, ontology and engineering services | Productize recurring investigation recipes and evidence retention, not arbitrary agent activity |

Rows 1–6 are substantiated in [company/screening research](COMPANY_SCREENING_RESEARCH.md).
Rows 7–13 are substantiated in [procurement/trade research](PROCUREMENT_TRADE_RESEARCH.md).
Those appendices contain separate source registers and proposed tests. These are
design translations, not claims that CPDI already passes them.

## Market and capability products: primary-source findings

**NIQ.** Retail Measurement Services describes sales, price, distribution and
promotion measurement from retail information. These require a retail-market
universe, not simply population or procurement totals. Discover adds guided
workflows, templates/report building and KPI alerts. CPDI should similarly make
question → compatible comparison → evidence → action repeatable, while labelling
public context as context. It cannot claim NIQ-equivalent current SKU sales or
market share from ENPH, SIPSA or GDP. [RMS](https://nielseniq.com/global/en/products/retail-measurement-services-rms/),
[Discover](https://nielseniq.com/global/en/products/discover/).
Numeric distribution and weighted distribution are not interchangeable: a store
count does not establish category-weighted reach. That distinction informs our
denominator requirements. [Distribution learning guide](https://nielseniq.com/global/en/client-learning/retail-measurement-services/distribution/).

**Euromonitor.** Passport describes category/country comparisons and consumer
context covering households, income/expenditure and lifestyles. CPDI's analogous
public-data product is a versioned category/audience brief, not an assertion of
equivalent licensed research. [Passport](https://www.euromonitor.com/passport),
[Consumers](https://www.euromonitor.com/solutions/passport/consumers).
The June 30, 2026 announcement describes AI, MCP and expanded integration with
staged early access; it is not evidence every capability is available to every
customer. [Official announcement](https://www.euromonitor.com/newsroom/press-releases/june-2026/passport-next-generation-ai-market-intelligence).
Direct opens returned HTTP 403 for these pages; the readable official indexed
text was used. No authenticated functionality was checked.

**Veridion.** Search V4 documents company filters, pagination and returned match
evidence; discovery can target product/service descriptions rather than just
industry codes. A stable provider identifier connects other API operations.
Examples label some employee/revenue values modelled. CPDI should expose why a
candidate matched and keep reported, extracted and modelled values separate.
Its existing names/NIT directory must not be relabelled a capability index.
[Search V4](https://veridion.com/developers/search),
[How search works](https://docs.veridion.com/reference/how-the-search-works).

## Colombian product position

Compliance's public offering combines screening, configurable checks, batch/API
access and customer records. A local archive was inspected in the earlier dated
research; module/source descriptors are not proof that each check is live or
accessible. Our adoption target is the whole reviewed-case journey, not its
marketing source count. [Official offering](https://www.compliance.com.co/),
[earlier evidence register](COMPETITIVE_RESEARCH.md).

Álgebra Data's page describes territorial/company-context research and data
products. Its page still references a Q2 2026 pilot/early-access period at this
review date; current commercial availability is unverified. CPDI should expose
reusable population/market comparisons and study provenance, not only fruit
prices or a list of datasets. [Álgebra Data](https://algebra.com.co/data/algebra_data.html).

DatosCol describes agents/MCP, OSINT, extraction and data/ontology engineering.
That is evidence of a services offering, not proof of a ready-to-use self-service
workflow. CPDI's differentiation hypothesis is bounded, repeatable workflows
with persistent decisions and transparent acquisition costs.
[Services](https://datoscol.co/es/servicios).

## What we should do better—and how to measure it

1. Keep scope constant from search through drill-down and export. Test record
   reconciliation and immutable evidence, not an attractive screenshot alone.
2. Connect market discovery to private qualification and relationship review
   without turning shared identities into shared confidential customer context.
3. Expose missing information at the decision where it matters. Test inaccessible
   sources, unknown units, mismatched identity and unavailable ownership.
4. Make provenance and costs visible. Reuse shared public results; keep tenant
   inputs private; bounded retrieval must state truncation and delete scratch.
5. Turn changes into assigned work. A refresh failure is stale monitoring, not
   'no change'; a source update cannot overwrite an analyst's prior decision.
6. Deliver complete small workflows before broad empty menus. Each new source
   pack must name a question, exact projection, validated semantics, action and
   real acceptance receipt. Catalogue presence alone satisfies none of these.

These are proposed differentiators, not established competitive superiority.
Validate with sales/procurement/review users and measure completed decisions,
evidence completeness, time-to-qualified-result, refresh failures and cost/run.

## Research limitations and source register

| Evidence class | Location / limitation |
| --- | --- |
| Six identity/screening vendors | COMPANY_SCREENING_RESEARCH.md: exact official-source register; no paid API execution |
| Seven procurement/trade vendors | PROCUREMENT_TRADE_RESEARCH.md: 55 official help/API/product references with dates and supersession notes |
| Three market/capability vendors | Direct sources adjacent to findings above; Euromonitor direct-open 403 recorded |
| Three Colombian references | Direct sources above plus earlier dated local archive review; no private workflow acceptance |
| User-supplied research/prototype | Shared URL above plus supplied text; recommendations verified independently where used as facts; simulated content excluded |
| Product requirements/screens | FINAL_PRODUCT_PLAN.md; new C101–C136 and S41–S46 are target requirements, not delivered checkmarks |

No source establishes universal Colombian company, ownership, retail or customs
coverage. Commercial reuse, retention and display permissions are not inferred
from readable documentation. No competitor performance, price or accuracy claim
is treated as a benchmark result. No inaccessible endpoint was bypassed.

## International workflow and data delivery review, 11 December 2026

This follow-up is limited to international products and publishers. A feature
description establishes what a user can do. It cannot tell us whether the
vendor privately downloads an entire dataset.

| Reference | What the documentation establishes | Traza decision |
| --- | --- | --- |
| [Stotles saved views](https://help.stotles.com/filtering-and-saving-views-in-your-notice-feed) and [expiring contracts](https://help.stotles.com/how-to-use-expiring-contracts) | Reusable filters and end dates help sales teams plan approaches to public buyers. | Keep the buyer query with the opportunity. Re-run on demand, show the observed date, distinguish response deadlines from contract ends and preserve the original evidence. |
| [GovSpend exports](https://support.govspend.com/how-to-export-search-results) and [saved searches](https://support.govspend.com/july-2026-release-notes) | Analysts export results and return to prior criteria. | Export the public page or its selection. Keep private notes in the separate evidence packet. |
| [OpenCorporates](https://api.opencorporates.com/documentation/API-Reference) | Company queries and structured jurisdiction and identifier lookups serve different purposes. | Keep a bounded company discovery index and show the source of a candidate. Never join counterparties on name alone. |
| [EU TED search](https://docs.ted.europa.eu/ODS/latest/reuse/search-api.html) | The caller chooses fields, criteria and pagination or iteration. | Push a bounded projection and order to SECOP's publisher. Pin later pages to the first revision. A new revision requires starting over. |
| [UK Contracts Finder and Find a Tender](https://www.gov.uk/government/publications/open-contracting) | Publishers expose filtered releases, individual records and daily CSV files. | Where a publisher supplies updates, ingest by release ID with an overlap window, deduplicate, and periodically reconcile corrections. SECOP search currently uses bounded reads and a six-hour cache. |

The application asks for a single page plus one row to detect more results. The
buyer case stores a snapshot, the selected observations and the original scope.
A repeat read compares **only the same page**, including its fixed date window.
Rows may move and a cached answer can be identical. The comparison cannot prove
a removal or cover changes outside that page. The customer runs it explicitly.
There is no automatic notification promise.

Directory search and published screening lists have different access patterns.
A small searchable snapshot can avoid expensive per-keystroke source requests.
When the publisher distributes only snapshots, fetching one verified file may
be necessary. Retain its date, provenance and coverage limits. Catalog metadata
counts must never be presented as counts of indexed businesses or transactions.

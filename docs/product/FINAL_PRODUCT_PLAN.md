# Colombian commercial and counterparty intelligence

## Product decision

Build one Colombian decision platform with three operational workflows:
**find customers, source suppliers, and review a relationship**. Market analysis,
company discovery, documents and investigations support those workflows. The
shared output is a versioned case: a question, subjects, evidence, missing facts,
an accountable decision and its next action. Do not make a source catalog, a chat
box, a graph or an unexplained score the primary product.

This is the implementation direction after the September 11, 2026 research
review. It refines, rather than deletes, the existing [80 requirements](REQUIREMENTS.md)
and [40 screens](SCREENS.md). The additive commercial requirements below use
`C101`–`C136`; screens use `S41`–`S46`. The existing requirements remain applicable.
The [global benchmark](GLOBAL_BENCHMARK.md) separates documented vendor behavior
from recommendations, untested claims and unavailable access. A delivered
feature must have its own acceptance receipt; inclusion in this plan is not one.
Current implementation and blockers: [September 30 acceptance matrix](ACCEPTANCE_MATRIX_2026_09_30.md);
the dated records start with the September 11 acceptance record (`IMPLEMENTATION_2026_09_11.md`, removed; see git history).

Keep the working name CPDI. TRAZA in the supplied research is a prototype name,
not an instruction to rename the product. Its simulated companies, commercial
metrics, findings and activity are not implementation data and must not be
imported. The shared research is a design input, not an authoritative source for
statistics, legal applicability or a dataset join.

## Customers, jobs and packaging

Initial target: Colombian manufacturers, distributors and B2B service providers
with commercial/procurement teams and recurring counterparty reviews. The first
public-data acquisition channel is public purchasing; private-company discovery
and published market context remain useful but cannot claim private buying
intent. This buyer priority is a hypothesis, not measured customer demand.

| Workspace / actor | Trigger | Specific useful result | Next action | Success measure |
| --- | --- | --- | --- | --- |
| Encontrar clientes / sales or account manager | A product/service and reachable buyer segment | Source-backed purchasing organizations and relevant plans, processes or contracts, each with stage and fit evidence | Qualify an account, inspect requirements, assign pursuit, or reject with reason | Qualified opportunity with evidence and owner; not number of search hits |
| Buscar proveedores / procurement | A specification, delivery location and purchasing need | A shortlist with distinct identity, capability evidence, certificate scope, unknowns and customer quotations | Ask for missing evidence, compare like-for-like offers, or open relationship review | Reviewable shortlist; not an inferred supplier capacity score |
| Revisar relación / analyst and reviewer | Proposed counterparty, activity, jurisdiction and policy | Resolved or unresolved identity, per-source findings, missing requirements and a scoped review | Request information, escalate, condition, decline or approve within authority | Complete recorded review, including a legitimate needs-information result |
| Analizar mercado / strategy | A location, audience, category or expansion hypothesis | Comparable observed context, historical estimates and explicitly separate assumptions | Save a territory shortlist or test a business scenario | Cited brief with compatible denominators and actionable uncertainty |

Sell access to completed workflows and maintained evidence, not claims to own all
Colombian data. One workspace can enable commercial and review modules under
different permissions. Proposed pricing dimensions are seats, active portfolios,
bounded runs, retained private documents and separately disclosed licensed-source
costs. Do not set a price or promise unlimited queries before measuring costs and
customer willingness to pay. Failed transport retries must not look like new
successful customer checks in usage accounting.

## Navigation and the shared work model

Primary navigation: **Inicio · Encontrar clientes · Buscar proveedores · Revisar
relación · Casos**. Secondary: **Mercados · Investigaciones · Cambios · Fuentes**.
Administration contains team, policies, integrations, usage and source operations.
Show a new primary action only when its route and result work; do not add empty
dashboards for the sake of matching a competitor's menu. Keep existing
`/screening`, `/markets`, `/investigations` and `/sources` bookmarks working.

Home shows supported actions and actual resumable work. A first-time workspace
has no activity statistics, sample company, made-up alerts or preselected
department. The current hardcoded company search and alphabetical territory
default must be removed, not replaced by another demonstration subject.

Every workspace has a compact, persistent scope bar, a result area and the same
evidence inspector. Editing the scope visibly invalidates the displayed result
until explicitly rerun; a late response for the previous scope cannot replace a
new selection. A public research query and a tenant's confidential deal terms are
different inputs. Confidential terms never enter a shared cache or an upstream
government query.

## Exact workflow A: find customers

### Intake

| Field | Input and validation | Effect |
| --- | --- | --- |
| Decision | Required enum: find customers, source suppliers, review relationship, analyze market | Selects workflow, not permission escalation |
| Offering | Required goods / service / mixed | Keeps detergent separate from cleaning personnel; no guessed correspondence |
| Public search phrase | 3–80 characters, controlled literal text; clearly marked as sent to the selected public source | Bounded candidate discovery; never a free SQL expression |
| Specification | Packaging, material, concentration, certification and service constraints; optional until fit review | Private context; not silently included in the public query |
| Buyer channel | Public institutions / private businesses / households | Prevents procurement records from being presented as all-channel demand |
| Buyer industry | User-selected industry or unknown, separate from the supplied product | Selects a reviewed sector pack; CIIU is not product inventory |
| Geography | Explicit DIVIPOLA version/level/code or national | Names the geographic basis; buyer registration location is not delivery location |
| Time | Explicit year/range and stage | Plans, publication cohorts and signed-contract cohorts use different date fields |
| Reach/capacity | Optional customer declaration, with units | Used only by a labeled scenario or human fit review |
| Existing evidence | Authorized customer records where an accepted upload/integration exists | Never fabricated when the integration is unavailable |

The initial executable public lookup supports **one source stage per request**.
It does not launch dozens of source calls when a user types. The result describes
literal-text candidate matching, not semantic product equivalence. Later code
selection requires a versioned reviewed crosswalk; broad codes are not a license
to allocate a mixed-basket contract's entire value to one product.

### Search and results

Three separate result tabs: **Planes publicados · Procesos publicados · Contratos
registrados**. A plan is an intention, a process is not necessarily open, and a
contract is not a new tender. Do not sum their amounts, join them by name, or
deduce lifecycle equivalence from similar identifiers.

The initial table contains source record identity, public buyer name, literal
buyer identifier, description, classification as published, source status,
reference date, source link and evidence timestamp. It exposes returned-row
count and truncation, not a fictitious national total. An upper bound hit offers
narrowing, not an unbounded download. Sorting is deterministic and documented.

The row detail separates four questions:

1. **Who bought or published?** Public buyer observation and identifier namespace.
2. **Why did it match?** Literal field and phrase; full specification remains
   unverified until inspected. Matching text is not approval of product fit.
3. **What stage is this?** Original source state/date and a separate actionability
   assessment. No source phase alone is a current-open guarantee.
4. **What next?** Open official record, inspect evidence, add a case note/evidence
   packet, compare territory, or research an explicitly selected organization.

A renewal lead needs a documented end date, current source revision and explicit
rule. It is labeled a hypothesis, not an announced future tender. Automatic
outreach, bid submission and purchases are outside the launch scope.

### Qualification and handoff

An opportunity is tenant-private and references a source observation; it does
not mutate the shared buyer record. Target fields: owner, source stage, offering
version, territory basis, due date, requirements, fit reasons, exclusions,
missing evidence and decision rationale. States: `discovered → triage → qualified
→ pursuing → won/lost/closed`, with `needs_information` and `not_relevant` exits.
Closing requires a reason; winning requires customer-provided evidence, not an
algorithm interpreting a public award as the customer's sale.

“Review this organization” preserves the source candidate and explicitly asks
the analyst to resolve the legal entity where needed. It must not choose the
first fuzzy result. Shared entity identity does not share a private commercial
pipeline with compliance users who lack case access.

## Exact workflow B: source suppliers

Start with the same offering/specification but change the decision to finding a
provider, not a buyer. The first search uses the existing evidence-bearing
company directory. A directory match proves a source registration observation,
not that the company manufactures the product. Searching names and searching
capabilities are distinct modes and must be labeled accordingly.

The target shortlist compares up to ten explicitly selected candidates. Columns:
legal identity and status evidence, operating site, offered-product evidence,
certification scope/expiry, delivery evidence, customer-provided quotation,
currency/tax/quantity/unit/incoterm basis where applicable, unknowns and reviewer.
Do not rank a candidate as cheaper when units or delivery bases differ. A quoted
price, observed public unit price and modeled delivered cost are separate values.

Missing capability evidence creates a task, not a generated supplier claim.
Document collection is enabled only after secure upload, authorized recipient,
purpose, expiry, malware controls and submission receipts work. A disabled
provider or absent license is not replaced by web-scraped private details.

Shortlist states: `draft → evidence_requested → comparable → selected/closed`.
Each candidate separately tracks identity, capability, price comparability and
review readiness. Supplier selection does not auto-approve compliance. The
relationship review uses the selected company and transaction context, subject
to permissions, without leaking other candidates' private quotations.

## Exact workflow C: relationship review

Required context: jurisdiction, selected source identity, proposed relationship,
activity, policy version, reviewer and as-of date. Contract amount, currency,
payment arrangements and sites are private optional/required fields according to
the reviewed policy—not a universal legal checklist generated by an LLM.

Use the existing company overview, source-specific list checks and case state.
The target case has tabs **Identidad · Verificaciones · Contratos · Finanzas ·
Propiedad · Documentos · Decisión**. An unavailable section shows the exact
missing evidence and supported next action, never zero financials or a green
overall clearance.

Separate the following state dimensions in storage and UI:

| Dimension | Values / meaning |
| --- | --- |
| Execution | Not requested, queued, running, succeeded, partial, failed, cancelled |
| Identity | Source observation, unresolved candidate, corroborated link, disputed link |
| Source outcome | No match within scope, candidate finding, unavailable, stale, not applicable |
| Provenance | Official publication, counterparty declaration, customer record, licensed provider |
| Processing | Original observation, extracted value, deterministic calculation, analyst inference |
| Review | Unreviewed, accepted, rejected match, escalated, needs information |
| Business disposition | Pending, needs information, conditionally approved, approved, declined, expired |

A reviewed declaration stays a declaration. An official record does not by
itself establish legal finality. The actor, exact subject/source/revision/policy,
decision reason and time are retained. A later material revision reopens the
affected review without rewriting the previous report. False-positive dismissal
is version-scoped and cannot whitelist a name globally.

Required missing checks block unconditional approval. The platform may complete
a **needs-information report** when source access or ownership evidence is
missing; that is a valid workflow outcome, not complete clearance. Natural-person
background search, private RUB access and unlicensed commercial list resale are
not included by default. Source acquisition and legal applicability require
separate evidence. Public fiscal, disciplinary, tax and judicial records are not
interchangeable categories.

## Exact market workspace and calculations

Keep market context connected to customer and supplier workflows, but also offer
standalone territory/audience briefs. Start with existing reviewed GDP, population,
poverty, labor, business, culture, reading, time-use, spending, digital, agriculture
and tourism projections. These are useful without pretending they measure sales.

Every displayed number carries metric ID/version, original unit/scale, period,
geographic basis, population/denominator, source release, locator, calculation
and uncertainty. A blank estimate is unknown, not zero. A shared percent unit
does not make two populations comparable. National estimates do not inherit a
department label from the scope bar.

The following are **different products**, never a blended “demand” total:

| Evidence class | Permitted statement | Prohibited substitution |
| --- | --- | --- |
| Published procurement | Registered plans/processes/contracts in a declared source cohort | All market spending or currently open opportunity |
| DANE acquisition incidence | Share acquiring a category under the exact questionnaire | COP spent when no monetary field exists |
| Historical ENPH expenditure | Historical expenditure with its original purchaser/household denominator | Current SKU sales or current brand share |
| Population, employment, GDP | Demographic/economic context | Product purchases, disposable income or buyer intent |
| Construction/animal/hotel activity | Source-observed activity or published estimate | Named orders or facility-level purchases |
| Customer ERP/POS or licensed retail measurement | Actual scope-specific sales/volume/share when acquired and permitted | Universal retailer/channel coverage |
| Scenario | Consequence of explicit inputs and assumptions | Observed demand or validated forecast |

Initial scenario templates, after source-specific validation:

- **Paint:** relevant area × paintable-surface ratio × coats ÷ coverage per litre
  × (1 + waste fraction). Store each input's unit, origin and validity; blank
  inputs block output. Area must be a relevant stage/domain, not all permits.
- **Laundry:** rooms × operating days × occupancy assumption × kg/occupied
  room-night. Regional occupancy is a labeled proxy, not observed hotel occupancy.
- **Delivered cost:** compatible product cost + freight scenario + eligible
  handling/taxes, divided by delivered units; prevent tax/currency double counting.
- **Household spending:** aggregate eligible item records to household before
  weighting; declare all-eligible versus acquiring-household denominator. Design,
  recall-period harmonization and uncertainty must be validated before serving.

No default hypothetical values or demonstration totals. Scenario assumptions are
customer inputs; they must not be labeled official observations. Confidence bands
are not invented from sensitivity sliders.

## Shared domain objects and ontology

Retain source-native identifiers and make links explicit rather than replacing
them with a single guessed universal identity. The target objects are:

| Object | Stable identity and key fields | Mandatory boundary |
| --- | --- | --- |
| Legal entity | Internal ID; identifier scheme/value/DV; names and source assertions | Brand, account and establishment are not the legal entity |
| Establishment | Source site ID; location; operator assertion and validity | A location match does not prove ownership |
| Project | Source project/title/application ID; stage; sites; dates | Planned, licensed, funded, awarded and operating differ |
| Offering | Tenant ID; goods/service/mixed; specification and version | CIIU activity does not enumerate products |
| Classification assertion | Scheme/version/code; exact/broader/narrower/related relation; evidence/reviewer | No transitive one-to-one crosswalk by label |
| Procurement observation | Dataset/revision/native row and record IDs; stage; source dates | No plan-process-contract equality or amount addition |
| Party role | Subject and transaction/site/project ID; role; validity; evidence | Public buyer, beneficiary school and supplier differ |
| Permission/certificate | Issuer, holder, activity/product/site, scope and expiry | Accredited issuer does not certify every supplier product |
| Source observation | Projection version, source/revision, locator, observed/effective times | Hash integrity does not prove publisher authenticity |
| Metric/scenario | Definition/version, typed inputs, unit, universe, exclusions, result | Modeled output is not an observation |
| Case/evidence attachment | Tenant/case ID, immutable observation reference, access and purpose | Public cache contains no private deal context |
| Task/review/decision | Owner/actor, expected version, status, reason, due/expiry | A source finding does not make the business decision |
| Watch/change | Subject/query/policy, old/new accepted revision, change type | Partial absence cannot prove record removal |
| Report | Case/scope/evidence/policy versions, producer/template, artifact/hash | An HTTP 202 or local download is not durable issued-report success |

Classifications needed over time: UNSPSC (procurement), CIIU (activity), CPC
(product statistics), COICOP/CCIF (consumption), HS/NANDINA (trade), DIVIPOLA
(geography), and versioned place taxonomy. A correspondence stores its exact
scope and source. Pending/rejected mappings remain discoverable but cannot
authorize a calculation or join.

Use the existing relational application state, object store, Parquet/DuckDB and
source registries. Do not introduce PostgreSQL, AGE, a separate search cluster,
another scheduler or an LLM training project merely because an external prototype
suggested it. Migration requires a measured limitation and migration/rollback
acceptance. Graphs are filtered evidence views over typed relationships.

## Source packs and expansion order

Every new pack uses the existing source lifecycle in [SOURCE_PLATFORM.md](SOURCE_PLATFORM.md).
Account for known sources, but promote exact supported projections—not whole
resources. Each pack requires access/rights, schema, meaning, runtime join proof,
freshness, budget, evidence retention and genuine UI/API acceptance.

| Pack | Source families to bind | Customer output | Specific blocker before broader activation |
| --- | --- | --- | --- |
| Public purchasing | SECOP II PAA `9sue-ezhx`, processes `p6dx-8zbt`, contracts `jbjy-vk9h`; later SECOP I/TVEC | Buyer discovery and stage-specific record evidence | Separate versions/date semantics; no mixed-basket allocation or unapproved portfolio join |
| Contract lifecycle | Payments `uymx-8p3j`, execution `mfmm-jqmq`, locations `gra4-pcp2`, suspensions `u99c-7mfm`, events `it5q-hg94`, documents `dmgg-8hin` | Delivery context, requirements and reviewable events | Exact keys/cardinality, event status/finality, document rights and safe extraction |
| Companies | Accepted RUES/6cat directory, covered Supersoc filings; later permitted GLEIF/registry observations | Identity, legal observations and comparable filings | No directory-to-capability claim; filing basis and corporate-parent meaning |
| Published consumers | ENPH/ECV/ENTIC/ECC/ENLEC/ENUT and supported projections | Spending, adoption, culture and time-use briefs | Domain, vintage, acquisition/purchaser denominators; no named-person join |
| Trade/industry | DANE EAM/EAC/EMC/EAS, imports/exports; UN Comtrade | Sector/trade context | Classifications, CIF/FOB, nominal/real, confidential firm data and named-shipment coverage |
| Construction | ELIC, CEED, local authoritative project/permit records | Activity-stage comparison and technical scenarios | Aggregate areas not named developer purchases; municipal coverage/stage semantics |
| Tourism | Existing RNT/EGIT, EMA, MinCIT | Establishment candidates plus seasonality/context | Registration cohort not active hotel stock; no regional occupancy assigned to a hotel |
| Freight | RNDC public statistics, SICE-TAC | Corridor context and delivered-cost scenarios | Observed freight, reference/model and actual quote are separate |
| Energy/utilities | UPME, XM, SUI | Provider/project context | Planning not funded awards; grid measures not facility tariff/load |
| Education | EDUC, MEN site directory, SNIES, SECOP | Institutional/site context and purchasing entity | School recipient not automatically buyer; no student prospecting |
| Connectivity/services | CRC Postdata, EAS, public purchasing | Service-sector and access context | Connections not unique customers or approved IT budgets |
| Food/agriculture | SIPSA/EVA/UPRA/ICA | Supply/price/animal-system context | Stocks not annual feed flows; product/state/unit and timing differ |
| Mining/environment | ANM/AnnA/RUCOM, ANLA/RUIA/VITAL | Project/activity-specific review | Applicant/title/operator distinction; case/act/finality and site scope |
| Establishments/physical exposure | Overture, IGAC OT, IDEAM, permitted local records | Local sites and exposure context | Place/operator assertion; versioned taxonomy; map not property title or legal ruling |
| Sector authorization | INVIMA/SISMED, ONAC and relevant registers | Product eligibility/certificate/price context | Registered product/holder/scope and observed price versus regulated ceiling |
| International procurement | TED, USAspending, ChileCompra | Separate jurisdiction-specific opportunity packs | Own stage, identifiers, access and procurement rules; not a blanket SECOP clone |
| Private/licensed | Customer ERP/POS/CRM, declarations/quotations; evaluated licensed providers | Actual company-specific demand, capability and ownership evidence | Authorized collection, isolation, export/redistribution rights and commercial cost |

These are roadmap families, not newly verified integrations. The accompanying
benchmark records the product research; the source references below support only
the specific observations stated there. Current executable inventory
remains in the retained-data delivery report and capability registries. No claim
of all municipalities, all providers or universal dataset semantics is made.

## Additive requirements

| ID | Exact behavior | Acceptance |
| --- | --- | --- |
| C101 | Offering and buyer industry are separate typed inputs | Goods and service briefs preserve different intent with same text |
| C102 | Channel and geography basis constrain the selected source | Household query cannot return procurement as measured household demand |
| C103 | Preserve an explicit year/stage in every lookup | No silent default year or change of signature/publication/planning basis |
| C104 | Bounded literal discovery before reviewed product classification | Explain matched field/phrase; no arbitrary SQL, URL or wildcard expansion |
| C105 | Plans, processes and contracts are separate result types | No combined monetary total or automatic lifecycle edge |
| C106 | All results bind to the exact submitted query | Late/foreign-scope response rejects; edits visibly invalidate old results |
| C107 | Pagination/caps disclose incomplete retrieval | Returned count is not national total; sentinel is not displayed as a fact |
| C108 | Public buyer observation preserves source identifier | Source ID is not silently canonicalized to an unrelated company |
| C109 | Opportunity actionability is separately evaluated | Past date or unknown source state never says open tender |
| C110 | Specification fit cites supporting text/documents | Keyword match alone remains candidate relevance |
| C111 | Unit prices require item, quantity, unit and comparable basis | Mixed baskets or incompatible units yield no unit price |
| C112 | Private opportunity has owner, stage, next task and rationale | Restart/reopen preserves work; status does not mutate public source |
| C113 | Supplier name lookup differs from offering discovery | Directory-only candidate does not receive manufactured capability claims |
| C114 | Shortlist stores explicit user selections | No first-result auto-selection or hidden canonical merge |
| C115 | Quote comparison requires currency/quantity/tax/delivery basis | Incompatible quotations remain separate, not falsely ranked |
| C116 | Company/site/project/brand relationships are typed and dated | No location or shared-brand automatic identity edge |
| C117 | Certificate validity is scoped to holder/activity/site/product | Issuer accreditation alone cannot approve supplier |
| C118 | Review context includes relationship/activity/policy version | Scope edit requires renewed review of affected checks |
| C119 | Origin, extraction, corroboration and disposition are independent | Reviewed declaration never becomes official fact |
| C120 | Mandatory gaps block unconditional approval | Source failure cannot become no-match or low risk |
| C121 | Needs-information is an exportable, accountable outcome | Report lists missing checks and no clearance claim |
| C122 | Crosswalks preserve scheme/version/relation and evidence | Broad/related match cannot authorize exact monetary attribution |
| C123 | Observed/public estimate/scenario/customer/licensed values differ | Every metric exposes its class and exact denominator |
| C124 | Scenario input has value/unit/origin and sensitivity | Missing or dimensionally invalid input blocks output |
| C125 | Retrieval planner selects only applicable capabilities | One lookup does not load every pack or call all providers |
| C126 | Shared reuse excludes private scope/terms/documents | Cross-tenant requests cannot recover another tenant's deal context |
| C127 | Preserve permitted evidence; delete disposable scratch | Successful/error/cancel/restart paths verified separately |
| C128 | Source/schema/meaning drift quarantines affected output | No current-read fallback after semantic or integrity failure |
| C129 | Changes create tasks linked to affected decisions | Duplicate change suppressed; no removal from partial query absence |
| C130 | Customer/source/model costs have bounded accounting | No hidden paid provider, unbounded fanout or infinite retry |
| C131 | Export includes scope, cutoff, evidence and missingness | Round-trip artifact preserves record/source identities and limitations |
| C132 | Durable report is verified, authorized and reopenable | Queued, rendered, retained and downloadable are distinct states |
| C133 | No synthetic production activity, company or metric | Empty workspace stays empty; demos excluded from product persistence |
| C134 | New sources use versioned adapter/capability contracts | Unknown renderer/code/schema rejected, not executed from metadata |
| C135 | Existing routes/data/readers remain compatible | Frozen R1 unchanged; additive OpenAPI and rollback tests pass |
| C136 | Measure business usefulness and actual coverage | Relevance, missingness, task completion, latency and cost reported on declared scenarios |

## Additional screens and exact interactions

| ID / route | Layout and primary action | Persistence and exceptions |
| --- | --- | --- |
| S41 `/customers` | Offering/channel/scope form; stage tabs; public-buyer results; evidence drawer; open official record or add to case | Never run on each keystroke; empty, unavailable, truncated and old-scope states distinct |
| S42 `/suppliers` | Explicit name/NIT discovery first; selected candidate and capability-evidence checklist; begin review | No implied product search or claimed quote when unavailable; selected identity carried into review |
| S43 commercial scope panel | Offering vs buyer industry; public phrase vs private specification; explicit year/geography; answerability summary | Changed input invalidates old answer; confidential text excluded from upstream/public cache |
| S44 record detail/drawer | Buyer, native IDs, published description/classification/status/dates; match explanation; source receipt; next action | Official URLs allowlisted; external data rendered as text; no inferred open status |
| S45 `/cases/:id/opportunity` | Owner, qualification stages, requirements, missing evidence, tasks and decision | Tenant authorization, optimistic version and idempotent mutations; no silent lost write |
| S46 `/cases/:id/shortlist` | Side-by-side selected organizations, evidence gaps and comparable quotations | Missing price is not zero; selecting supplier does not approve relationship |

Visual system: retain current React/Vite, TanStack Router/Query/Table and Radix
primitives. ECharts for real series and comparisons, MapLibre for valid geographic
features, Cytoscape only when actual reviewed edges exist. No paid template or
framework migration. Prefer readable tables, split-pane evidence and restrained
status color over ornamental KPI cards. Keyboard access and text/table equivalents
are mandatory; a graph is not the only way to inspect evidence.

## Implementation sequence and release gates

1. **Plan and contracts:** complete the global benchmark; establish additive
   commercial contract, route/schema/permission/retention boundaries and tests.
2. **Real public-buyer discovery:** three independently bounded SECOP stage
   projections, before/after source metadata, selected fields, retained evidence,
   no unsafe joins/amounts, API/BFF/Zod validation and working customer workspace.
3. **Supplier and review handoff:** integrate existing directory/company views
   with explicit identity choice, private case/evidence capture and readable
   needs-information outcomes. No new private provider asserted.
4. **Durable case/report completion:** extend existing P05/P18/P21 lifecycle;
   read back structured evidence; render a supported report and verify download
   after restart. Do not bypass disabled generic report or agent gates.
5. **Market composition:** expose the useful retained question packs directly;
   preserve national/domain limits and existing evidence. Add source-specific
   calculations only after independent numerical validation.
6. **Repeated work:** portfolios, qualification, assignments, safe changes,
   per-item batches, monitoring and bounded API delivery.
7. **Further packs/private integrations:** individually validate source access,
   mapping, rights, source budget and scenario, then promote without new global nav.

Stages are dependencies, not permission to stop after writing a plan. The release
record must state exactly which stages were implemented and verified. Production
customer authentication, purpose/rights, off-host recovery, support and measured
load gates remain independent. Earlier deferral for the home pilot is not a waiver.

### Concrete acceptance matrix

- Public goods and service terms with overlapping language: preserve intent;
  show only source-backed candidates and unverified fit.
- Real PAA, process and contract query: preserve stage/date semantics, exact
  source identity, evidence and explicit no-total/no-open-status boundary.
- Missing PAA department field: reject department filtering rather than silently
  present a national result under a local heading.
- Partial source/429/schema drift: display failure distinctly; retain earlier
  evidence without falsely reporting a fresh successful check.
- Legal name/NIT, common name and directory-only supplier: explicit selection,
  no fabricated capabilities/financials and correct handoff.
- Save actual selected evidence, refresh/restart, reopen and export: exact
  subject/scope and immutable references preserved; cross-tenant read denied.
- Household/acquiring-household/AI-user denominators and national/local mismatch:
  incompatible sums, comparisons and geography relabeling rejected.
- Source row cap/duplicate record/version: no inflated totals, no silent dedupe
  choosing an arbitrary current state, no duplicate monetary aggregation.
- Concurrent query completion and edit: old response cannot overwrite new scope;
  cancellation cleans disposable scratch without deleting retained evidence.
- Small/narrow viewport and keyboard: form, tab, result and evidence actions
  remain usable without hover-only information or fake responsive screenshots.

Business launch evaluation uses genuine permitted examples and retained evidence.
Destructive/invalid in-memory rejection cases may be tested in isolation but
must never seed the customer environment. Document access failures and untested
scenarios; neither test counts nor inventory counts establish product completeness.

## Source-design evidence and remaining access work

The classification layer must record the exact editions and the relation in a
correspondence table; a label match is not sufficient. DANE publishes official
[classification correspondences](https://www.dane.gov.co/index.php/sistema-estadistico-nacional-sen/normas-y-estandares/nomenclaturas-y-clasificaciones/tablas-correlativas).
We have not validated every product-to-industry mapping implied by this roadmap.

ENPH's urban daily-expense dictionary distinguishes item, quantity, unit,
acquisition, place, paid/imputed amount and frequency. A separate later
acquisition-item dictionary does not expose an equivalent spending amount.
Therefore the same consumer-question template cannot substitute one file for
the other or infer expenditure from an acquisition flag.
[ENPH daily expenses](https://microdatos.dane.gov.co/index.php/catalog/566/data-dictionary/F16?file_name=Gastos+diarios+Urbanos),
[acquisition items](https://microdatos.dane.gov.co/index.php/catalog/905/data-dictionary/F28?file_name=Adquisici%C3%B3n+de+bienes+y+servicios+por+%C3%ADtem).
These are dictionary checks, not fresh full-microdata ingestion or validated
survey estimates. A metadata page's zero case count does not prove the data file
has no observations.

Overture's places guide documents its category-schema transition, including
retirement of the old category field in September 2026. A place adapter must
pin a release/schema and test the fields it actually receives. A physical place
is not automatically the legally responsible company or verified sales outlet.
[Places guide](https://docs.overturemaps.org/guides/places/).

SECOP II has an official open-data publication surface. The implementation's
three source projections are individually bound to verified metadata and live
read acceptance, not inferred from a vendor's procurement feature.
[Colombia Compra Eficiente](https://www.colombiacompra.gov.co/archivos/app-datos-abiertos/secop-ii).
Other roadmap packs require their own access, rights, field/grain, geography,
unit, revision and scenario checks before the product can advertise them.

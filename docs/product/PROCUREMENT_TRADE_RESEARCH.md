# Procurement and trade intelligence workflows for CPDI

## Evidence standard and scope

CPDI should connect discovery to a durable decision: identify a possible customer or supplier, inspect the records supporting that match, qualify the opportunity, assign the next action, monitor changes, and export a reproducible case. The products examined support different parts of that journey. Treating them as interchangeable company databases would lose their most useful behavior.

This assessment distinguishes **documented operation** (official help, release notes, tutorials, or API specifications), **vendor claim** (official product pages, announcements, and vendor-authored case studies), and **CPDI recommendation** (the proposed behavior and tests below). Documentation establishes what a supplier says its product does; it does not independently validate data accuracy, completeness, performance, or successful execution. **There is no authenticated hands-on product evidence for any of these seven products in this assessment.** No acceptance test below has been executed against CPDI or a vendor account.

The evidence cutoff is September 11, 2026. Undated documentation is identified as such in the sources. Older instructions are retained only where their age or supersession is stated. Features marked as forthcoming, access-dependent, or belonging to a separate product remain qualified. Product counts, market sizes, performance claims, pricing comparisons, local architecture, and implementation status are outside this report's conclusions.

Country presence, a country data source, usable fields, account entitlement, historical depth, freshness, and comprehensive coverage are separate propositions. A public page naming Colombia cannot establish all of them. The recommendations assume only that CPDI may expose a field or workflow when its own available evidence supports it.

## Product-to-behavior map

These are analytical recommendations, not a ranking of commercial products. Each row is developed and sourced in its product section.

| Product | Most useful CPDI behavior to derive | Decision object |
|---|---|---|
| Beroe Live.ai | Search against a sourcing requirement; compare qualification evidence and unresolved requirements | Supplier shortlist |
| Trademo | Find accounts or suppliers from matching trade activity; explain why a change warrants review | Trade prospect or sourcing case |
| Craft | Turn supplier observations into assigned investigations and documented resolution | Supplier review case |
| GovSpend | Move from line-item purchasing evidence to buyers, incumbents, bids, and changes | Buyer opportunity with linked procurement records |
| Stotles | Build one opportunity from multiple early signals and manage its pursuit | Commercial opportunity |
| Deltek GovWin IQ | Separate procurement milestones, analyst judgment, fit assessment, and internal pursuit | Capture case |
| S&P Panjiva | Keep company discovery, shipment evidence, source scope, and aggregation consistent | Trade evidence case |

## 1. Beroe Live.ai

### Documented and claimed workflow

**Primary purpose.** Beroe positions Live.ai around category, supplier, inflation, and risk intelligence. Supplier Watch connects discovery, supplier monitoring, and disruption analysis. Its public materials support a procurement-side workflow; they do not establish a customer-acquisition pipeline equivalent to a sales CRM.[^1][^2]

**Source suppliers.** The vendor describes two discovery modes. Standard discovery supports repeatable searches, supplier profiles, shortlisting, and export. Advanced discovery, using Forestreet, adds contextual capability exploration for unfamiliar or complex categories. An evidence-supported sequence is: specify the requirement and context, search, refine the candidate set, inspect profiles, compare candidates, and export a shortlist. This is a reconstruction from the vendor's workflow description, not a verified click-through.[^3]

| Area | Evidence and limitation |
|---|---|
| Filters | Standard discovery explicitly names location, revenue, employee count, and classifications. Advanced discovery adds capability/context exploration, but a complete current field/operator catalog is not established.[^3] |
| Profile and comparison | Beroe describes company information and contacts, NAICS/SIC categorization, a Momentum Score using signals including funding and revenue estimates, and competitor similarity. These are vendor-derived indicators, not official certifications of suitability.[^4] |
| Lifecycle | Discovery feeds evaluation, monitoring, and mitigation. Public sources reviewed do not specify a complete shortlist approval state machine, RFQ workflow, or opportunity won/lost stages. |
| Alerts and human review | Risk monitoring describes a combined risk score, expert assessments, mitigation support, and notifications when partner ratings or risk profiles change. Exact routing, acknowledgement, and task-completion semantics are not public in these sources.[^5] |
| Export and integration | Shortlist export is claimed in the discovery description. DataHub describes REST/API and MCP connections to procurement and analytical tools; Live.ai also describes collaboration integrations. These establish offered integration paths, not a tested schema or deployment.[^1][^3][^6] |

### Provenance and unknowns

Beroe describes researched and curated data and human expertise alongside AI.[^1][^6] The public discovery pages do not establish field-by-field source URLs, observation dates, entity-resolution confidence, score reproducibility, or the treatment of missing financial/cyber/ESG inputs. Nor do they establish specific Colombia supplier completeness. A global supplier claim should not become a Colombia coverage claim or a presumption that all risk dimensions are populated.

**CPDI recommendation.** Start a sourcing case with a plain-language requirement and explicit constraints: product or service, location, evidence period, required capabilities, and optional preferences. Search suggestions should propose editable filters. Each candidate should show which requirements are supported, contradicted, or unresolved, with a link to the supporting record. A broad business classification is useful discovery evidence but insufficient proof of a precise capability.

Save the requirement, search scope, shortlisted entities, exclusions, and comparison into one case. Permit research to continue with unresolved requirements; expose their effect on qualification. Any composite score should show components, dates, and missing inputs. A specialist review or external document can resolve an unknown without silently rewriting the original observation.

### Proposed acceptance tests

| ID | Scenario | Required CPDI result |
|---|---|---|
| B01 | A requirement needs a specific capability; a supplier matches only a broad classification | The supplier is a candidate with that capability unresolved, not labeled qualified. |
| B02 | A location and revenue filter are applied to records with missing revenue | Missing values are distinguishable from below-threshold values; the inclusion policy is visible and retained with the search. |
| B03 | A user shortlists suppliers, excludes one with a reason, and returns later | Requirements, candidates, exclusions, sources, and user decisions are restored without rerunning away the original evidence. |
| B04 | A supplier has a financial observation but no cyber or ESG evidence | The missing domains remain unknown and do not imply low risk or an all-clear score. |
| B05 | A shortlisted supplier's supporting record changes | A dated change is attached to the case; an assigned review can resolve it while retaining prior evidence and rationale. |

## 2. Trademo: Intel and Source Atlas

### Current product boundary and workflow

**Vendor claim.** Current pages position **Intel** for trade prospecting and **Source Atlas** for sourcing. Intel describes finding accounts from shipment activity, inspecting company context, scoring fit, and detecting new lanes, shipment changes, and supplier shifts. Source Atlas describes market selection, supplier discovery, enrichment, comparison, and monitoring.[^7][^8]

**Availability caveat.** Intel places email sequencing and the outreach section under “Coming Soon”; Source Atlas does the same for supplier messaging and RFQs. Broader statements elsewhere on those pages imply an integrated end-to-end experience. The explicit availability labels take precedence in this assessment: operational in-platform sending, sequencing, and RFQ handling are **not established as currently available**.[^7][^8]

**Exact historical workflow.** Trademo's October 29, 2020 guide documents selecting a product-description search, entering keywords and an arrival-date range, refining shipments, then opening Unique Importers or Unique Exporters and adding companies to prospect lists. A shipment expands to show bill-of-lading details; searches can be saved, monitored by email, and exported. This is useful documented interaction evidence for the older US ocean-import workflow, not proof of the current interface or of other countries' fields.[^9]

| Area | Evidence and limitation |
|---|---|
| Customer discovery | Intel claims natural-language account discovery and qualification from shipment frequency, volume trends, lane fit, and product mix. A shipment change is presented as a prospecting signal; it does not establish that a buyer has requested a proposal.[^7] |
| Supplier discovery | Source Atlas describes product/HS-code searches, country/product/volume refinement, lookalike suppliers, and comparisons using shipment pricing, Trade Health Scores, and due-diligence information.[^8] |
| Exact historical filters | The older guide names importer, exporter, origin country, arrival port, bill-of-lading type, shipment weight category, arrival dates, and advanced combinations. Do not relabel this as a verified 2026 universal filter catalog.[^9] |
| Alerts, tasks, lifecycle | Current pages claim trade monitoring; the older guide documents saved searches, prospect lists, and shipment email alerts. A full current task/ownership/state-transition catalog is not established. Outreach and RFQ stages remain qualified by the forthcoming labels.[^7][^8][^9] |
| Export and integration | The older guide documents shipment PDF and Excel exports. The current API catalog separately offers buyer/supplier lists and profiles, shipment retrieval, and a company matcher returning probable matches with a match percentage. Availability and field entitlements still require account-level validation.[^9][^10] |

### Provenance and unknowns

Trademo characterizes its information as standardized shipment evidence. Its API catalog's probable company matching is particularly relevant: record-to-company identity is itself an assessment, not something CPDI should conceal.[^7][^10] The reviewed pages do not provide a complete source-by-source lineage, score formula, treatment of inferred shipment prices, or change-detection error rate.

Intel's current country list includes Colombia.[^7] That supports **vendor-advertised country presence only**. It does not verify import/export direction, transport modes, latest available record, party identification, completeness, customer entitlement, or access to original Colombian declarations. No Colombia record counts or completeness percentages are inferred.

**CPDI recommendation.** Offer two entrances to the same evidence: “Find customers” groups matching transactions by observed buyer; “Find suppliers” groups them by observed seller. Both retain product, period, direction, geography, and source scope. Opening a company shows the matching transactions first and separately offers all available company activity. Entity matching should show unresolved aliases and ambiguous relationships.

A trade signal should explain the observed change and the comparison period. “First observed supplier relationship in this dataset” is supportable when the data warrants it; “supplier switched” requires stronger evidence. Store the commercial interpretation as a hypothesis with an owner and next review action. Supplier pricing derived from shipments should retain currency, quantity, units, date, and valuation basis, and should not be presented as an available supplier quote.

### Proposed acceptance tests

| ID | Scenario | Required CPDI result |
|---|---|---|
| T01 | The same product-and-period query is viewed as customers, suppliers, and transactions | Each company total reconciles to the matching transaction set; switching views preserves every filter. |
| T02 | A similar company name produces two plausible entity matches | Both remain candidates with matching evidence; transactions are not silently combined. |
| T03 | A supplier first appears after a source begins publishing data | CPDI labels first observation within available coverage and does not claim a supplier switch. |
| T04 | Shipment values use incompatible quantity units or valuation bases | The comparison exposes the incompatibility and does not rank a fabricated unit price. |
| T05 | A user promotes a shipment signal into a prospecting case | The source records, comparison window, hypothesis, owner, and next action persist; there is no implied inquiry, RFQ, or completed outreach. |

## 3. Craft

### Documented and claimed workflow

**Primary purpose.** Craft's supplier-intelligence materials describe finding suppliers, comparing risk metrics, running scans against standards, and managing due-diligence cases. The current platform page describes portfolios, continuous monitoring, tasks, ownership handoffs, and remediation. A customer-sales pipeline is not established by these sources.[^11][^12]

**Source suppliers.** The vendor-supported sequence is: find a company through advanced search, inspect its profile, compare candidate suppliers, organize a portfolio, evaluate against configured criteria, and investigate an identified issue. The public materials establish these capabilities, but not the complete current clicks, available search fields, or gate rules for supplier approval.[^11]

| Area | Evidence and limitation |
|---|---|
| Filters and grouping | Craft claims advanced search and comparison. Current portfolios can group suppliers by business unit, category, region, or watchlist; the workspace also describes organization by spend. These grouping dimensions should not be mistaken for a verified exhaustive search-filter catalog.[^12] |
| Risk lifecycle | The current platform describes investigation, approvals, remediation, tasks, ownership handoffs, and auditable timelines. Exact status names and mandatory transition rules are not published in the reviewed pages.[^12] |
| Evidence and provenance | Craft claims assessments with traceable sources, thresholds, and rationale. Its supplier-intelligence page describes combining partner information, proprietary machine learning, and customer operational data. These are important design promises, not independently tested completeness or explainability.[^11][^12] |
| Alerts and exports | A 2024 official brochure describes alert timelines and filtering, notifications in Craft or email, case status/owner/impact, notes and attachments, and downloading profiles with comments. This is dated vendor literature, not current hands-on verification.[^13] |
| Integration | Official API documentation identifies a GraphQL Company Data API and Alerts API. The latter queries company events within a period, including news, financial changes, and employment-related events. The alerts introduction reports an older documentation update; current schemas and access remain to be validated.[^14][^15] |

### Provenance and unknowns

A traceable assessment requires more than a summary with a list of sources. The reviewed public materials do not demonstrate whether every score component has an original record, how conflicting providers are resolved, what missing values do to scoring, or how an exported assessment is frozen. There is no source-specific Colombia completeness established here.

**CPDI recommendation.** Use a supplier case as the working unit. The case should connect the legal entity and relevant locations to evidence, the business relationship under review, user notes, and a decision. Keep recorded facts, supplier declarations, inferred relationships, and analyst conclusions distinguishable. Grouping suppliers into a portfolio should add business context without changing the underlying entity record.

An alert should open a focused investigation with an owner, reason, impact statement, due date, evidence links, and resolution. Proposed case states are Open, Investigating, Action required, Resolved, and Dismissed; dismissal requires a reason, and new evidence can reopen a resolved case. If the connection between a supplier and an affected site is uncertain, show the uncertainty rather than propagating a definitive disruption through the entire company network.

### Proposed acceptance tests

| ID | Scenario | Required CPDI result |
|---|---|---|
| C01 | One supplier belongs to two portfolios | There is one entity identity; portfolio membership and context remain distinct, and evidence is not duplicated into conflicting copies. |
| C02 | A case changes owner while an investigation is active | Ownership history, open actions, evidence, and due dates persist; the next responsible person is visible. |
| C03 | A user resolves a risk alert | Resolution requires a rationale linked to evidence; the original alert and prior assessment remain available. |
| C04 | A new contradictory record arrives after resolution | The system presents the contradiction and allows reopening without overwriting the earlier decision. |
| C05 | A disruption is associated with a possibly related supplier site | Impact is labeled conditional until the relationship is supported; the graph exposes the source and uncertainty of the edge. |

## 4. GovSpend

### Exact documented customer and supplier workflow

**Find customers.** In Spending & POs, choose whether the search targets items, companies, agencies, or any purchase-order field. Search the product or an incumbent vendor, then use Purchases for individual records, Agencies for matching buyers, Agency Contacts for available contacts, Companies for matching sellers, and Analytics for summaries. Open the purchase to inspect its parties, issue date, total, and line items; tasks, notes, and tags are attached there. GovSpend explicitly says detail varies with what the agency supplied.[^16]

**Source suppliers.** Agency Launchpad documents entering a product/service, opening Shop Local, selecting Search Suppliers, adding the agency-radius filter, entering distance and address, and reviewing Companies and Sales. The described radius concerns where purchases were made relative to the agency/address context. It does **not by itself prove the supplier's facility, inventory, or service radius is local**.[^17]

| Area | Documented behavior |
|---|---|
| Search semantics | Keywords can match any, all, or none; exact/fuzzy behavior and word variations are adjustable. Named exclusion filters include agency name/state/type/county and company name. Searches can be named, tagged, shared, and exported through an export-job page.[^18] |
| Active bids | Default bid results show open records with earliest closing first. Details distinguish AI overview, agency text, latest files, historical files, and amendment history. Lists, tasks, notes, and tags support follow-up.[^19] |
| Contracts | Contract search supports rolling date filters and using agency results or filters from an existing saved contract search. Contract dates and procurement status must be interpreted in that module's context.[^20] |
| Opportunity feed | The access-dependent Opportunities module matches profile products/services, competitors, agencies, and regions to internal procurement records and public-web signals.[^21] |
| Feed filters and lifecycle | The guide names agency, state, score, signal type, source, date, favorites, and hidden items. Users can favorite, hide, and give relevance/accuracy feedback. These actions form triage; they are not evidence of a documented won/lost sales-stage system.[^22] |

### Alerts, integration, and provenance

Saved-search release notes document per-search alert enablement, frequency, digest versus individual format, and bid alerts for new or updated records. The timing described as immediate in this material is a periodic batch, not a guarantee of instantaneous ingestion.[^23]

The opportunity action guide documents source and source-link fields, separate procurement-data and web-signal digests, Salesforce/HubSpot mapping, and CSV/Excel export. It also documents a linked PDF overview for GovSpend signals, but says that PDF is unavailable for web signals. Its email “Send” action opens the native email application; this is not documentation of confirmed message delivery.[^24]

GovSpend describes purchase-order collection through public-records requests and automated collection, a target quarterly refresh, and request delays. This makes an explicit distinction between a promptly delivered alert and the age/completeness of the underlying purchasing evidence.[^25]

The CRM FAQ documents upsert behavior, but also warns that changing mapped fields can create duplicates. It states that scheduled runs cap the records sent, may truncate text, and substitute far-future dates for missing dates in one integration. Separate integration logs expose successful/failed records, mapping, execution mode, timestamps, and errors.[^26][^27] These are concrete integration edge cases for CPDI to address, not behavior to reproduce indiscriminately.

**Unknowns.** Account access to Opportunities is conditional; a public guide is not proof of entitlement. No Colombia procurement coverage is established. Purchase-order presence does not prove actual payment, delivery, successful performance, or a currently open procurement. A public-web signal does not become an official tender because it appears beside a bid.

**CPDI recommendation.** Let a product query pivot among matching procurement records, buyers, and suppliers, with the selected evidence scope intact. Show purchase-order or contract totals separately from matching line-item totals. A buyer dossier should connect incumbent vendors, past transactions, current notices, future milestones, source documents, and unresolved questions. Keep the raw source wording visible alongside any summary.

Use a single change timeline for notice text, dates, and file versions. Distinguish the opportunity's signal date from the source event date and from the ingestion time. A search export and a CRM transfer should each have a durable job result, included/excluded counts, source links, and explicit failures. Missing dates should remain missing. Queue overflow should remain visible and resumable.

### Proposed acceptance tests

| ID | Scenario | Required CPDI result |
|---|---|---|
| G01 | A purchase order contains one matching item and unrelated items | Buyer/supplier rankings state whether they sum matched items or whole orders; drilling down reconciles the displayed total. |
| G02 | An amendment changes the bid deadline and replaces an attachment | The latest view updates; previous dates/files remain accessible with change times and source links. |
| G03 | A local buyer purchased from a distant supplier | A buyer-location match never labels the supplier facility local without supplier-location evidence. |
| G04 | An opportunity is inferred from a web announcement while a historical PO is stale | Source type, source event date, ingestion date, and freshness are visible; neither is presented as an open official bid. |
| G05 | A CRM batch has overflow, missing dates, mapping changes, and a failed record | Completion is partial with resumable remaining records, stable identities, null dates, and per-record receipts/errors; retries do not duplicate completed records. |

## 5. Stotles

### Exact documented workflow and supersession

**Find customers.** Start with a notice view for open/upcoming tenders, contract expiries, competitors, or partners. Filter and inspect the notice, then use Save → Create New Opportunity → edit details → Create → View Opportunity. The same creation pattern can start from a buyer, supplier, document, or contact. An opportunity holds research before a team declares formal CRM pipeline.[^28][^29]

**Important supersession.** In March 2025, Stotles replaced qualification stages on notices with opportunity stages. The migration guide explicitly removes the earlier Pre-engage action and directs users to Save/Create Opportunity, initially at To engage. The still-public expiry guide remains useful for finding upcoming contract endings; its old My Notices/Pre-engage progression is not the current lifecycle benchmark.[^30][^31]

**Find suppliers or partners.** In an opportunity, Find Suppliers supports name, competitor, and partner selection. Notice-linked buyers and suppliers can populate the case; contacts are scoped to the attached buyer, and documents and frameworks can be added. This supports incumbent, competitor, or teaming analysis. It does not establish physical-product supplier qualification, available capacity, or a purchasing/RFQ system.[^32]

| Area | Documented behavior and limits |
|---|---|
| Notice filters | Keywords, suppliers, signal score, procurement stage, buyer lists, buyer, buyer type, buyer location, and closing/added/published/expiry dates. A buyer may be absent from the selector because it has no notice matching the current signal settings.[^28] |
| Boolean and temporary search | A separate guide describes an OR-to-AND filtering change and temporary keyword inclusion/exclusion that does not alter signal settings. The selected logic and scope need to be explicit; this is not enough to infer every current grouped-filter operator.[^33] |
| Opportunity enrichment | Buyers can be searched by name/type/list; contacts by job title/function/seniority; documents by name/type. Cases support assignee, editable value and close date, calendar reminders, comments, and colleague mentions.[^32] |
| Pursuit stages | The guide lists To Engage, Nurturing, Meeting Booked, To Qualify, To Bid, Bid Submitted, No Bid, Disqualified, Lost, and Won. Stages are manually changed from the opportunity. These are commercial stages, not the government's publication statuses.[^34] |
| Alerts and sharing | Saved-view alerts can be daily, weekly, or disabled; assignment and comment mentions produce separate alerts. Views can be shared within the account.[^28][^35] |
| CRM handoff | The guide describes creating Salesforce opportunities or HubSpot deals, prefilled fields, required-field validation, and a notice URL in the description. An account/company must already exist in the destination for assignment. The stage guide also mentions downloading/exporting research.[^34][^36] |

### Provenance and unknowns

Stotles lists procurement portals including Contracts Finder, Find a Tender, TED, eTenders, and national/regional sources, plus news, contacts, and deeper organizational information.[^37] That supports a UK/Ireland/European-source workflow reference; it does not establish Colombia coverage. Signal Score is described as proprietary and influenced by user settings; it is relevance guidance, not proof of award probability.[^38]

The reviewed help does not demonstrate immutable source snapshots, field-level conflict handling, API contracts, CRM retry idempotency, or exact freshness guarantees. Even within the stage guide, “Meeting Booked” in the stage list and “Meeting Set” in the handoff discussion differ. Preserve stable internal stage identifiers in CPDI rather than depending on display strings.[^34]

**CPDI recommendation.** A lead may begin before a tender exists. Create an opportunity from a company, buyer, procurement record, planning document, or shipment signal, then attach additional evidence without duplicating the opportunity. Record which organization is the buyer and which is incumbent, competitor, supplier, or partner. A future contract end should yield a potential renewal prospect, with renewal unconfirmed until evidence supports it.

Keep public procurement status read-only and source-derived; keep the team's pursuit stage editable with an actor and timestamp. Start simply with Discovered, Qualifying, Pursuing, Submitted, and Closed, using a closure reason such as Won, Lost, No bid, or Disqualified. An owner, next action, and due date should make the saved case actionable. CRM transfer should preserve evidence links and user-entered value assumptions independently from the original contract amount.

### Proposed acceptance tests

| ID | Scenario | Required CPDI result |
|---|---|---|
| S01 | A user saves a notice and later adds a document, contact, and incumbent | One opportunity links all records with explicit roles; its origin remains visible. |
| S02 | An awarded contract will expire, but no renewal notice exists | CPDI creates an optional renewal prospect labeled unconfirmed; it does not invent an open tender. |
| S03 | The team changes its pursuit stage while the source remains awarded | The internal stage changes independently; the government status and source evidence remain intact. |
| S04 | A temporary keyword search finds no buyer while a broader query does | The interface explains the active scope; temporary changes do not alter saved monitoring settings. |
| S05 | A user sends a qualified case to CRM with a missing destination account | A clear mapping requirement appears; no successful transfer is claimed. After mapping, the receipt identifies the destination record and exported evidence links. |

## 6. Deltek GovWin IQ

### Documented and claimed workflow

**Find customers.** Deltek describes Smart Search translating natural language into filters, manual IntelliSearch, and Boolean Query Builder. Users can search opportunities and then inspect agencies, contacts, competitors, and company profiles. Its fit-search article explicitly positions U.S. and Canadian public-sector coverage. Saved searches can generate inbox updates.[^39]

**Find suppliers or teaming partners.** A subcontracting guide describes analyst-applied subcontracting tags on SAM notices, search refinement, and agency/company research after prioritization. Another official article describes sub-award views across opportunities, contracts, task orders, and company profiles, with Excel export and duplicate removal. This supports partner and incumbent discovery through award history, not proof of general supplier qualification.[^40][^41]

| Area | Evidence and limitation |
|---|---|
| Filters | Government type, opportunity type, status, and location vary by content type; subcontracting documentation names agency, NAICS, set-aside, and solicitation number. Query Builder supports Boolean inclusion/exclusion.[^39][^40] |
| Fit | Deltek describes Smart Fit using prior awards and factors including NAICS, Smart Tags, keywords, agency, and place of performance. A fit measure should not be treated as a calibrated win probability or proof of eligibility.[^39] |
| Opportunity evidence | Public SLED materials list bid notifications, budgeted leads, analyst-tracked opportunities, contracts, amendments, budgets, capital plans, bid tabulations, and documents. Availability differs across packages.[^42] |
| Lifecycle and follow-up | The product page lists activity tracking, flexible CRM fields, inbox notifications, and sharing/export. Integration documentation distinguishes source procurement status, assessments, and stage mappings. No universal current GovWin IQ default pursuit-stage list is established here.[^42][^43] |
| AI evidence | Deltek's April 2026 article describes Ask Dela opportunity/bid chats using material inside the selected record and linking to relevant GovWin content. The article also discusses a separate proposal solution; those features must not automatically be assigned to GovWin IQ.[^44] |

### Integration and provenance

The Costpoint 8.2 integration guide is implementation-specific documentation, not GovWin IQ's standalone UI manual. It documents stage mapping, stable prefixed opportunity identifiers, separate analyst-update and synchronization dates, published assessments, and per-field import/refresh behavior. The assessed lifecycle is therefore distinct from both the source procurement status and the receiving system's current stage.[^43]

The current Deltek learning catalog lists a GovWin IQ Salesforce Connector course and saved-search/notification training. That establishes a documented connector offering, but not tested current configuration or synchronization semantics.[^45]

Deltek's vendor-authored research-support examples describe investigating corrected obligation data, manually coding fields missing from government reporting, and explaining structurally incomplete breakdowns. These are **vendor-reported service examples**, not independently inspected support tickets. The transferable lesson is that official data can require revision history and explicit interpretation, and an analyst's enrichment must remain distinguishable from the published record.[^46]

**Unknowns.** No Colombia contracting coverage is established. Analyst-verified does not mean every field is an official agency statement. Exact default stage names, fit-score calibration, complete task semantics, and all connector retry behavior remain unverified. Legacy GovWin Capture Management help is a separate product's documentation and is not used to invent GovWin IQ stages.

**CPDI recommendation.** A capture case should show three independent things: what the source currently says, what an analyst has inferred or estimated, and what the team intends to do. Forecast solicitation or award dates should retain their estimate label and author/source even after a later official date appears. Contract ceiling, awarded value, recorded obligations, payments, and a user's expected revenue should not collapse into one amount.

Explain opportunity fit through understandable evidence: matching product/service terms, classification, geography, buyer history, and relevant prior performance. A new company with no prior awards should receive “history unavailable” for that component rather than being declared ineligible. Record bid/no-bid decisions with their basis, open questions, owner, and evidence version. Integration should preserve provider identity and distinguish new source information from local pursuit updates.

### Proposed acceptance tests

| ID | Scenario | Required CPDI result |
|---|---|---|
| D01 | An analyst estimates a solicitation date before the agency publishes one | The estimate is labeled and sourced; a later official date supersedes it visibly without erasing the estimate. |
| D02 | A contract has a ceiling, award value, obligation revision, and payment record | Each amount retains its measure, date, currency, and provenance; unrelated measures are not summed into sales or market size. |
| D03 | A company lacks historical awards but matches current requirements | Fit components disclose unavailable history; eligibility is not inferred from its absence. |
| D04 | An imported source changes procurement status after the team sets No bid | The source status updates and the internal closure remains No bid; each has its own history. |
| D05 | A prefixed external record is refreshed after local notes or stages change | Stable identity prevents duplicate records; field ownership preserves local changes, and the receipt records source-update and sync times separately. |

## 7. S&P Panjiva

### Exact documented workflow

**Find customers and suppliers.** Panjiva describes product, classification, company-identifier, and location searches; company profiles expose customers and suppliers. The official company-profile tutorial documents entering a company name, selecting a profile, and switching buyer/supplier or combined activity. Combined activity shows trading relationships alongside shipments, corporate information, and contacts.[^47][^48]

**Find the underlying records.** The shipment tutorial documents selecting Shipments, entering the query, selecting the country and import/export dataset, refining the left-side filters, and choosing fields. Exported Excel/CSV columns follow the selected columns. It explicitly notes that measurements and available fields vary by source and that shipment search can find records not connected to a company profile.[^49]

| Area | Documented behavior and limitation |
|---|---|
| Company search semantics | The API finds matching shipments, then groups their parties into shippers and consignees. One entity can appear in both. A company's returned record count covers the matching search, not all its shipments.[^50] |
| Exact API filters | The schema includes source, trade direction, transport type, record and reported dates, weight, volume, value, origin/destination, ports, HS levels, and party identifiers/attributes. Operators include equality, sets, existence, ranges, geography, and Boolean groups. A listed field is not proof it is populated for every country.[^51] |
| Text targeting | The query documentation separates text, target fields, and operators. Searching goods descriptions avoids company-name-only matches; exact terms and AND logic differ from the broader defaults.[^52] |
| Source and history scope | API global search uses common fields and a five-year window; individual sources can expose longer history and source-specific fields. Item datasets and shipment datasets can represent different grains.[^53] |
| Alerts and lifecycle | Panjiva advertises saved-search alerts for new matching companies or shipment activity and lead-list export. A native sales-stage/task/remediation lifecycle is not established by the reviewed sources.[^47] |
| Integration and export completion | Large API searches use an asynchronous job, a job identifier, status, and a download link, with CSV/JSONL results and access-dependent limits. This is concrete documentation of a result-generation lifecycle.[^54] |

### Provenance, Colombia, and unknowns

The API source enumeration explicitly includes `col-imports` and `col-exports`; it also says available sources depend on the customer organization.[^53] This is stronger than a generic global claim: **Colombia import and export source keys are documented**. It still does not verify an account's entitlement, latest refresh, party completeness, transport coverage, history, or reconciliation to official Colombian totals.

S&P's dataset catalog identifies publicly available customs declarations and trade-bureau statistics as sources, marks reporting frequency and latency variable, and marks the dataset as not point-in-time. It lists API, cloud, desktop, and feed delivery paths.[^55] Therefore, using current history to reproduce what was knowable at an earlier date requires additional evidence; a download date alone does not establish historical availability.

Identity normalization and inferred classification/value fields should remain visible in any CPDI translation. The reviewed documentation does not independently prove entity resolution or every field's fidelity. A shipper or consignee can be a logistics intermediary, and absence of an entity-linked shipment cannot establish absence of trade.

**CPDI recommendation.** Make the selected data source and period part of the search itself. Show “matching shipments in this search” on company rows, and explain the difference from all available company activity. Preserve raw party names, normalized identities, source IDs, role, product wording, code/version if known, relevant units, and event/reporting dates. Let users inspect records that have no resolved company.

Company and shipment views should share the same evidence scope. A country or source change should refresh the available filters and identify unsupported fields rather than silently broadening the query. Keep shipment and item counts distinct; warn about mirrored or duplicated records through explicit inclusion accounting. A saved export should freeze the query, result scope, selected fields, evidence date, and completion manifest.

### Proposed acceptance tests

| ID | Scenario | Required CPDI result |
|---|---|---|
| P01 | A company has many records but only a few match the current product/period | The row reports the matching count, and the drill-down returns exactly that set. |
| P02 | A search term appears only in a company name | A goods-description-only query excludes that record; a broader field query explains why it matches. |
| P03 | A user changes country/source and requests an unsupported field or history range | CPDI shows the source limitation and requires an explicit scope adjustment; it does not turn unavailable data into zero activity. |
| P04 | Item records, shipment records, and a mirrored transaction overlap | Metrics state their grain; duplicate handling and exclusions are inspectable, and totals avoid double counting. |
| P05 | A large export is accepted but later fails or completes partially | The saved job remains pending/failed/partial as appropriate; only a verified finished file is labeled ready, with query and row-count manifest. |

## Cross-product CPDI behavior

### Two user entrances, one durable case

**Recommendation.** The customer entrance should ask what is being sold and to whom, then return buyers supported by relevant transactions, notices, or planning signals. The supplier entrance should ask what is needed and where, then return candidates supported by observed supply activity or capability evidence. Both should lead to a comparable company view and a saved case. No extra product mode is needed merely to inspect the same evidence from the opposite party role.

A case should contain a name and objective, parties and their roles, query scope, linked source records, observations, unresolved questions, decisions, owner, next action, due date, internal stage, activity history, and export history. These are product requirements, not a prescription for database tables, services, or frameworks.

| Concept | Meaning CPDI should preserve | Misinterpretation to prevent |
|---|---|---|
| Source record | An identifiable publication, transaction, or document and its version | An AI summary treated as the original record |
| Observed relationship | A buyer/seller, award, or other edge supported within a period and source | A permanent exclusive commercial relationship |
| Signal | A source-backed change or possible future event | Confirmed buyer intent or an open tender |
| Fit | Alignment with the user's stated criteria | Eligibility, supplier approval, or probability of winning |
| Pursuit stage | The team's chosen workflow position | Government procurement status |
| Assessment | A dated judgment with rationale and unknowns | A timeless fact about the company |
| Export/transfer | A versioned result with scope and a completion receipt | Success merely because a request was accepted |

### Evidence, coverage, and unknowns

**Recommendation.** Every material observation should open its supporting evidence in one action. Preserve the publisher/source, source record identifier, original URL where available, source event date, publication/reporting date when known, ingestion time, version, and transformation or inference label. For summaries, retain the relevant passage or structured fields and the version summarized. For relationships, retain the party roles and entity-match basis.

Missing states should distinguish: no matching record within an available scope; field not reported; dataset not available; access not available; source stale; retrieval failed; ambiguous identity; conflicting evidence; and inferred value awaiting review. These states need concise, local explanations next to the affected value. They should not become a global warning screen that blocks ordinary research.

For Colombian use, publication names and local identifiers should come from the validated sources connected to CPDI. Display each classification system by its actual name and version; do not silently equate a procurement category with HS, NAICS, SIC, or another classification. A proposed crosswalk must remain an explicit mapping with evidence and uncertainty. Distinguish buyer location, supplier legal address, facility location, place of performance, and shipment origin/destination.

### Alerts, next actions, and integration

**Recommendation.** A saved search should retain its operators, inclusions/exclusions, source scope, rolling versus fixed dates, sorting, and selected fields. Monitoring should detect new matches and material changes to existing evidence. Each alert should explain why it matched, what changed, and which case or owner is affected. Repeated ingestion of identical evidence should not repeatedly notify the team.

A task is an accountable next action with a due date and status, linked to the case and relevant evidence. Creating a case should offer a next action without forcing an outbound message. External communication, a CRM record, a completed task, and an official procurement response are different outcomes with different receipts.

Exports should include source links, identifiers, scope, dates, units, unknowns, and the user's conclusions. CRM transfers should show object/field mappings and destination identity, preserve nulls and source meaning, and report missing fields, truncation, overflow, and partial failures. Retry handling should reconcile existing destination records before creation. These requirements are especially important given the concrete integration limitations documented by GovSpend and Deltek.[^26][^27][^43]

### Shared acceptance tests

All fixtures below are synthetic or use independently approved public evidence. Numerical examples are test inputs, not vendor or Colombia coverage claims.

| ID | Scenario | Required CPDI result |
|---|---|---|
| X01 | A user follows customer discovery → evidence → case → next action → export, then reloads | The entire journey persists; the export can be downloaded and reconciles to the saved case version. |
| X02 | A user follows supplier discovery → comparison → unresolved requirement → decision → monitoring | The final decision retains the requirement, comparisons, unknowns, evidence, owner, and future review condition. |
| X03 | A source returns no match, an unavailable field, denied access, and an error in separate fixtures | Four distinct states appear; none is silently converted into zero, no risk, or no activity. |
| X04 | A generated summary makes a claim unsupported by its attached source | The claim cannot be presented as verified; its evidence link does not falsely support it, and the unsupported portion remains flagged for review. |
| X05 | A saved search combines alternatives, exclusions, and a rolling date range | Reopening preserves logic; the period advances only as specified. An export records the exact resolved period used. |
| X06 | A source correction arrives and the same corrected record is ingested twice | One material change is recorded and notified; prior versions remain available and the duplicate creates no second alert. |
| X07 | Two users edit a case while a source refresh occurs | User decisions and source revisions remain separate; conflicting user edits are surfaced instead of silently losing one. |
| X08 | A search advertises a country but required fields are unavailable for it | CPDI exposes the actual coverage and field limitations before qualification/export; it makes no comprehensive-country claim. |

## Decision and evidence gaps

**Recommended product direction.** The first complete experience should finish a defensible customer or supplier decision, not merely produce a ranked list. Stotles contributes the durable opportunity and pursuit workflow; GovSpend contributes transaction-to-buyer navigation and amendment history; Panjiva contributes precise source and aggregation semantics; Craft contributes accountable investigation; Beroe contributes requirement-based supplier comparison; Trademo contributes behavioral prospect signals; GovWin IQ contributes capture context and explicit analyst interpretation.

**Unresolved validation.** Public sources do not establish hands-on quality for any product. Before any claim of vendor parity, current account-level behavior would need to be exercised: search operators, evidence links, entity matching, missing-data states, persistence, change monitoring, file downloads, and integration receipts. Before any Colombia coverage claim, validation would need a source/direction/mode/period/field coverage statement and independently inspectable sample records. Neither kind of validation is represented as completed here.

The acceptance tables specify **43 proposed tests**: five derived from each product and eight shared journey/evidence checks. They are reviewable product requirements, not executed tests or claims about the current CPDI implementation.

## Sources

All sources below are official vendor, publisher, help-center, tutorial, release-note, or API materials. All were consulted for this assessment as of September 11, 2026. “Undated” means no reliable publication date was established; website copyright and search-engine crawl dates are not treated as publication dates. A vendor source is primary evidence of its own documentation and claims, not independent evidence that those claims are true. Numbered footnotes link to the exact supporting material.

[^1]: Beroe. [Beroe Live.ai](https://www.beroeinc.com/beroe-live-ai/). Undated product page. Platform scope, curated/human-supported intelligence, and collaboration/integration claims.
[^2]: Beroe. [Supplier Watch](https://www.beroeinc.com/supplier-watch/). Undated product page. Discovery, supplier monitoring, and disruption modules.
[^3]: David Doyle / Beroe. [The next chapter in supplier discovery: Beroe and Forestreet](https://www.beroeinc.com/resource-centre/insights/the-next-chapter-supplier-discovery-beroe-and-forestreet/). 2026 article; exact publication date not established. Standard/advanced discovery, named filters, shortlist/export.
[^4]: Beroe. [Supplier Discovery](https://www.beroeinc.com/supplier-watch/supplier-discovery/). Undated product page. Company information, classifications, Momentum Score, and similarity claims.
[^5]: Beroe. [Supplier Risk Monitoring](https://www.beroeinc.com/supplier-watch/supplier-risk-monitoring/). Undated product page. Risk scores, expert review, mitigation, and notifications.
[^6]: Beroe. [DataHub](https://www.beroeinc.com/datahub/). Undated product page. Curated information and REST/API/MCP delivery claims.
[^7]: Trademo. [Intel](https://trademo.com/intel). Undated current product page. Prospecting, qualification, monitoring, Colombia country listing, and forthcoming outreach section.
[^8]: Trademo. [Source Atlas](https://trademo.com/source-atlas). Undated current product page. Sourcing, filtering, evaluation, and forthcoming RFQ/engagement section.
[^9]: Trademo. [A Step-by-Step Guide to Use Trademo Intel Efficiently](https://www.trademo.com/blog/a-guide-to-use-trademo-intel-efficiently). October 29, 2020. Historical US ocean-import interface, prospect lists, alerts, and exports.
[^10]: Trademo. [Trademo APIs](https://www.trademo.com/apis). Undated official API catalog. Company lists/profiles, shipment retrieval, and probable company matching; catalog rather than executed API evidence.
[^11]: Craft. [Supplier Intelligence](https://global.craft.co/solution/supplier-intelligence/). Undated product page. Discovery, comparison, scans, case management, and data-fabric claims.
[^12]: Craft. [Platform](https://global.craft.co/platform/). Undated current product page. Portfolios, tasks, source/threshold/rationale traceability claims, collaboration, and ownership.
[^13]: Craft. [Craft for Federal Government](https://global.craft.co/wp-content/uploads/2024/06/Craft-for-FedGov-eBook.pdf). 2024 official brochure, especially PDF pages 9–12. Company investigation, alert timelines, profile downloads, notes, case ownership, and portfolio checks. Dated vendor literature.
[^14]: Craft. [API Introduction](https://docs.craft.co/). Undated developer documentation. Company Data and Alerts APIs, GraphQL and JSON conventions.
[^15]: Craft. [Alerts API Introduction](https://docs.craft.co/alerts-api/intro). Documentation displayed an update age of three years when consulted. Company/event/date query scope and access requirements.
[^16]: GovSpend. [Searching in Spending & POs](https://support.govspend.com/searching-in-spending-and-pos). Undated help article. Search modes, result pivots, PO details, tasks/notes/tags, and agency-dependent detail.
[^17]: GovSpend. [How to Shop Local from the Agency Launchpad](https://support.govspend.com/how-to-shop-local-from-the-agency-launchpad). Undated help article with 2024 screenshots. Product search, agency radius, Companies, and Sales workflow.
[^18]: GovSpend. [How to Create and Customize a Search](https://support.govspend.com/how-to-create-and-customize-a-search). Undated help article. Keywords/operators, exclusions, saved searches, sharing, and export jobs.
[^19]: GovSpend. [Searching in Bids & RFPs](https://support.govspend.com/searching-in-bids-and-rfps). Undated help article. Bid sorting, source details, AI overview, historical files, amendments, and follow-up tools.
[^20]: GovSpend. [Searching in Co-ops & Contracts](https://support.govspend.com/searching-in-co-ops-and-contracts). Undated help article with January 2026 screenshots. Rolling dates and connected saved searches.
[^21]: GovSpend. [Opportunities Module: Overview](https://support.govspend.com/beta-opportunity-dashboard-overview). Undated help article with August 2026 screenshots. Access condition, profile matching, procurement and public-web signals. The URL retains “beta”; the report relies on the explicit access condition rather than inferring release status from the URL alone.
[^22]: GovSpend. [Opportunities Module: How to Guide](https://support.govspend.com/opp-module-how-to-guide). Undated help article. Feed filters, signal types, dates, favorites, hiding, and feedback.
[^23]: GovSpend. [Saved Search Alerts: Product Release Notes](https://explore.govspend.com/hubfs/Release%20Notes/ExternalReleaseNotes_SSA.pdf). Undated official release-note PDF, especially pages 4–8. Per-search controls, event groups, and delivery timing.
[^24]: GovSpend. [Opportunities: Taking Action](https://support.govspend.com/opportunities-taking-action). Undated help article with 2026 illustrations. Signal provenance fields, digests, CRM, native email handoff, linked PDF limits, CSV/Excel export.
[^25]: GovSpend. [Data Overview: Spending & POs](https://support.govspend.com/data-overview-spending-pos). Undated source-methodology help article. Public-record collection, automated collection, refresh target, and collection delay.
[^26]: GovSpend. [CRM Integration: FAQs & Best Practices](https://support.govspend.com/crm-integrations-faqs). Undated help article. Upserts, mapping-related duplicates, scheduled limits, placeholder dates, and truncation.
[^27]: GovSpend. [CRM Integration: Error Logging & Troubleshooting](https://support.govspend.com/crm-integration-error-logging-troubleshooting). Undated help article with June 2025 screenshot. Record-level status, mapping, timestamps, and errors.
[^28]: Stotles. [Filtering and saving views in your notice feed](https://help.stotles.com/filtering-and-saving-views-in-your-notice-feed). Undated help article. Views, named filters, scope-limited buyer selectors, and shared saved views.
[^29]: Stotles. [How to Create an Opportunity](https://help.stotles.com/create-an-opportunity). Undated help article. Exact creation sequence and supported starting objects.
[^30]: Stotles. [Migration guide: Qualified notices to Opportunities](https://help.stotles.com/migration-guide-qualified-notices-to-opportunities). Describes the March 2025 migration. Supersession of notice qualification and initial opportunity stage.
[^31]: Stotles. [How to build proactive, early pipeline with expiring contracts](https://help.stotles.com/how-to-use-expiring-contracts). Undated legacy workflow article. Expiry discovery and prior-award context; Pre-engage/My Notices lifecycle superseded by source 30.
[^32]: Stotles. [How to Enrich an Opportunity](https://help.stotles.com/how-to-enrich-an-opportunity). Undated help article with March 2025 screenshots. Linked research, contact and buyer filtering, assignee, value, reminders, and comments.
[^33]: Stotles. [How do the new filters and keyword search work in Stotles?](https://help.stotles.com/how-do-filters-and-keyword-search-work-in-stotles). Undated help article. Boolean change and distinction between temporary keywords and signal settings.
[^34]: Stotles. [How to Progress an Opportunity through the Funnel](https://help.stotles.com/how-to-progress-opportunties-through-the-funnel). Undated help article. Exact stage names, manual progression, and CRM/export handoff.
[^35]: Stotles. [How to set up your email alerts](https://help.stotles.com/how-to-set-up-your-email-alerts). Undated help article. Saved-view cadence, assignments, and mentions.
[^36]: Stotles. [Pushing a notice to your CRM](https://help.stotles.com/pushing-a-notice-to-your-crm). Undated help article. Salesforce/HubSpot objects, source URL, required fields, and existing-account requirement.
[^37]: Stotles. [Where does Stotles capture data from?](https://help.stotles.com/where-does-stotles-capture-data-from). Undated source-description article. Named procurement portals and additional information types.
[^38]: Stotles. [Understanding your Stotles notice page](https://help.stotles.com/understand-uour). Undated help article. Proprietary Signal Score and dependence on user settings.
[^39]: Logan Ferro / Deltek. [Leverage Best Fit Searches for Your Go-To-Market Planning with GovWin IQ](https://www.deltek.com/resources/articles/leverage-best-fit-searches-with-govwin-iq/). March 7, 2024. Search/filter behavior, coverage positioning, saved updates, and fit factors.
[^40]: Deltek. [Build a Pipeline of Government Subcontracting Opportunities with GovWin IQ](https://www.deltek.com/resources/articles/find-government-subcontracting-opportunities/). November 1, 2023. Analyst-applied subcontracting tags, exact filters, and agency/partner research.
[^41]: Deltek. [Gain a Holistic View of Subcontracting with GovWin IQ](https://www.deltek.com/resources/articles/govwin-surfacing-sub-awards/). Publication date not established. Sub-award/company views and Excel export/deduplication.
[^42]: Deltek. [GovWin IQ for State, Local and Education](https://www.deltek.com/products/govwin/sled/). Undated current product/package page. Opportunity types, activity tracking, notifications, documents, and package boundaries.
[^43]: Deltek. [Costpoint GovWin IQ Integration Setup Guide](https://help.deltek.com/PRODUCT/COSTPOINT/8.2/GA/CGIISG_Costpoint_GovWin_IQ_Integration_Setup_Guide.html). Costpoint 8.2 online documentation, with subsequently maintained integration notes. Identifier prefixes, published assessments, stage/field mapping, and separate update/sync dates; scoped to this integration.
[^44]: Deltek. [Smarter Pursuit, Faster Wins: Transforming How GovCons Win New Business](https://www.deltek.com/resources/articles/govcon-ai-opportunity-proposal-tools/). April 2, 2026. Ask Dela record scope and source links; separate proposal-product discussion.
[^45]: Deltek. [GovWin course catalog](https://enablement.deltek.com/course-catalog/?product=8). Undated live catalog. Salesforce Connector and search/notification training descriptions; course listing rather than observed execution.
[^46]: Logan Ferro / Deltek. [GovWin IQ Analyst Research Requests AI Can't Answer](https://www.deltek.com/resources/articles/govwin-iq-analyst-research-requests-ai-cant-answer/). 2026 article; exact publication date not established. Vendor-reported correction, enrichment, and incomplete-reporting cases.
[^47]: S&P Global / Panjiva. [Panjiva Supply Chain Intelligence](https://panjiva.com/). Undated current product page. Search inputs, company relationships, alerts, export, and feed/CRM claims.
[^48]: S&P Global Market Intelligence. [Panjiva tutorial: Company Profiles](https://pages.marketintelligence.spglobal.com/Panjiva-Jump-Start-Company-Profiles.html). Undated official tutorial. Buyer/supplier/combined profiles and linked activity. The page metadata title differs from the visible tutorial heading; the heading is used here.
[^49]: S&P Global Market Intelligence. [Panjiva tutorial: Shipment Search](https://pages.marketintelligence.spglobal.com/Panjiva-Jump-Start-Shipment-Search.html). Undated official tutorial. Dataset selection, fields, exports, and unlinked shipment records.
[^50]: Panjiva. [API documentation: Company Search](https://panjiva.com/api-guide/retrieving-records/companies). Undated specification. Shipment-based company grouping, dual roles, scoped record counts, and sorting.
[^51]: Panjiva. [API documentation: Strict Filters](https://panjiva.com/api-guide/data-selection/filters). Undated specification. Typed filters, operators, Boolean grouping, and shipment/party fields.
[^52]: Panjiva. [API documentation: Free Text Search](https://panjiva.com/api-guide/data-selection/queries). Undated specification. Field groups, text operators, and exact versus broad matching.
[^53]: Panjiva. [API documentation: Data Sources](https://panjiva.com/api-guide/data-selection/data-sources). Undated specification. Global history limit, individual and item sources, `col-imports`/`col-exports`, and organization entitlements.
[^54]: Panjiva. [API documentation: Large Searches](https://panjiva.com/api-guide/retrieving-records/async). Undated specification. Asynchronous export jobs, status/downloads, formats, and access limits.
[^55]: S&P Global Marketplace. [Panjiva Supply Chain Intelligence dataset](https://www.marketplace.spglobal.com/en/datasets/panjiva-supply-chain-intelligence-%2822%29). Undated official dataset catalog. Source type, variable latency/frequency, non-point-in-time designation, and delivery channels. Catalog metadata was available in the official page's indexed text; the opened page did not expose a readable body.

# Company discovery and screening: evidence-backed CPDI product requirements

Checked 2026-09-11. Scope: six vendors’ public official documentation and product pages. These are documented capabilities or publisher claims, **not hands-on acceptance, measured accuracy, contractual entitlements, or proof of Colombian coverage**. No authenticated trials, customer data, vendor API calls, purchases, or forms were used. CPDI recommendations below are design proposals, not statements of current implementation. Source references give publisher, exact page title, URL, and check date; no marketing population counts are used.

## 1. Dun & Bradstreet — distinguish prospecting, identity and third-party work

**Documented workflow.** Hoovers supports selecting companies into a static list or saving criteria as a dynamic SmartList. CSV import maps columns and returns matched/unmatched results; identifiers can include D‑U‑N‑S or company name with location. Lists can be shared, downloaded, or sent to an entitled CRM integration, with destination record type and owner choices. SmartList membership can change without manual additions. This is a useful distinction between an analyst’s selected portfolio and a prospecting query. [D1]

**Integration and outputs.** The public Direct+ documentation landing separates Identity Resolution, Search, Enrich, batch delivery and Monitoring. It is not sufficient evidence of current authenticated request schemas or matching thresholds. D&B’s compliance product page separately advertises onboarding/KYB, screening, due diligence and ongoing risk-change workflows; those are product claims, not demonstrated effectiveness. [D2][D3]

**Adopt / do not claim.** Adopt explicit search → candidate selection → enrichment → review steps and static-versus-dynamic list semantics. Do not equate finding a prospect with verifying a legal identity, or a D&B identifier with a Colombian tax identifier. Public documentation does not establish CPDI’s rights to copy the database, redistribute contacts, or enable every integration; subscription-dependent exports are explicit. [D1][D2]

## 2. Moody’s Orbis — company comparison with provenance and uncertainty

**Documented workflow.** Orbis describes company discovery and comparison using financials, industry classifications, ownership and corporate structures. It distinguishes reported data from estimates/modelled financials and offers screening through additional modules. Delivery options include a web interface, APIs, connectors and bulk feeds. These are publisher-described capabilities; no API payload or commercial subscription was tested. [M1]

**Evidence and coverage boundaries.** Moody’s distinguishes registered beneficial owners from calculated ownership. Its entity-intelligence page describes most Orbis data as updated weekly, with faster selected datasets and separate live-registry connectivity. Consequently, “Orbis data” is not uniformly a live registry response. Filing obligations affect available private-company information, and standardization is not proof that every company has comparable financial coverage. [M1][M2]

**Adopt / do not claim.** Display reported/estimated/calculated labels, periods and source dates before comparisons. Keep registered ownership distinct from an inferred ownership calculation. Do not label missing financials zero, present modelled values as filings, call an Orbis-derived metric a Moody’s credit rating, or advertise universal Colombian company/UBO completeness. The reviewed pages do not establish redistribution, retention or derived-product rights for CPDI. [M1][M2]

## 3. LSEG World-Check — durable screening cases and human remediation

**Documented workflow.** The API quickstart supports API automation followed by UI review. Case input includes a name and secondary identifiers, with selected screening providers; groups organize cases. Cases retain screening inputs, matches and audit information, and support resolution, assignment and reporting. A customer-facing `caseId` differs from the API’s `caseSystemId`: an integration must preserve their mapping. [W1]

**Integration and states.** The API catalogue describes review/resolution, ongoing screening, webhooks, internal watchlists and report exports. Media Check and UBO capabilities are add-ons rather than evidence that every subscription includes them. API access itself requires appropriate licensing; access to the web product does not automatically grant API entitlement. [W1][W2]

**Adopt / do not claim.** A CPDI screening result should become a reviewable case, not an automatic rejection. Preserve provider IDs independently of local IDs; record the selected providers and analyst disposition. Treat callbacks as prompts to reconcile authoritative state, not final decisions. Do not promise regulatory approval, complete adverse-media coverage, or World-Check equivalence from a public-company directory. No retention/deletion entitlement or current tenant configuration was verified. [W1][W2]

## 4. LexisNexis Risk Solutions — screening workflow is not the content licence

**Publisher-described workflow.** Bridger Insight XG accepts portfolio/new-customer screening through batch or API workflows, configurable screening settings, match prioritization, continuing checks and audit/reporting. WorldCompliance Data is the underlying content offering, also delivered as files or through other integrations; it is not synonymous with the Bridger case-management experience. Exact API schemas, failure states and measured false-positive performance were not verified. [L1][L2]

**Evidence and restrictions.** WorldCompliance describes sanctions, PEP, enforcement, adverse-media and ownership/control information, with identifiers and update information. Its disclaimer warns that public/commercial records may contain errors. It explicitly says the product is not a consumer report and must not be used for eligibility decisions covered by the US FCRA, including covered credit, insurance or employment uses. This is a publisher-stated restriction, not a legal determination about every CPDI use case. [L2]

**Adopt / do not claim.** Separate content subscription, screening execution and analyst decision. Preserve the category and source of a finding; an adverse-media mention, PEP entry and sanction are not interchangeable. Do not reuse this content for a new eligibility purpose merely because an API response is accessible. No Colombian coverage depth, universal freshness, redistribution rights or autonomous decision accuracy was established. [L1][L2]

## 5. Sayari — resolution followed by source-linked relationship investigation

**Documented workflow.** Resolution accepts a name and benefits from jurisdiction, address, entity type and identifiers. It returns candidate entity IDs, match strength and explanations of matching inputs. Name-only resolution may be weak; documentation examples are illustrative rather than promises of stable scores. [S1]

**Investigation outputs.** The endpoint overview distinguishes exploratory entity search from resolution, then offers entity profiles, relationship traversal, source metadata and record retrieval. Records can expose a document reference. Projects save entities and notifications support change workflows. The attribute model preserves dates, jurisdiction-qualified identifier types and contextual attributes; its risk-event fields distinguish procedural stages and clearance/dismissal information. [S2][S3]

**Adopt / do not claim.** Let users inspect why a candidate matched, then traverse typed, evidenced relationships with explicit dates and gaps. A displayed relationship is not automatically beneficial ownership, control or a legal sanctions conclusion. Preserve raw source wording alongside reviewed normalization rather than copying another provider’s ontology as Colombian legal meaning. The reviewed pages do not settle CPDI’s document-storage, redistribution, personal-data or commercial API entitlements. No country-specific completeness or actual match accuracy was tested. [S1][S2][S3]

## 6. OpenSanctions — transparent matching primitives, not a complete managed workflow

**Documented API outputs.** Matching responses provide scores, explanations and provenance; a score describes identity similarity, not risk. Statement-level evidence and timestamp semantics matter: a provider change timestamp is not necessarily the original publication date. These response contracts support an evidence inspector, not an automatic risk verdict. [O3]

**Review and monitoring.** OpenSanctions explicitly supplies building blocks rather than a dedicated managed case/monitoring product. Its guide separates identity resolution from business relevance and recommends handling identifier merges, deletions and periodic full re-screening, not just tracking previously matched profiles. [O4]

**Rights.** Non-commercial bulk use and commercial licensing are different permissions. Open-source software does not make commercial data reuse unrestricted. Commercial access and permitted redistribution must be settled before CPDI integration. [O5]

**Adopt / do not claim.** Separate discovery, similarity, relevance and disposition; expose evidence and covered datasets. Do not turn no match into “safe,” treat a threshold as calibrated CPDI accuracy, infer worldwide corporate completeness, or describe self-built monitoring as a vendor-managed guarantee. [O3][O4]

## Twelve implementable CPDI requirements

These are proposed CPDI contracts and acceptance conditions, **not copied vendor state enums or claims that CPDI already implements them**. Evidence motivates the design; stricter safeguards are CPDI recommendations.

| ID | Proposed behavior and concrete acceptance condition | Traceable basis |
| --- | --- | --- |
| CS-01 | **Separate tasks and results.** Offer company discovery, selected-identity review and screening as distinct actions. A discovery candidate cannot set a screening disposition. Show dataset scope and `partial`/unavailable sources alongside results; a source timeout must not render as “no findings.” | Direct+ capability separation [D2]; exploratory search versus resolution [S2]. |
| CS-02 | **Resolve with typed identifiers.** Accept corporate name plus optional identifier scheme/jurisdiction; retain literal observations and conflicts. Show candidate match reasons and ambiguity. Exact identifier conflict blocks automatic linkage; a typo suggestion never becomes an alias or selected identity without review. | Resolution inputs/explanations [S1]; identifier jurisdiction [S3]. |
| CS-03 | **Account for every imported row.** Preview column mapping before processing, preserve tenant-scoped original row references, and export per-row matched/ambiguous/unmatched/invalid/failed outcomes. Assert outcome totals equal input totals; rerunning a completed import cannot silently duplicate portfolio membership. | Hoovers column mapping and match results [D1]; batch screening [L1]. |
| CS-04 | **Make saved-list semantics explicit.** A selected portfolio preserves membership; a saved query reevaluates criteria. Record query revision and membership additions/removals, with a review step before applying them to a monitored portfolio. Test that changing discovery results does not silently change a static list. | Static lists versus SmartLists [D1]. |
| CS-05 | **Make evidence inspectable and typed.** Each material assertion links to publisher/source, record reference, retrieval time and any known source-effective date. Separate official-source assertion, customer declaration and CPDI derivation. Missing provenance blocks authoritative presentation; a pipeline timestamp cannot masquerade as a publication date. | Record/source endpoints [S2]; temporal attributes [S3]; response provenance/time semantics [O3]. |
| CS-06 | **Gate financial comparison, not merely display formatting.** Require source/revision-bound currency, scale, period, accounting scope and reported/estimated status before numerical comparison. Mark unsupported comparisons unavailable. Tests reject mixed consolidated/standalone populations, unknown scales and estimates presented as filings. | Orbis standardization and modelled/reported distinction [M1]; attributed financial dates/currency [S3]. |
| CS-07 | **Use evidenced ownership edges.** Every displayed edge has direction, relationship type, source and date; percentages and calculation rules are optional but explicit. Distinguish registered UBO from calculated paths. Unknown ownership is not zero, and a graph path alone cannot assign a sanctions finding. | Registered/calculated distinction [M2]; traversal and source records [S2]. |
| CS-08 | **Persist a reviewable case.** Keep local case ID and provider ID mappings, tenant scope, assignee, selected screening configuration, evidence references and append-only decision history. Export a permission-scoped report containing unresolved findings and unavailable sources. Reopening must reproduce the reviewed evidence version rather than silently substitute current results. | Case IDs, groups, assignment and audit [W1]; report exports [W2]. |
| CS-09 | **Separate identity resolution, relevance and decision.** Use independent fields for identity match/mismatch/unresolved, policy relevance and analyst disposition/reason. A numerical similarity score cannot populate risk severity. Test a strong identity match to an irrelevant category and an unresolved ambiguous hit without forcing either into “approved/rejected.” | Score is not risk [O3]; resolution versus relevance [O4]. |
| CS-10 | **Monitor changes, including gaps.** Persist last successful screening, selected datasets and configuration. Reconcile callback/change events idempotently; route substantive changes and identity merges for review. Support delisting/corrections and periodic full re-screening so newly listed entities can be found. Failed refresh means stale monitoring, not “unchanged.” | Webhooks and ongoing screening [W2]; monitoring limits and re-screening [O4]. |
| CS-11 | **Bound integrations and expose real job progress.** Asynchronous batch state distinguishes queued/running/partial/succeeded/failed/cancelled, with per-row reconciliation, bounded retries and explicit budgets. CRM/export requires destination, scope and user approval before transmission. Test a timed-out callback and duplicate retry without duplicate outward delivery; billing rules require the selected provider contract. | API/batch offering [L1]; subscription-dependent CRM export [D1]. |
| CS-12 | **Enforce rights and purpose before acquisition or export.** Maintain per-source entitlement, allowed purpose, retention, redistribution and field-level access decisions. Unknown permission blocks external integration/export; tenant roles separately authorize import, review and export. Test that public documentation or an open-source client cannot enable a paid dataset, an add-on, or an excluded eligibility use. | API/add-on licensing [W1][W2]; commercial-use licence [O5]; publisher purpose restriction [L2]. |

### Recommended delivery boundary

First deliver a company-selection and evidence-review workflow: distinguish source observations, account for missing/failed data, save genuine portfolios, and produce reproducible reviewed reports. Batch import and monitoring follow the same case/evidence contract rather than becoming separate opaque tools. Ownership inference, adverse-media collection, contact prospecting, automated eligibility and licensed-vendor enrichment remain separately gated capabilities—not implied benefits of a larger names/NIT directory.

Before selecting any vendor, obtain contractual answers for Colombian source coverage and refresh, identifier/field availability, evidence retention, end-user display, redistribution, subprocessor/data location, and the intended decision purpose. Public pages inspected here do not resolve these questions uniformly. No public scale count, similarity score, product screenshot, or planned screen establishes CPDI coverage, accuracy, legal compliance or delivery.

## Official source register

The 15 selected pages below were checked **2026-09-11**, with two or three pages per vendor. Product pages are identified separately from operational documentation; undated pages are not assigned invented publication dates.

- [D1] **Dun & Bradstreet**, *Working With Lists (D&B Hoovers)* — official product-community guide, published 2024-10-23; sections creating lists, importing, sharing and exporting. <https://community.dnb.com/additional-resources-for-hoovers-76/working-with-lists-d-b-hoovers-761>. Checked 2026-09-11.
- [D2] **Dun & Bradstreet**, *D&B Direct+ Documentation* — public documentation landing, capability navigation only; authenticated specifications not inspected. <https://directplus.documentation.dnb.com/>. Checked 2026-09-11.
- [D3] **Dun & Bradstreet**, *Make Defensible Decisions Across Compliance, KYB, and Third-Party Risk* — official product page, publisher claims. <https://www.dnb.com/en-us/solutions/risk/compliance-risk.html>. Checked 2026-09-11.
- [M1] **Moody’s**, *Orbis database: Global private company data and intelligence* — official product page; financials, ownership, delivery and availability sections. <https://www.moodys.com/web/en/us/capabilities/company-reference-data/orbis.html>. Checked 2026-09-11.
- [M2] **Moody’s**, *Decision-Grade Entity Intelligence* — official product/FAQ page; update cadence, live-registry distinction, registered/calculated ownership and resolution. <https://www.moodys.com/web/en/us/capabilities/company-reference-data/decision-grade-entity-intelligence.html>. Checked 2026-09-11.
- [W1] **LSEG**, *World-Check One API — Quickstart* — developer documentation; entitlement, case workflow and identifier sections. <https://developers.lseg.com/en/api-catalog/customer-and-third-party-screening/world-check-one-api/quick-start>. Checked 2026-09-11.
- [W2] **LSEG**, *World-Check One API* — API catalogue; case management, screening, add-ons, webhooks and licensing. <https://developers.lseg.com/en/api-catalog/customer-and-third-party-screening/world-check-one-api/>. Checked 2026-09-11.
- [L1] **LexisNexis Risk Solutions**, *Bridger Insight® XG: Automate Compliance Screening* — official product page, publisher workflow claims. <https://risk.lexisnexis.com/global/en/products/bridger-insight-xg>. Checked 2026-09-11.
- [L2] **LexisNexis Risk Solutions**, *WorldCompliance™ Data: Trusted Compliance Database* — official product page, content/delivery description and footer usage disclaimer. <https://risk.lexisnexis.com/global/en/products/worldcompliance-data>. Checked 2026-09-11.
- [S1] **Sayari**, *Resolution* — API guide; inputs, matching and illustrative response explanation. <https://documentation.sayari.com/api/guides/resolution>. Checked 2026-09-11.
- [S2] **Sayari**, *Endpoint Overview* — API documentation; search/resolution, entity, traversal, source/record and project endpoints. <https://documentation.sayari.com/api/key-concepts/endpoint-overview>. Checked 2026-09-11.
- [S3] **Sayari**, *Attributes* — ontology documentation; temporal attributes, identifier, financial and risk-event fields. <https://documentation.sayari.com/sayari-library/ontology/attributes>. Checked 2026-09-11.
- [O3] **OpenSanctions**, *The response* — API documentation; scores, explanations, provenance and dates. <https://www.opensanctions.org/docs/api/response/>. Checked 2026-09-11.
- [O4] **OpenSanctions**, *Building a monitoring workflow* — implementation guidance; resolution/relevance, changes, merges and re-screening. <https://www.opensanctions.org/docs/monitoring/>. Checked 2026-09-11.
- [O5] **OpenSanctions**, *Free and non-commercial use* — publisher licence/exemption guidance. <https://www.opensanctions.org/docs/commercial/exemption/>. Checked 2026-09-11.

[D1]: https://community.dnb.com/additional-resources-for-hoovers-76/working-with-lists-d-b-hoovers-761
[D2]: https://directplus.documentation.dnb.com/
[D3]: https://www.dnb.com/en-us/solutions/risk/compliance-risk.html
[M1]: https://www.moodys.com/web/en/us/capabilities/company-reference-data/orbis.html
[M2]: https://www.moodys.com/web/en/us/capabilities/company-reference-data/decision-grade-entity-intelligence.html
[W1]: https://developers.lseg.com/en/api-catalog/customer-and-third-party-screening/world-check-one-api/quick-start
[W2]: https://developers.lseg.com/en/api-catalog/customer-and-third-party-screening/world-check-one-api/
[L1]: https://risk.lexisnexis.com/global/en/products/bridger-insight-xg
[L2]: https://risk.lexisnexis.com/global/en/products/worldcompliance-data
[S1]: https://documentation.sayari.com/api/guides/resolution
[S2]: https://documentation.sayari.com/api/key-concepts/endpoint-overview
[S3]: https://documentation.sayari.com/sayari-library/ontology/attributes
[O3]: https://www.opensanctions.org/docs/api/response/
[O4]: https://www.opensanctions.org/docs/monitoring/
[O5]: https://www.opensanctions.org/docs/commercial/exemption/

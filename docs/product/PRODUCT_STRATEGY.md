# Colombian intelligence workspace

## September 11 refinement

Start with the [final commercial and counterparty plan](FINAL_PRODUCT_PLAN.md)
and [19-product global benchmark](GLOBAL_BENCHMARK.md). They refine the initial
buyer priority, navigation and delivery sequence below into three connected
workflows: find customers, source suppliers, review a relationship. Existing
R001–R080 and S01–S40 remain; C101–C136 and S41–S46 are additive. Historical
deployment receipts are not superseded by a product plan or local implementation.

## Product decision

Build a self-service decision workspace for Colombian companies: **understand a
counterparty, choose a market, investigate a change, and keep a defensible record
of what was decided**. The product is not an inventory search engine, a generic
chatbot or a claim that public information can answer every business question.

The primary deliverable is a **decision case**: a scoped question, selected
subjects, evidence-backed observations, alternatives, unresolved questions,
an accountable review and an exportable version. Cases connect the company,
market and investigation experiences. Monitoring updates a case; it does not
silently rewrite an earlier conclusion.

This specification is a proposed product direction, not delivered feature
parity. Baseline: code `632e0bd`, the C2 LAN release, and its retained acceptance
receipts. Research checked September 9, 2026 UTC. Existing deployment evidence
is distinguished from newly inspected code and public vendor claims.

### Read this specification

1. [Competitive research](COMPETITIVE_RESEARCH.md): what the references actually
   advertise/document, archive evidence, limitations and source bibliography.
2. [Requirements](REQUIREMENTS.md): stable requirement IDs and observable
   acceptance criteria, including commercial and operational requirements.
3. [Screens and interaction design](SCREENS.md): information architecture,
   routes, screen responsibilities, structural wireframes and failure states.
4. [Source and ontology platform](SOURCE_PLATFORM.md): how more sources become
   reviewed capabilities without rebuilding the product or downloading everything.
5. [Delivery and validation](DELIVERY.md): release order, dependencies, ownership,
   evaluation scenarios and measurable exit gates.

The earlier [underused-data matrix](../UNDERUSED_DATA_PRODUCT_MATRIX.md) remains
the field-level evidence for the opportunity families. The
[delivery report](../PRODUCT_DELIVERY_2026_09_09.md) remains the authority for
what was deployed. This plan supersedes conflicting *future-direction* sections
of older design documents; it does not supersede their historical receipts.

## What a company would actually do

| Business decision | Person using it | Inputs | Useful deliverable | Next action |
| --- | --- | --- | --- | --- |
| Should this distributor enter our supplier process? | Procurement analyst + compliance reviewer | Company/NIT, relationship, required checks, materiality | Resolved subject, coverage matrix, findings, missing documents, review record | Request evidence, escalate, or record a policy-based approval/decline |
| Which two locations deserve an expansion visit? | Strategy or commercial manager | Product/category, candidate locations, period, constraints | Comparable demographic/economic context, published consumer behavior, assumptions and shortlist | Commission local validation and compare actual rent, competition and unit economics |
| Is there a public-purchasing segment worth pursuing? | B2B sales manager | Buyer geography, period and an approved purchasing classification | Buyer/contract patterns and source-backed opportunities within supported scope | Create a researched account list; validate eligibility and current tenders separately |
| What changed in our counterparties since the last review? | Compliance operations | Saved portfolio and source-specific policy | Changed evidence, affected cases, priority explanation and acknowledgement queue | Re-review only affected subjects, with a traceable decision |
| What does the evidence suggest about a consumer audience? | Marketing/product team | A population, topic and survey-compatible domain | Published participation/spending/time-use context with denominators and vintage | Design a customer study or channel experiment; do not target named survey participants |
| Why do these records appear connected? | Investigator | A company, contract or supported relationship | Typed, dated, source-backed paths with contradictions and review status | Corroborate a lead or reject a proposed link; connection is not misconduct |
| Can our internal supplier/customer data change the answer? | Authorized business owner | A private file or approved CRM/ERP connector | Tenant-private comparison against public context, with consent/purpose controls | Prioritize their own pipeline or supplier review, without leaking customer data |

These are decision-support workflows. Approval authority stays with the company.
A directory entry is not a financial dossier; a sector's GDP is not product
demand; a name similarity is not an identity match; a PEP classification is not
an accusation. Those distinctions should be clear without forcing users to read
technical documentation.

## Market position and first buyer

Recommended initial buyer: a Colombian mid-market procurement/compliance team
with recurring corporate-counterparty reviews and a small analyst team. This is
a **hypothesis to validate**, not measured demand. The adjoining buyer is a
strategy/commercial team comparing Colombian locations and sectors. Both use
the same case/evidence/review system, but they should not be forced into the same
screen or risk model.

Start with organization-level due diligence and published market statistics.
Do not market the launch as comprehensive SAGRILAFT/SARLAFT compliance software,
natural-person background screening, credit underwriting or a complete
transaction-monitoring system. Those need additional access, domain policies,
evaluation and operational acceptance.

The three references are not interchangeable. Compliance is already software;
Álgebra explicitly presents a productized socioeconomic platform alongside
consulting; DatosCol advertises engineering and intelligence services.
[The research matrix](COMPETITIVE_RESEARCH.md) records the evidence. Therefore
the proposed advantage is a **joined-up, transparent workflow across business
context and counterparty evidence**, not the unsupported claim that competitors
only sell consulting or lack provenance.

## Three workspaces, one operating model

### Empresas: counterparty intelligence

Search names/NITs, select the correct source observation, reconcile conflicting
identities, run an explicit check policy and build a dossier. A portfolio groups
the customer's own suppliers, customers or partners. Company pages offer
overview, source checks, available finances, procurement, documented relationships,
timeline and documents. Missing sections explain the gap and offer a real next
step instead of empty decorative tabs.

KYC/KYB adds a counterparty portal for declarations and supporting documents.
Customer-submitted ownership and financial information must be labelled
**declared**, not converted into official data. A reviewed declaration can
support a decision while its corroboration remains visible.

### Mercados: territory, sector and consumer intelligence

Start with a business question and supported geography/period, then assemble
comparable indicators. Offer economic structure, population/labor, household
behavior, business activity, public purchasing, agriculture/prices and tourism
as reusable analytical packs. Show a concise answer first, with supporting
charts and evidence one click away.

Market potential becomes a **transparent scenario**, not a hidden score:
eligible audience × an explicitly sourced or user-entered incidence assumption
× user-entered adoption/share × price/frequency. Only multiply compatible units
and populations. Assumptions are not observed data, intervals are not invented,
and unavailable inputs block the estimate rather than producing a precise guess.
Allow a useful context-only brief when a market-size calculation is unsupported.

### Investigaciones: guided evidence work

A bounded planner maps questions to approved capabilities. It shows scope,
required inputs, supported and unsupported parts, estimated resource budget and
what will be retained. Execution has real persisted stages, cancellation and
partial results. Users can add an authorized document or source lead; untrusted
content cannot create a tool instruction or an approved ontology mapping.

The main view alternates table, timeline, map and relationship graph over the
same evidence set. Analysts attach observations to a case, distinguish fact from
inference, and request review. A language model can draft explanations and
propose plans; deterministic computations and reviewed evidence supply facts.

### Shared workflow

```mermaid
flowchart LR
  A[Business question] --> B[Subject and scope]
  B --> C[Coverage and execution plan]
  C --> D[Evidence-backed result]
  D --> E[Review and decision]
  E --> F[Versioned case and report]
  F --> G[Monitor meaningful changes]
  G --> D
```

Every step has a durable identity. Exporting is not saving; saving is not
reviewing; reviewing is not automatic legal clearance. The report names the
scope and source cut-off behind the decision.

## Product differentiation to test

| Proposed advantage | Concrete implementation | How to prove it; not a current superiority claim |
| --- | --- | --- |
| Decision-first, not source-first | Business templates and shared cases; catalog is secondary | A non-technical buyer finishes a target task without choosing raw datasets |
| Visible answerability | Coverage preflight and distinct missing/error/ambiguous states | Deliberately unavailable source never produces an apparent negative finding |
| Business context with strict semantics | Reviewed territorial/sector context beside a company dossier | No wrong-period, wrong-universe or municipality/GDP substitution in evaluation |
| Transparent relationship evidence | Source, type, dates and review per edge; equivalent table | Reviewer can explain or reject every displayed path |
| Reusable public backbone, private decisions | Shared safe caches; tenant-private files, cases and policies | Repeated public queries reuse work while cross-tenant isolation tests pass |
| Reproducible reports and useful changes | Immutable report versions and evidence diffs | Old report reopens unchanged after refresh; alert explains exactly what changed |
| Predictable cost and scope | Bounded jobs, cost preview, partial retry, explicit quotas | Per-task cost and completion measured; no charge for failed-source retry policy violations |

No blanket accuracy, cost or speed superiority should be published without
like-for-like tests against comparable source coverage and contractual scope.

## Current foundation versus promised experience

The latest release has ranked company discovery over 1,440,111 **source
candidates**, 572 survey/publication records, 5,386 published cells, selected
territorial projections, five bounded decision recipes, scoped OFAC/UN
organization checks, an evidence inspector and a cited digital-context export.
It does not have 1.44 million complete dossiers or 572 fully executable surveys.
See the [baseline delivery receipt](../PRODUCT_DELIVERY_2026_09_09.md).

The inspected home screen explains infrastructure and offers three broad entry
cards. It has no completed-task inbox or first-run business setup. The current
company experience separates promoted identities and source candidates, but
some available candidates have no financial observations. Market capabilities
are spread across specialized components. Case code exists; complete customer
authentication, collaboration, report persistence and monitoring acceptance are
still separate gaps. A new visual framework alone will not close them.

The redesign must preserve functioning readers, citations, source states and
bounded retrieval. Replace technical home-page explanations with real work to
resume, pending reviews and supported decision templates. Put release hashes,
ontology operations and connector diagnostics behind permissioned source/admin
views, not in the executive's primary navigation.

## Product scope boundaries

**Include in the product direction:** corporate discovery and dossiers,
source-specific screening and review, customer portfolios, KYB collection,
versioned cases/reports, monitoring, territory/sector comparison, survey context,
bounded investigations, private contextual data and a customer API.

**Stage separately:** natural-person checks; legally reviewed additional lists;
beneficial-ownership corroboration; complex microdata estimation; forecasting;
adverse-media extraction; tenant integrations; expanded geography; advanced
policy segmentation; enterprise identity and high availability.

**Do not build as a default:** unbounded scraping, a global people search engine,
political/health profiling, unsupported credit or guilt scores, arbitrary SQL
over every source, a graph with all catalog records, a model trained on all raw
data, autonomous regulatory filings, or a general-purpose n8n replacement.
Survey microdata must never identify a person for company screening or marketing.

## Product economics

Use a workspace subscription with explicit seats, included accepted workflow
runs, report retention and monitoring scope; price experiments follow measured
cost and buyer interviews. Free/public exploration may expose approved public
context but must not expose private cases or sensitive checks. Separate paid
licensed-source costs visibly. Do not price by catalog record count or make
customers pay repeatedly for the same public snapshot's computation.

A source refresh can still have a cost when its output is reused. Measure CPU,
storage, provider fees, source requests, model tokens and analyst review time per
completed workflow. Offer a budget before expensive execution, preserve partial
work, and document retry/refund behavior. No invented price or profitability
forecast is part of this plan.

## Design principles

1. One obvious next action per work surface; business Spanish before technical IDs.
2. Answer → significance → evidence → next action, with uncertainties adjacent.
3. Source coverage and decision status are separate; no universal green badge.
4. Search, resolve identity and screen are separate stages within one flow.
5. The user can resume, share within permissions, review and reproduce results.
6. New sources extend capabilities; they do not multiply navigation items.
7. Empty, unsupported, stale, denied and failed are distinct states with real recovery.
8. Proposed UI contains no fabricated companies, values, scores, testimonials or alerts.
9. Accessibility, bounded execution and tenant isolation are acceptance requirements.
10. Release complete vertical workflows; never equate number of tabs with readiness.

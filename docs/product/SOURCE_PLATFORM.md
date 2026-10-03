# Extensible source and ontology platform

## Architectural decision

Extend the existing source/evidence/query/state system. Add a small, explicit
binding from a reviewed capability to its customer workflow and presentation.
Do not replace it with another catalog, a universal graph database, a new search
cluster or a generic agent framework. New publisher data is useful when it
unlocks a question or improves an existing answer with proven semantics.

The implementation owns the source contract; the UI consumes its typed result.
No duplicated interpretation of workbook cells or source field names across
adapter, API and frontend. Existing manifest hashes establish integrity, not
authenticity by themselves. Publisher, acquisition provenance and review remain
separate evidence.

## Data objects and business ontology

| Object | Meaning | Must remain distinct from |
| --- | --- | --- |
| Provider | Publisher or authorized service operator | The number of endpoint methods it exposes |
| Source resource | Stable source object with original identity and declared scope | Every export or local copy of that object |
| Distribution | A source-supported access representation of a resource, such as an API or file | Automatic relabelling/merging of every layer or publication; these can be distinct source resources |
| Source revision | Acquired/published version bound to content and receipts | Current availability or whole-source semantic approval |
| Field meaning | Approved interpretation, type, unit, grain, universe and time basis | Source label, sampled shape or a guessed synonym |
| Projection | Reviewed subset/aggregation of a source under a specific contract | Permission to use every field and every historical partition |
| Capability | Supported question/operation with closed inputs and typed output | Catalog metadata, arbitrary SQL or unrestricted language-model instruction |
| Observation | Source-bound fact/estimate at a specified grain and period | Human conclusion, inferred relationship or company decision |
| Entity assertion | Identifier/name/relationship evidence about a subject | Automatically merged universal legal identity |
| Metric definition | Formula, dimensions, unit, population and comparison rules | A number whose label happens to match another number |
| Decision case | Tenant-owned question, evidence, review and action | Shared public source cache |
| Report version | Immutable issued presentation and evidence references | A live dashboard that changes when sources refresh |

Use stable namespaced identifiers for organizations, persons where authorized,
establishments, territories, classifications, contracts, filings, listings,
documents and published statistical observations. NIT base, check digit, company
registration and establishment IDs are not interchangeable. DIVIPOLA and CIIU
must retain classification version and validity. A survey respondent must not
become a company/marketing identity node.

Source catalog concepts should map cleanly to W3C DCAT's resource/distribution
model, without requiring an RDF database migration.
[DCAT 3](https://www.w3.org/TR/vocab-dcat-3/). Current source accounting remains
121,714 objects with `first_layer_complete=false`; product readiness is scoped,
not achieved by changing that flag.

The catalog's `/v1/catalog/coverage` endpoint reports scan observations, a
different denominator from unique resources in the source foundation. Its
default is the newest scan attempt per source system, including incomplete
attempts; repeated scans are not added together. An explicit `scan_run_id`
returns that historical attempt. Each bucket carries its scan ID, scanner
version, dates, status and counter availability. `finish_scan` finalizes counters;
running attempts expose `counters_finalized=false`, an unavailable terminal count,
and `COVERAGE_COUNTS_UNFINALIZED`. Their initialized integer placeholders are not
measurements. Totals include only finalized counters from the selected attempts
and disclose the number excluded. The UI hides unfinalized counts rather than
displaying a measured zero or substituting an older success. Counts across overlapping
source systems are still not unique-resource totals. The response discloses
that limitation and incomplete attempts. Publisher, kind, status and access
filters that the scan-summary store cannot apply are rejected explicitly;
they never silently produce an unfiltered total. The source screen exposes
these scan receipts alongside the separate ontology inventory.

## Proposed capability binding

This is a design contract, not an API claimed to exist already. Extend current
producer registries and contracts; derive a customer-readable capability index
instead of maintaining a second manually synchronized master registry.

| Group | Required fields/semantics |
| --- | --- |
| Identity | Capability ID/version, producer package/public entrypoint, owner, source resource/distribution/revision references |
| Business scope | Fixed supported questions, result kind, subject type, geographic/time/population limits and explicitly unsupported claims |
| Inputs | Closed typed parameter schema, identifier namespace, allowed dimensions, defaults requiring explicit user choice |
| Outputs | Schema version, observations/metrics/findings, unit/scale, grain, intervals/nulls, source locators, coverage and errors |
| Meaning | Exact field/cell bindings, source claims vs reviewed meaning, classification versions, denominator, reference period and exclusions |
| Joins | Named approved join/comparison contracts, cardinality, temporal basis, collision and unmatched handling |
| Execution | Retrieval strategy, host/protocol allowlists, pagination, byte/row/time budgets, concurrency, retries and cancellation semantics |
| Reuse | Cache-key inputs, revision invalidation, freshness/TTL policy, last-known-good behavior and per-tenant/private restrictions |
| Retention | Metadata, partition, evidence and result retention; scratch cleanup; license/purpose restrictions and deletion/hold handling |
| Presentation | Approved result renderer/pack ID, supported filters, chart/table grammar and evidence-inspector binding |
| Readiness | Separate access, structure, semantics, joins, rights, serving, UX and live-acceptance states with evidence/reason codes |

A renderer ID selects reviewed application code. Publisher metadata may supply
safe text and values, not arbitrary JSX, SQL, scripts or executable URLs. A new
output shape requires code/schema review; adding another compatible source to
an existing pack may require only a reviewed producer binding and data release.

## Source onboarding lifecycle

```mermaid
flowchart LR
  A[Discover source] --> B[Choose useful question]
  B --> C[Verify access and permitted use]
  C --> D[Inspect structure and actual evidence]
  D --> E[Approve exact meaning and scope]
  E --> F[Test required joins and partitions]
  F --> G[Bind typed capability and UI pack]
  G --> H[Live acceptance and staged promotion]
  H --> I[Monitor revisions and affected products]
  I -->|breaking change| E
```

1. **Question and access.** Record publisher/distribution, intended customer
   decision, required fields, allowed access/retention and expected update pattern.
   A protected or undocumented source remains a lead, not a working connector.
   Do not bypass CAPTCHA/authentication or infer permission from reachability.
2. **Acquisition.** Prefer official APIs, published aggregates and bounded
   partitions. Preserve pagination/count/failure receipts and acquisition window.
   Stable counts around a fetch do not prove an atomic snapshot.
3. **Meaning.** Validate the fields actually used against official documentation
   and observed evidence. Record units, grain, identifiers, time and exclusions.
   Sample profiles can propose a meaning; they cannot establish global uniqueness.
4. **Joins/comparisons.** Approve the exact field pair, domain and partition;
   test collisions, fanout, nulls, duplicates, validity and unmatched rows. A
   context panel can be useful without a row-level join.
5. **Capability.** Bind closed parameters, output schema, evidence, limits and
   an existing view. Include a plain-language statement of what cannot be answered.
6. **Acceptance.** Use genuine supported results, legitimate empty output,
   unavailable source, schema/revision drift, duplicate/mismatch rejection,
   truncation, cancellation and evidence export. Test persistence if claimed.
7. **Promotion.** Stage a candidate generation, validate using both the current
   serving and intended target readers, retain code/input/contract receipts and
   atomically publish. Keep the accepted generation and a compatibility/security
   matrix for rollback. An older binary that ignores case quarantine is not a
   safe rollback merely because its files are retained.
8. **Operation.** Observe freshness, schema drift, source failures and downstream
   impact. A breaking semantic change quarantines affected capabilities, not
   unrelated products. Preserve earlier reports and explain changed evidence.

Current capability blocks also annotate authorized saved cases, their evidence
and retained report rows through the exact-revision
[`source-impact` contract](WORKFLOW_CONTRACT.md#current-source-impact-on-retained-revisions).
This checks only the existing capability-to-evidence bindings. Unmapped evidence
is explicitly unassessed. The annotation does not rewrite a report or infer
source supersession, freshness or clearance from operational availability.

The first automatic structural detector is the bounded
[SECOP required-metadata quarantine](AUTOMATIC_SOURCE_QUARANTINE.md). Typed schema
failure records an immutable P05 incident and closes only buyer discovery;
transport failures cannot create incidents. Restoration requires a privileged
review and a fresh incident-bound schema proof. This does not yet generalize
automatic drift handling to all sources or meaning changes.

The first useful review unit is an exact projection/question, not every field of
every source. Continue accounting for all known objects and unresolved fields,
but do not make universal completion a prerequisite for honest scoped delivery.

## Storage and execution policy

| Data | Default treatment | Why / control |
| --- | --- | --- |
| Catalog metadata and approved definitions | Retain compact versioned records | Discovery and interpretation must survive upstream outages |
| Common official indicators and small lists | Materialize once per approved revision | Shared computation and stable evidence for repeated customers |
| Company name/identifier directory | Retain accepted scoped index; staged refresh | Fast broad discovery without per-keystroke government requests |
| Large entity/time/geography partitions | Fetch on demand; cache by revision/scope | Avoid downloading every table; respect size/access policy |
| Disposable joins, parsing buffers and spill | Delete after terminal execution or bounded restart reconciliation | Cleanup receipts and limits; preserve distinct durable checkpoints, staged candidates and required evidence |
| Evidence supporting issued conclusions | Retain sufficient permitted evidence and locators | Upstream replay may not return the same historical rows |
| Reports, reviews, private uploads and portfolios | Tenant-private durable storage with lifecycle rules | Customer decisions are not shared public caches |
| Expired/restricted material | Policy-driven deletion or permitted hold | “Immutable” must not mean unlawfully retained forever; managed revocation cannot recall an already downloaded offline copy |

“Delete and retrieve later” is appropriate for scratch, not a universal evidence
strategy. APIs can change records, retire endpoints, impose rate limits or stop
publishing a vintage. A content hash without retained content cannot recreate
missing evidence. Evidence-retention rules should use the smallest sufficient
permitted representation, with explicit non-replayable gaps.

Keep Pegasus as the current data/compute node and Thinker light, subject to live
capacity checks before future placement changes. The user permits available
Pegasus RAM/CPU/SSD; that is capacity authorization, not permission to weaken
source budgets or exhaust the OS. Queue expensive work and protect interactive
reads. Do not order hardware, change cluster placement, enable backups or deploy
new services as part of this planning change.

Dagster assets/dependencies and partitioned execution already fit shared refresh
and bounded work. Extend them rather than adding Airflow or n8n as a second
scheduler. Customer run/watch/alert state belongs in application state; Dagster
run state is not the customer's decision history.
[Assets](https://docs.dagster.io/guides/build/assets/defining-assets),
[partitions](https://docs.dagster.io/guides/build/partitions-and-backfills).

## Reuse the current packages

| Existing boundary | Planned extension |
| --- | --- |
| P01 contracts; P04 catalog/revisions | Capability/output binding, exact source/meaning references and separate readiness states |
| P07 managed HTTP; P09/P12 source adapters | Reviewed retrieval, host/rate/byte policy, source-specific normalization and receipts |
| Existing bounded query/lake/semantic services | Approved partition calculations and joins only where the question requires them |
| P05 application state | Structured case evidence, review transitions, tenant batch/watch/change records and idempotency |
| P18 reports | Narrow bindings for already verified survey/recipe outputs; real render/artifact/download lifecycle |
| P21 orchestration | Report jobs, bounded refresh, batch item execution and monitoring diffs using existing providers |
| P22 composition; P20 API; web BFF | Typed capability reads and explicit authenticated customer operations, each within its existing ownership boundary |
| Existing React workbenches | Shared result/evidence/case shell, screen contracts and capability-driven availability |

The current report route queues work, the report sensor is stopped by default,
and the private BFF does not yet expose report operations. The next durable
report slice must connect those boundaries and prove the artifact after restart;
flipping a readiness gate is not implementation. The ignored baseline audit
records exact file pointers; the delivery report (`PRODUCT_DELIVERY_2026_09_09.md`, removed; see git history)
records current live acceptance.

Reuse must bind subject, policy, source scope/revision and freshness. Any allowed
last-known-good fallback is source-specific and transport-failure-only where the
contract permits it; schema, meaning, rights or integrity failure must not become
stale-success. Screening has no blanket stale fallback. Evidence removal can be
asserted only between complete comparable accepted revisions, never from absence
in a partial, truncated or unavailable query.

The source foundation preserves distinct resource kinds. Assert a distribution
relationship from source evidence, not from filename/URL similarity. P20 owns
the API boundary; the Node public/private BFF remains the web boundary, with its
own allowlist and caller-authentication tests.

## Expansion priorities and product consequences

| Priority / family | Existing footing | Useful next capability | Gate before customer use |
| --- | --- | --- | --- |
| 1. Existing company + OFAC/UN | Scoped directory/check reads | Complete review/case/report path | Subject continuity, evidence binding and authenticated durable report |
| 2. DANE economic structure | Retained sector/territory projections | Comparable location shortlist | Exact geographic/time/nominal-real semantics; no municipal GDP relabel |
| 3. Culture, reading, time use and spending | Reviewed selected published cells | Consumer evidence brief | Topic/cohort selectors and original denominator/vintage preserved |
| 4. Current public-purchasing recipes | Bounded buyer-side contract aggregations | Procurement context pack | Supplier/buyer/product roles kept separate; existing rejected process join remains rejected |
| 5. Digital and microbusiness context | Small approved ECV/ENTIC/EMICRON releases | Channel and microbusiness context | Conditional AI users and city-domain estimates not generalized to all consumers |
| 6. Agriculture/prices/tourism | EVA/RNT recipes; selected historical SIPSA/EGIT | Sector evidence packs | Grain/period/product crosswalk and current-versus-historical distinctions |
| 7. Additional company registries/filings | Known access/count/meaning gaps | Broader identity/financial coverage | DANE REE export verification, `qmzu-gj57` drift resolution and source-specific filing contracts |
| 8. PEP/judicial/fiscal/disciplinary/media | Discovery leads, not full accepted coverage | Expanded reviewed check packs | Lawful source access, rights, matching, freshness and false-positive evaluation |
| 9. ICDE/spatial, health, education, energy, transport | Broad inventory, uneven semantics | Vertical location/site/context packs | Reconcile layers, authoritative geometry, units, time and safe joins per question |
| 10. International macro/trade and private business data | Future reviewed adapters/inputs | Export-market context and customer-specific scenarios | Coverage/license/currency/classification/tenant/privacy gates; no implied current connector |

Do not batch-promote all priority families because they rank highly. Rank by
customer question, repeated use, evidence readiness, permitted use, maintenance
cost and dependency leverage. Keep a declined/deferred disposition for sources
that add no reliable decision value; do not delete their discovery identity.

## Safe expansion examples

**A new monthly labor publication:** a known producer detects a revision,
validates the same definitions, publishes accepted periods and updates the
labor panel. Existing report versions remain pinned. New geography or changed
denominator requires review rather than automatic append.

**A new registry of establishments:** retain establishment identity separately
from legal company identity. Approve a relationship only with source-supported
keys and dates. Reuse the company profile's establishment section; do not create
a new top-level app or infer owners from shared addresses.

**A new geospatial layer:** represent provider/resource/distribution/revision,
inspect geometry/CRS and attributes, bind a supported spatial question and use
the existing map/table renderer. A WMS preview alone is not queryable analytical
data or evidence that polygon attributes can join safely to financial records.

**A private supplier file:** parse within the tenant boundary, preview mappings,
resolve company candidates explicitly and retain user-row correspondence. Share
only independently public source computations; do not leak which suppliers a
customer is assessing. Updates never change global identity without review.

## Privacy and governance boundary

Natural-person access, sensitive attributes, contact enrichment, private documents
and rights handling require an approved purpose and applicable legal review.
Public accessibility is not unrestricted reuse: SIC's discussion of purpose
limitation explicitly includes public personal data.
[SIC guidance](https://www.sic.gov.co/recursos_user/boletin-juridico-feb2017/articulo/datos/el-principio-de-la-finalidad-debe-tenerse-en-cuenta.html).
This plan is a design requirement, not legal advice or production approval.

Backups, governance sign-off and public-domain work remain deferred for the
existing LAN pilot. Their deferral cannot become approval to host irreplaceable
customer evidence or claim a production SLA. Commercial release must satisfy the
applicable gates listed in [delivery](DELIVERY.md).


## Implemented directory generation slice

The code-bound Supersociedades directory now has immutable P04 generations, exact
CAS publication and previous-pointer rollback, current P05 authorization/meaning
checks, recoverable audit projection and the normal operator UI. See
[SOURCE_GENERATION_LIFECYCLE.md](SOURCE_GENERATION_LIFECYCLE.md) for ownership,
read behavior, private routes and paired-release recovery. Other provider lifecycle
acceptance remains open; this does not create a dynamic source registry.

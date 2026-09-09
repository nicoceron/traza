# Source foundation: acceptance before more features

Owner priority: 2026-09-05. Work in the native stack; the older audit repository
is immutable input evidence. This milestone maps **all known resources**, not
an unverifiable claim to every public dataset in Colombia. Newly discovered
resources enter the same ledger and cannot disappear from its denominator.

## What complete means

These are separate gates, never synonyms:

1. **Accounted for:** exact identity and input provenance for every inventory
   record, including superseded versions and overlapping source locators.
2. **Inspectable:** actual distribution/query endpoint, protocol, access outcome,
   freshness, bounded retrieval strategy and content receipts. An HTTP 200 HTML
   landing page is not a successfully inspected dataset.
3. **Structurally bound:** actual API field keys, declared and observed types,
   missing/null fields, revision and sample limitations. Bind legacy field hashes
   to exact keys; do not match field descriptions or silently substitute aliases.
4. **Semantically mapped:** evidence-backed observation grain, statistical
   universe, measures/units/scales, time meaning, geography level/version,
   identifiers, null semantics and transformations. Every source field has a
   reviewed use or explicit exclusion. Unknown is a gap, not an approved meaning.
5. **Reusable:** revision-pinned mapping and tested bounded loader, retained
   evidence/provenance, explicit source terms/privacy/access disposition, and
   validated joins where applicable. A sample match is not a global key proof.

Blocked access and non-data resource dispositions count toward **accounting**,
not usable dataset coverage. Metadata records, documents, WMS portrayals,
services, layers, distributions and tabular datasets are distinct resource
kinds. A service's child layers may be datasets; its endpoint count is not a
dataset count. Exact URL overlap creates a locator relationship, not a record
merge or proof of duplicate content.

## Evidence and ontology rules

- Names, labels, descriptions and publisher tags are source claims. Preserve
  them as claims only; do not auto-approve domain, identity, unit or join rules.
- Current field-key SHA-256 matches bind to historical profiles, not current
  values. Matching field names do not prove unchanged semantics or schema
  revision. Empty successful samples remain empty, not failed or fully mapped.
- The generic source ontology is `Resource -> Distribution -> Field ->
  Evidence`, with `declares`, `observed_in`, `same_locator` and `supersedes`
  relationships. These are provenance relationships, not company relationships.
  The projection uses [DCAT 3](https://www.w3.org/TR/vocab-dcat-3/) resource/catalog
  concepts and [PROV-O](https://www.w3.org/TR/prov-o/) derivation vocabulary, with
  CPDI-specific predicates for field ownership and declared locator links.
  It is a JSONL graph projection, not a claim of full RDF/DCAT conformance.
- Business concepts (`Organization`, `Identifier`, `ProcurementContract`,
  `Geography`, `IndicatorObservation`, `SanctionsListing`) require separately
  reviewed, field-bound mappings. Existing executable projections remain usable
  only within their tested scope, not as approval for every field in a resource.
- Whole-dataset review must pin the catalog revision and exact field-key set.
  Changed revisions, unmapped fields, missing evidence or failed tests invalidate
  that acceptance. `not_applicable` requires a reason and evidence; it cannot be
  a convenient default for unknown units, identifiers or privacy.
- Semantic completion does not authorize canonical entity merges, deletion,
  adverse conclusions or compliance clearance.

## Run order

1. Verify and reuse historical manifest/checkpoint/profile evidence; reconcile
   current Socrata, ICDE and every separate DANE/supplemental inventory.
2. Produce exact field bindings and source/distribution relationships, preserving
   orphaned evidence and all access errors.
3. Run new/mismatched-resource batches through P07 managed HTTP. Each assignment
   has explicit IDs, bounded bytes/rows/concurrency/retries and attempt receipts.
   Respect Retry-After. Resume from validated checkpoints, not from memory.
4. Review semantics by source family and real structures/codelists; test each
   proposed mapping against observed content and its statistical documentation.
5. Independently verify assignments, hashes, duplicate IDs, field coverage,
   revision drift, errors, retention and review gates before accepting a batch.
6. Rebuild the combined acceptance ledger. Any remaining eligible unmapped
   resource keeps the first layer **incomplete**. Do not proceed by renaming an
   unresolved resource “known” or excluding it for being inconvenient.

Four bounded Luna Max workers are authorized for the initial reconciliation:
Socrata binding, supplemental inventories, ICDE capabilities and missing live
Socrata profiles. The main agent owns independent validation and acceptance.
This is task work, not an unattended monitoring service.

## Cost and retention

No whole-catalog download or new database/graph framework is required. Keep small
metadata, aggregate value profiles, exact query/revision receipts, validated
mapping contracts and evidence necessary to reproduce a conclusion. Raw sample
bodies exist only in private temporary scratch and are removed after profiling,
including failure paths. Never retain sample PII, credentials or low-entropy
value hashes as a substitute for deleting values. Existing shared hot/cold
materialization policy remains unchanged; no infrastructure deployment here.

Machine-readable outputs live under
`releases/native_stack_r1/data/source-foundation/`. Historical audit outputs are
not rewritten. A successful validator means its coverage/retention invariants
passed; it does **not** make unresolved semantics complete or prove live product
deployment.

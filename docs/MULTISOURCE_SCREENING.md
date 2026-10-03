# Organization screening: independent OFAC and UN checks

Runtime/API extension, 2026-09-07. This implements only the organization-name
screening slice of the completion plan (`PRODUCT_COMPLETION_2026_09_07.md`, removed; see git history), using
the boundaries in [the company/case ontology](COMPANY_CASE_ONTOLOGY_SLICE.md).
Names select source candidates; they never confirm an identity, merge entities,
create ownership relationships, establish an adverse finding, or grant clearance.

## Serving contract and frontend handoff

`OrganizationReads.screening(name)` still serves the existing authenticated
`GET /v1/organizations/screening?name=...` route. No route or service protocol
change is needed. The top-level version remains `ofac-organization-names/1`.
Every original top-level field retains its **OFAC-only** meaning, including
`status`, `candidates`, `evidence`, `errors` and `not_checked`. In particular,
top-level `unavailable` can coexist with a successful UN check. The legacy
`UN_EU_UK_lists` limitation still describes the OFAC check's own scope.

An additive `checks` array always contains `OFAC_SDN`, then
`UN_SECURITY_COUNCIL`, including failures. New consumers must render each check.
Old dictionary consumers can ignore the new field; strict clients must accept it
in a coordinated API/web release. P20 accepts older producers without `checks`,
defaulting to an empty array, but rejects a supplied incomplete/duplicate set.
The current runtime always supplies both. Frozen R1 artifacts are untouched;
the main agent owns updating current OpenAPI producer/consumer snapshots.

Each check has these exact fields:

| Field | Meaning / type |
| --- | --- |
| `source_id` | `OFAC_SDN` or `UN_SECURITY_COUNCIL` |
| `normalization_version` | `ofac-organization-names/1` or `unsc-organization-names/3:primary-strong/1` |
| `status` | `matched`, `no_name_candidate`, `partial`, or `unavailable` |
| `candidates` | At most 50 candidates **per source**; never combined by numeric listing ID |
| `evidence` | OFAC: SDN and, if successful, ALT; UN: one consolidated publication |
| `errors` | Safe error codes, never exception text, source bodies or subject names |
| `list_version` | `sha256:` plus SHA-256 of canonical JSON ordered `[source_url, source_body_sha256]` pairs; null when unavailable |
| `source_updated_at` | UN's literal source version/date when present; null for OFAC or unavailable |
| `checked_at` | Timezone-aware UTC time of this local name check; distinct from source retrieval time |
| `cache_status` | `fetched`, `reused`, `partial`, or `unavailable` |
| `aliases_complete` | All primary/strong-alias inputs for this check are available; not all possible name variants |
| `primary_organizations_checked`, `strong_aliases_checked` | Nonnegative counts of the scoped source inputs |
| `truncated` | More than 50 candidate rows; the full source was still checked |
| `clearance`, `auto_merge` | Always false |
| `not_checked` | Source-specific limitations; UN includes weak/unqualified aliases |

`matched` means one or more name candidates require review. It does not assert a
unique identity even if only one candidate is returned. `no_name_candidate`
requires complete inputs in the declared primary/strong-alias scope. OFAC alias
failure produces `partial` and retains SDN evidence and primary candidates.
UN `/2` can also retain validated primary/strong-alias candidates from a partial
publication, with `UN_ENTITY_SCHEMA_PARTIAL` and `aliases_complete=false`. Its
checked counts describe only the validated subset. An absent name in that
subset remains `partial`; the evidence does not establish a complete negative.
`unavailable` has errors and no candidates, checked counts, evidence, or list
revision. A failure in one provider, retained-cache validation, or interpretation
does not remove the other check. Caller cancellation propagates; it is not
converted into a negative or successful screening response.

Every candidate inside `checks` contains exactly:

```text
listing_id, name, programs, matched_name,
method: normalized_primary_name | normalized_strong_alias,
source_key: string|null, listed_on: string|null, version_num: string|null,
alias_quality: string|null, alias_type: string|null
```

The five final fields are null for OFAC. UN carries DATAID in `listing_id`,
REFERENCE_NUMBER in `source_key`, VERSIONNUM in `version_num`, and LISTED_ON
in `listed_on` as a literal source token of at most 64 characters (a source `na`
becomes null). This field is not a validated calendar date and is not used for
matching or identity claims. Source ID plus listing ID is the
listing identity; an OFAC ID equal to a UN ID never creates an identity bridge.
Legacy top-level candidates keep only their original five fields.

Evidence keeps the existing exact fields: `source_url`, `query`, `retrieved_at`,
`source_body_sha256`, `source_bytes`, `projection_sha256`,
`normalization_version`, and `retention: organization_projection_only`.
Every screening evidence query is empty. The frontend evidence URL regex is:

```js
/^https:\/\/(?:www\.datos\.gov\.co\/resource\/6cat-2gcs\.json|sanctionslistservice\.ofac\.treas\.gov\/api\/PublicationPreview\/exports\/(?:SDN|ALT)\.CSV|scsanctions\.un\.org\/resources\/xml\/en\/consolidated\.xml)$/
```

## Source ownership, matching policy and cache revision

P12 owns parsing. Runtime imports `UN_CONSOLIDATED_URL`,
`UN_ORGANIZATION_VERSION`, `normalize_un_entities` and `screen_un_name`
directly from `cpdi_source_web.organization_screening` and calls
`screen_un_name(..., strong_aliases_only=True)`. Source-qualified strong aliases
are checked before the 50-candidate limit. Unqualified AKA/FKA and weak aliases
are explicitly outside this runtime scope. No runtime XML parser, fuzzy matcher,
name suffix deletion or canonical identity merge is added.

The runtime composes the source normalizer version with `primary-strong/1` for
the cache key and API evidence version, and adds `screening_policy` to the
retained organization projection. Both the cache identity and outer projection
hash therefore distinguish the policy. A parser change must bump the P12
normalizer version; a runtime matching-policy change must bump its policy
version, with coordinated P20/P24 literals. The source adapter's nested hash
describes its own normalized projection; API `projection_sha256` covers the
complete retained projection including the runtime policy. `list_version`
describes source bytes, so it can remain stable across a parser/policy revision.

P07 owns HTTP and applies an exact HTTPS GET allowlist:

| Source | Initial URL | Allowed cross-host redirect |
| --- | --- | --- |
| OFAC SDN | `https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV` | `wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com` |
| OFAC ALT | `https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/ALT.CSV` | Same exact OFAC host |
| UN | `https://scsanctions.un.org/resources/xml/en/consolidated.xml` | `unsolprodfiles.blob.core.windows.net` |

UN requests accept `application/xml` and `text/xml`. There is no wildcard cloud
host grant, custom network client, retry loop or automatic HTML fallback. P07
classification, streamed byte cap, claimed size and recomputed SHA-256 are checked
before parsing; malformed/wrong HTML is an explicit source error. Initial source
URLs remain in evidence even when P07 follows an official redirect.

The existing P05 SQLite index and immutable P03 organization projections are
shared across names, tenants and process restarts. Keys contain source URL,
empty query, normalizer/policy version and, for ALT, the parent SDN projection
hash. Name results are computed in memory and never persisted. A warm name check
adds no snapshots or cache attempt rows. Cache hits verify immutable-object hash,
projection hash and the requested source/query/version binding.

P20 authorizes `entity:read` on every request before cache access. Tenant,
principal, bearer, purpose, trace, private-case inputs and subject name do not
enter the screening source cache, source query, or P07 context. P07 gets a new
source-only P22 run context. The case/notes service remains separately owned;
this work does not add a private-case cache or persist screening queries.

## Bounds, cleanup and integration deadline

- One global cache fill at a time; concurrent misses return explicit
  `ORGANIZATION_FILL_BUSY`. Warm snapshots remain readable.
- Three possible cold fetches: SDN, ALT dependent on valid SDN, and independent
  UN. Each has a 30-second deadline, one attempt, 5-second connect timeout,
  15-second read timeout and 16 MiB body cap. OFAC failure does not skip UN.
- A shared 95-second screening deadline bounds the sequence; a deadline error
  retains completed checks. Parsing/serialization and local SQLite/filesystem
  operations are synchronous under size/storage bounds, not hard-preemptible.
- Main's integration uses **105 seconds in the screening BFF** and **110 seconds
  in the screening browser request**. Default short timeouts remain appropriate
  for other reads. Warm reuse requires no HTTP requests.
- One-hour TTL; **no stale-list fallback**. Existing company lookup keeps its
  six-hour TTL and 35-second deadline.
- Projection cap is twice the body bound; retained-store budget is 512 MiB,
  with P05 reservations, at most 100 fills/day, and 60-second per-key cooldown.
  Cooldown and storage accounting survive process restart.
- Temporary mixed-person source files are deleted on success, failure,
  timeout and caller cancellation. Only organization projections survive.
  Abrupt-process crash orphan cleanup and sustained disk-pressure latency
  remain unproven; retained evidence is not deleted to make quota room.

## Verification and remaining acceptance

Run only the owned focused tests with the isolated directory:

```sh
.venv/bin/pytest tests/e2e/test_organization_reads.py tests/e2e/test_multisource_organization_screening.py --basetemp=artifacts/tmp/astra-screening -q
```

The pre-existing test is exactly `tests/e2e/test_organization_reads.py`.
The focused run passed **56 tests in 2.51 seconds**. Ruff passed for all four
owned Python files, and the tracked scoped diff passed whitespace validation.
No full-suite run, source-adapter edit, current OpenAPI artifact write or
deployment was performed by this worker.

New tests cover cold/warm/restarted caches, no per-name snapshot copies,
primary/strong-only UN positives and scoped negatives, FIRST_NAME and empty
alias placeholders, wrong HTML, hash/size/projection/storage bounds, per-source
candidate caps, source failure isolation, TTL/cooldown, source corruption,
cancellation, per-file/overall deadlines, fill contention, P07 redirect policy,
and real P20/P05 authentication/RBAC with independent tenant query contexts.
Typed-response tests reject clearance, inconsistent list versions, mismatched
source evidence, and an incomplete supplied source-check set.

The independently attempted UN-only runtime request on 2026-09-07 returned
`UN_FORMAT_INVALID` in 5.331 seconds. It produced an explicit unavailable check,
zero retained projections and zero scratch entries. No OFAC, Socrata or SIEP
network requests were made by this worker. This is the earlier worker result,
not the latest main-agent acceptance.

After the `/2` source-date and partial-publication fixes, the main agent reported
a separate live partial check with **274 validated entities out of 275**,
primary-name positive and restarted warm-cache reuse. That receipt reports
2,176,957 source bytes and SHA-256
`683c29b7a7dedca7fdb5e48728b18d692e6bbbb1f41616c8aa8430b6f585c2a2`.
This worker did not repeat that network check. One rejected entity remains
an explicit schema diagnostic gap; the main agent now owns the frozen `/2`
adapter and its remaining source validation. Partial live success is not full
publication acceptance or deployed product acceptance.

Remaining acceptance belongs to the coordinated main workstream: resolve the
remaining UN entity rejection, regenerate current OpenAPI artifacts, validate
the updated web/BFF against this model, then verify deployed UI/API/cancellation,
real-tenant saved cases and retained cache behavior. This slice claims no
deployment, complete sanctions/PEP/judicial coverage, universal company identity,
or clearance. It changes only the authorized runtime/model/test/doc files and
performs no commit or push.

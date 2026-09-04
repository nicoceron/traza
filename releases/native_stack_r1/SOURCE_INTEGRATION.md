# Production source integration

Status: active implementation profile (2026-08-27)

The platform keeps the broad public-data catalog searchable, but it does not copy
every row from every source. A dataset becomes analytical only after a named source
revision is preserved, parsed through an owned connector, quality-checked, joined
through reviewed keys, and projected into a documented silver or gold contract.

The machine-readable portfolio is
`data/priority-source-portfolio.json`. It is the release-owned integration input;
source packages remain responsible for connector behavior and do not contain a
hard-coded list of business priorities.

## Complete Socrata public catalog

The API-safe Socrata projection is described by
`data/socrata-public-metadata-manifest.json` and streamed from
`data/socrata-public-metadata-registry.jsonl.gz`. It contains all 8,390 current
datos.gov.co datasets from the accepted 2026-08-31 snapshot, all 8,390 metadata
records, and all 8,390 exact row counts. The exact counts sum to 3,258,355,766
logical source rows; those rows are not copied into the catalog.

Only 213 selected datasets have an available materialized snapshot. That status
is carried inside each catalog record instead of creating a second duplicate
source. The deployed `source-socrata-materialized` identity is intentionally kept
stable so an existing 213-item pilot catalog upgrades in place to the complete
8,390-item metadata catalog.

The serving projection removes Socrata owner/account/reviewer/contact objects,
redacts email addresses, and reduces `cachedContents` to cardinality and null/count
summaries. Top, smallest, largest and other sampled values are excluded. Startup
validates the manifest and compressed registry hashes, then streams JSONL records
into P04; it never loads the 171 MB accepted audit snapshot as one in-memory object.

Rebuild the safe projection from the accepted audit snapshot with:

```sh
uv run python releases/native_stack_r1/socrata_public_catalog.py
```

The default rebuild command requires the dated, ignored audit inputs under
`artifacts/registry-snapshot-20260831/`. A clean checkout is runtime-complete
because the safe projection and its manifest are checked in, but it cannot recreate
the projection without that immutable audit snapshot. Alternate inputs must be
passed explicitly with `--snapshot` and `--snapshot-manifest`; their hashes and
accepted counts are verified before any release file is replaced.

## External metadata frontier

The release also ships `data/external-metadata-manifest.json` and the streamed
`data/external-metadata-registry.jsonl.gz`, a metadata-only catalog seed produced
by `external_catalog_reconciliation.py`. It is deliberately separate from the
Socrata catalog. The API validates both hashes and streams these records into
the generic catalog at startup but leaves every asset at materialization tier 0,
review-required and not auto-queryable.

The 2026-08-31 live run reconciles three independent ICDE counts:

- 10,003 GeoNetwork records from the documented POST search interface;
- 10,003 records from CSW `GetRecords` and 10,003 across the five sitemap pages;
- 4,340 public ICDE geoservice listings, collapsed to 3,655 exact source
  identities after 685 repeated listings were preserved as duplicate evidence.

It also rechecks all 72 reviewed non-Socrata source seeds and records every
transport, HTTP, redirect and candidate-endpoint failure. These 72 records are
discovery descriptors, not datasets and not row-count evidence. GeoNetwork
records, geoservice listings and discovery seeds therefore carry explicit
`countability=non_countable` reasons and null exact-count fields.

Refresh with:

```sh
uv run python releases/native_stack_r1/external_catalog_reconciliation.py
```

That refresh is intentionally evidence-dependent. Its defaults require the
reviewed 72-source seed registry in the sibling audit workspace plus the dated,
ignored cross-source and Socrata resolution artifacts under `artifacts/`. A clean
checkout can serve and validate the checked-in catalog, but a new live
reconciliation must supply equivalent inputs through `--seed-registry`,
`--cross-source-registry` and `--socrata-registry`. The runner hashes every one of
those inputs into its output manifest.

The ignored `artifacts/external-catalog-reconciliation-20260831/` directory keeps
the full metadata JSONL, request receipts, dedupe candidates and seed resolutions.
The checked-in manifest, gzip JSONL and `data/external-metadata-errors.jsonl` are
the API seed and exact secret-free error ledger. The manifest binds both files by
hash and record count. Contact and GeoNetwork user-account record fields, aggregate
`userSavedCount`, raw feature rows, sample values and URL credentials are excluded;
public organization-ownership metadata remains catalog evidence. Both catalog
builders fail closed on metadata bounds instead of silently truncating a record.
Exact locator equality links
provenance; title equality never performs an automatic merge. Refresh scans also
mark formerly active assets missing when they disappear from a newer exact catalog.

## Production path

```text
official source
  -> bounded managed HTTP under an explicit host policy
  -> immutable raw body and request/response manifest
  -> source-owned interpretation
  -> bronze revision table
  -> reviewed normalization and quality results
  -> DIVIPOLA/CIIU/entity/time resolution with evidence
  -> approved silver/gold view
  -> bounded API/query/report response with citations
```

No request path queries raw or bronze data directly. A live upstream API is a
retrieval mechanism, not the platform's evidence store. Repeated analysis uses a
pinned revision or approved projection so a government outage or replacement does
not silently change an answer.

The live home pilot currently implements the metadata/catalog half of this path,
not universal row-level activation. Its 300 GiB PVC uses only 402 MiB, almost all
of it the reconciled metadata catalog. Execution policies and owned connector
packages exist, but a source becomes queryable only when its named use case runs
the bounded retrieval, evidence, normalization, key-resolution and promotion
steps above. A catalog hit therefore proves discoverability, not that every row
is already local or joined.

## Priority decision products

1. **Territorial investment:** departmental and municipal GDP/activity, labor
   demand, business density, prices, population, trade, public investment and
   procurement, joined only through dated geographic and industry crosswalks.
2. **Company and counterparty review:** company identifiers, financial statements,
   SECOP awards and sanctions, and public control findings. The product shows source
   facts and relationship evidence; it does not issue legal conclusions.
3. **Market monitoring:** SIPSA prices, Banco de la Republica macro/financial series,
   DIAN trade, DANE surveys and CENU aggregates as versioned time series with
   methodology and revision status.

## Materialization rules

- Catalog and schema coverage is metadata-first.
- API sources are fetched by deterministic partitions, filters and column
  allowlists. Large SECOP tables are never downloaded as an unbounded single job.
- File releases are hash-pinned before parsing. A replacement at the same URL opens
  a new revision and a review issue.
- Public microdata can be retained only within its access and citation terms. GEIH
  row data is not a public API product; approved aggregate metrics are.
- Business identifiers required for entity resolution may exist in analyst-only
  projections. Contact details, bank accounts, natural-person identifiers and
  representative identifiers are excluded from public projections.
- RUES is an on-demand public lookup surface, not an authorized bulk corpus. The
  runtime must not scrape it.
- DIAN trade tables are statistical inputs, not evidence for sanctions, control or
  adjudication.

### Cheap and reliable execution profile

R1 uses the components already present in the native stack instead of adding a
second query cluster or catalog service. Source adapters and managed HTTP perform
bounded retrieval, content-addressed raw objects provide reproducible evidence,
DuckDB provides session-scoped joins and bounded disk spill, DuckLake holds the
selected analytical state, and Dagster applies the released execution policy.
The optional `dlt` adapter remains subordinate to the same raw-first and managed
HTTP boundary; it is not a parallel route around source controls.

Every one of the 21 priority source families now declares one strategy in
`execution_policy`:

| Strategy | Sources | Runtime behavior |
| --- | ---: | --- |
| `scheduled_materialization` | 11 | Refresh a valuable shared backbone only after its source-specific TTL. |
| `cache_on_demand` | 7 | Keep metadata discoverable; fetch data for preview, analysis or report demand. |
| `catalog_only` | 3 | Permit metadata refreshes but reject automated data-bearing snapshots. |

Fresh immutable revisions are reused without contacting the source. On-demand
data uses `execution_intent` set to `preview`, `analysis` or `report`; an operator
may use `force_refresh` when a source must be checked despite its TTL. Repeated
on-demand use creates a review candidate after the released threshold, never an
automatic promotion.

If an upstream refresh fails, the last revision may be served with an explicit
stale warning only inside that source's time allowance and only when the failed
attempt did not advance the catalog's current-revision pointer. Temporary query
and join spill has zero retention. Any response that is fetched is still retained
as immutable, content-addressed evidence; this is normally deduplicated and is not
the same as indiscriminately copying every public dataset.

## Join policy

Names and publisher metadata are untrusted. Automatic joins require a normalized,
observed key plus its version and match evidence:

- geography: dated DIVIPOLA code and geography level;
- organization: reviewed NIT or source-native organization identifier;
- procurement: SECOP process, contract and provider identifiers;
- industry: declared CIIU revision and crosswalk;
- time: source reference period, publication date and revision status;
- products/trade: source product code plus its classification revision.

Fuzzy name matches are candidates only. They never create an automatic entity edge,
delete a dataset, or support a compliance conclusion without review.

## Release gates

Technical source activation requires offline connector tests, bounded live probes,
raw-evidence receipts, Docker execution, quality/lineage checks and API fail-closed
tests. Public production approval still separately requires representative human
UAT/accessibility, target-environment load and cost evidence, an off-host restore
with measured RPO/RTO, and named legal/privacy/source-terms/release approvals.

The remaining user/owner inputs are intentionally narrow: the production domain,
an off-host S3-compatible bucket and credentials, RPO/RTO targets, and the names of
the release owner plus legal/privacy/data-steward approvers. Public-source connector
work does not wait for those inputs.

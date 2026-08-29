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

# Pilot operational ontology and deep Socrata audit

This directory turns the collected public-data catalog into a reviewable Pilot
foundation. It does **not** call every dataset useless, and it does not trust a
dataset title, description, publisher, field label, or declared datatype as a
fact.

## What the live audit proves

For each cataloged Socrata dataset, `audit_socrata.py` requests:

1. a live `count(*)`, and
2. the first 100 rows in deterministic Socrata `:id` order, including system
   row fields.

The rows are profiled in memory. The output retains response hashes, counts,
observed types, distinct-value counts, exact DIVIPOLA match rates, analytical
shape candidates, and aggregate personal-data risk flags. It does not retain
sample values. Topic terms inferred from source labels are retained separately
as untrusted source claims.

The audit is resumable through `audit-checkpoint.sqlite`. HTTP errors, timeouts,
retry attempts, and partial responses remain in each result.

The request design follows Socrata's official documentation for
[queries](https://dev.socrata.com/docs/queries/),
[system fields](https://dev.socrata.com/docs/system-fields.html), and
[authentication](https://dev.socrata.com/docs/authentication.html).

```sh
python3 pilot/audit_socrata.py \
  --output outputs/pilot-socrata-audit-20260826 \
  --sample-size 100 \
  --workers 24
```

An optional Socrata application token can be supplied at runtime through
`SOCRATA_APP_TOKEN`; it is never written to the output. Public access is used
when the variable is absent.

## Build the ontology

`ontology_contract.json` separates catalog, world, analytical, and decision
objects. It defines review-gated actions for materialization, semantic mapping,
entity matching, scenarios, forecasts, watchlists, and certified decision
products.

```sh
uv run --no-project --with duckdb==1.5.5 \
  python pilot/build_ontology.py \
  --audit outputs/pilot-socrata-audit-20260826/socrata-value-audit.jsonl.gz \
  --output outputs/pilot-ontology-20260826

uv run --no-project --with duckdb==1.5.5 \
  python pilot/validate_ontology.py outputs/pilot-ontology-20260826
```

The build creates DuckDB and Parquet tables for ontology definitions, objects,
links, assertions, evidence, review queues, and retained audit errors. Machine
candidates and source claims always have `auto_usable=false`.

## Coverage boundary

The 100-row pass is a substantially deeper value audit of every catalog item,
not a full copy of every row. The promotion queue identifies datasets worth
complete materialization and source-specific semantic review. Full snapshots
must be acquired only after privacy, licensing, retention, and use-case review.

## Normalize the Luna semantic batches

`normalization_contract.json` defines one evidence-first vocabulary and stable
identity scheme for datasets, observed fields, semantic candidates, joins, and
normalization issues. Batch outputs are staging evidence: the central builder
collapses raw versus prefixed dataset-ID spellings, recomputes canonical object
IDs, validates all enums and provenance hashes, rejects retained sample values,
and materializes graph-ready DuckDB and Parquet tables.

```sh
uv run --no-project --with duckdb==1.5.5 \
  python pilot/build_normalized_catalog.py \
  --root outputs/luna-semantic-audit-20260826 \
  --output outputs/normalized-intelligence-20260826
```

The output includes normalized JSONL, Parquet, `normalized-catalog.duckdb`,
graph nodes/edges, exact structural duplicate groups, review queues, a manifest,
and an independent validation report. It never deletes a source dataset, merges
an entity, or marks a semantic or join candidate automatically usable.

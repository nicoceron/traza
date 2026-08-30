# Evidence-first connected catalog

This pipeline connects the collected Datos Abiertos, DANE, SIPSA, global-source,
and registry-verification artifacts without treating their names, descriptions,
publisher labels, licenses, or declared column types as truth.

## Trust contract

- Source metadata is preserved in `untrusted_claims` and is never used to
  auto-merge records or establish canonical semantics.
- Observed values are profiled in memory. Derived outputs retain hashes,
  counts, types, and source locators rather than copying raw values.
- DIVIPOLA candidates require exact value matches against the explicit reviewed
  mappings in `reference_contract.json`.
- Semantic links and duplicate links remain `machine_candidate` or
  `review_required`; `auto_usable=false` and `auto_merge=false`.
- The graph describes provenance, structure, and review candidates. It is not a
  row-level knowledge graph and does not blend incompatible observations.

## Run

The repository's tracked package scaffold is currently deleted in the working
tree, so this is an isolated additive pipeline. It uses an ephemeral pinned
DuckDB runtime and does not update the deleted project lockfile:

```sh
uv run --no-project --with duckdb==1.5.5 --with pyarrow==22.0.0 \
  python evidence_catalog/build_catalog.py \
  --root . \
  --output outputs/evidence-catalog-20260826
```

For a deterministic replay using already captured reference bytes:

```sh
uv run --no-project --with duckdb==1.5.5 --with pyarrow==22.0.0 \
  python evidence_catalog/build_catalog.py \
  --root . \
  --output outputs/evidence-catalog-replay \
  --offline
```

## Outputs

- `catalog.duckdb`: queryable connected catalog.
- `artifacts.parquet`: immutable local artifact identities and hashes.
- `assets.parquet`: source records classified by family and role.
- `tables.parquet`: observed row containers and sample fingerprints.
- `columns.parquet`: declared claims alongside observed types and evidence.
- `untrusted_claims.parquet`: source assertions, explicitly marked untrusted.
- `semantic_assertions.parquet`: value-backed candidates requiring review.
- `duplicate_candidates.parquet`: sample-only candidates; never automatic merges.
- `issues.parquet`: missing inputs, weak evidence, schema conflicts, and risks.
- `graph_nodes.parquet` and `graph_edges.parquet`: provenance/relationship graph.
- `manifest.json`: policy, row counts, integrity checks, versions, and hashes.
- `validation-report.json`: independent count/hash/integrity receipt plus error summaries.

Validate a completed build independently:

```sh
uv run --no-project --with duckdb==1.5.5 \
  python evidence_catalog/validate_catalog.py outputs/evidence-catalog-20260826-v2
```

## Query examples

```sql
SELECT family, role, count(*) AS records, sum(observed_row_count) AS rows_seen
FROM assets
GROUP BY family, role
ORDER BY records DESC;

SELECT object_id, count(*) AS candidate_columns, avg(confidence) AS confidence
FROM semantic_assertions
WHERE predicate = 'matches_reference_values'
GROUP BY object_id
ORDER BY candidate_columns DESC;

SELECT * FROM review_queue ORDER BY severity DESC;
```

The collected data is sample-level evidence. These outputs connect the catalog,
but complete analytical joins still require full source snapshots and reviewed
silver/gold mappings.

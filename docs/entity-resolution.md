# Entity resolution

CPDI uses Splink only to generate legal-entity match candidates. It does not
allow a probabilistic score to create a canonical entity, relationship, or
compliance conclusion.

```text
reviewed public silver observations
  -> exact trusted identifiers (canonical projection rule)
  -> bounded Splink candidate scoring (review queue only)
  -> append-only reviewer or approved deterministic decision
  -> canonical gold entities and evidence-backed relationships
  -> optional rebuildable AGE projection for multi-hop traversal
```

## Implemented model

- Runtime: Splink `4.0.16`, pinned exactly in `uv.lock`.
- Backend: private in-memory DuckDB owned by the Splink invocation; it has no
  listener and performs no durable lake write.
- Model artifact:
  `packages/cpdi-metrics/src/cpdi_metrics/model_artifacts/legal_entity_splink_v1.json`.
- Model ID/version: `cpdi.legal_entity.splink.bootstrap` / `1.0.0`.
- Calibration state: `bootstrap_unvalidated`.
- Default candidate threshold: `0.02`.
- Default hard bound: `2,000,000` comparisons, with a maximum configurable
  bound of `20,000,000`.

The bootstrap probabilities are deliberately not described as validated. A
labeled Colombian organization-pair evaluation must replace the calibration
status before thresholds can be promoted. Even a calibrated model remains a
candidate generator.

## Inputs and privacy

The scorer accepts public, passing/warning legal-entity observations. Names,
locations, CIIU codes, and literal identifiers exist only in a transient Arrow
table and Splink's in-memory backend. Persisted rows contain:

- HMAC-derived observation references;
- source asset, revision, and evidence IDs;
- blocking rule, match weight/probability, and per-feature Bayes factors;
- model ID/version/hash and Splink version;
- `review_required`, `not_promoted`, and `auto_usable=false`.

Raw names, source record IDs, and literal identifiers are not emitted to
`gold.entity_match_candidates`.

## Company-counterparty exact-edge contract

The `SOURCE_PROCUREMENT_COUNTERPARTY` graph edge is a deterministic exact
projection, not a name-resolution result. It is emitted only when the contract
row's provider code has an exact NIT-to-provider-code bridge in the allowlisted
SECOP provider registry. The relationship's safe evidence must contain both
source rows: the bridge and the contract. Their source dataset/row identity is
carried in the evidence object reference, while both source assets and all
source revisions are carried in the relationship projection. These references
contain no company names, NIT literals, provider-code literals, or contract
values.

Provider-code history is evaluated at the contract event date. A bridge is
eligible only when its observation date is not after that event; the latest
eligible observation is selected, and same-date observations for the same NIT
are retained as lineage. A provider code observed for more than one normalized
NIT fails closed, including across historical assignments. No name can create
or repair an edge, and unresolved/probabilistic candidates remain review-only.

Relationship IDs use the exact resolved endpoints, relationship type, validity
period, and stable source-row key. They do not use changing evidence IDs or
observation timestamps, so a refreshed source revision can update lineage
without changing the business edge ID. NIT normalization removes punctuation
only; leading-zero forms are rejected because the remote exact lookup preserves
those zeroes and cannot be safely equated locally.

## Hard safety rules

1. Same-scheme exact identifiers are compared before any decision.
2. Conflicting exact identifiers produce
   `blocked_identifier_conflict`; name/location evidence cannot override it.
3. Different identifier schemes are `not_comparable`, not conflicts or exact
   matches.
4. Every non-conflicting result is still `probabilistic_review_only`.
5. Blocking analysis runs before prediction and fails closed when the pair
   bound would be exceeded.
6. Input reordering does not change opaque IDs, model hash, candidate rows, or
   the batch receipt.

## Runtime materialization

The existing Dagster `metrics/materializations` stage runs this scorer when
`model_id=entity_graph`. It writes the analyst-only
`gold.entity_match_candidates` snapshot alongside the exact-identifier entity
projection. `gold.entity_current` and `gold.entity_relationship` retain their
existing exact-identifier/evidence rules. A successful run with no candidates
still commits an empty replacement snapshot, so candidates from an older run
cannot remain visible as stale current state.

Runtime controls:

- `max_entity_source_rows`
- `max_entity_comparisons`
- `minimum_entity_match_probability`

The stage returns candidate count, comparison count, result hash, model
receipt, commit receipt, and an explicit
`probabilistic_candidates_auto_usable=false` assertion.

## Verification

```bash
uv run pytest packages/cpdi-metrics/tests/test_entity_resolution.py
uv run pytest apps/dagster/tests/test_entity_graph.py
uv run pytest apps/dagster/tests/test_runtime.py -k entity_graph
uv run python scripts/verify_package.py P15
uv run python scripts/verify_package.py P21
```

Before changing blocking rules, inspect their estimated comparison count. A
model update requires a new version/hash, retained labeled-evaluation receipt,
precision/recall and false-merge review, and explicit impact comparison against
the previous model.

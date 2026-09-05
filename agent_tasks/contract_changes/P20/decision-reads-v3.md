# Decision reads v3: closed response contracts and comparisons

Base: merged main `fbc4e2bc16350498b292730dafeab259ee3e093c`.
Work branch: `codex/coverage-gap-resolution`. This is an implementation slice,
not activation of the entire opportunity inventory.

## Ownership and wire changes

The same two additive GET routes and `geography:read` permission remain. P09 owns
five fixed source projections. P22 composes the same P07/P03 immutable aggregate
evidence services and shared public cache. P15 aligns independent DANE context.
P20 now validates and declares `DecisionCatalog` and `DecisionResult`, including
a discriminated `kind` on rows. Invalid producer responses return a sanitized
503 `DECISION_RESPONSE_INVALID` instead of sending unvalidated values.

- `procurement-methods` groups SECOP II by procurement method.
- `procurement-sectors` groups it by buyer sector, not supplier CIIU or products.
- Existing crop, tourism-registration and contract-type projections remain.
- Recipe, dataset URL, dimensions, numeric fields and units are closed.
- Counts are integers at most `2**53 - 1`; no nonfinite numeric values.
- Each result has exactly two annual receipts and at most 2,000 aggregate rows.
  Row kinds, unique dimensional grains, periods, receipt group counts and
  incomplete-value withholding are reconciled.
- `partial_context` and `missing_periods` distinguish a missing year from a
  missing entire metric. The three allowed departmental metrics remain GDP,
  population and poverty; national comparators do not become local facts.
- A filtered context gets a new canonical result hash and query execution ID.
  `source_result_hash` and `source_query_execution_id` retain the full-series
  provenance. Source evidence references remain unchanged.

The original R1 operations/components and `openapi-v1.json` remain frozen.
Producer/consumer `openapi-current.json` include these serving contracts.
Zod enforces the browser aggregate boundary. The cross-language synthetic
fixture is explicitly test-only, never a fallback data source for users.

## Cache and promotion

The recipe version participates in the existing public cache key, so v2 entries
cannot serve a v3 response. No canonical database, tenant, catalog or DuckLake
migration is introduced. Existing evidence remains retained; scratch cleanup,
45-second fill limit, group/byte caps, six-hour reuse, source-failure fallback,
single-fill locking, daily budget and storage ceiling remain unchanged.

Promote API/Dagster and web/BFF as a coordinated pair: a v3 consumer deliberately
rejects v2 responses. This branch does not modify deployed image pins or reuse
an older release's activation to claim new acceptance. Follow the existing K3s
image import and Company 360/DANE promotion runbooks, then run the updated live
verifier and browser workflows. A passing source-service check is not deployment.

## Interpretation

Two-territory reads fill sequentially, not a 33-department fanout. Each keeps its
own evidence capture date. A second-source failure leaves the first result
available and marks the comparison unavailable. Missing/null dimensional keys
never become zero or an identity match. DANE values require the exact reference
year, geography level/code/version and metric ID. No causal join, demand score,
ownership inference, automatic fraud finding or global distinct total is added.

## Documentation consulted

- [Socrata GROUP BY](https://dev.socrata.com/docs/queries/group.html)
- [FastAPI response models](https://fastapi.tiangolo.com/tutorial/response-model/)
- [Pydantic discriminated unions](https://docs.pydantic.dev/latest/concepts/unions/)
- [Zod discriminated unions](https://zod.dev/api#discriminated-unions)
- [React effect cleanup](https://react.dev/reference/react/useEffect)
- Existing P20 v2 extension, P09 source contracts, P07 retention and K3s runbooks.

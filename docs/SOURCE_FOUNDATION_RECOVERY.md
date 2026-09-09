# Source-layer gap recovery

This extends the existing source foundation. It does not replace historical
receipts, download whole datasets, deploy infrastructure, or approve business
joins merely because the fields have matching names.

## Frozen live assignment

The September 7 assignment contains **4,127 declaration-only fields on 612
Socrata resources**, frozen into 39 batches of at most 16 resources. The queue
starts with the parents covering the most missing fields. Every batch has its
own resumable checkpoint, bounded value profiles, request receipts, errors and
manifest. One process holds the queue lock and one P07 client serializes host
requests with a one-request-per-second policy, two attempts and 2 MiB responses.

Fresh counts determine start/middle/tail offsets. A failed count does not need
to block a usable start sample: the fallback retains the count error, uses only
offset zero and explicitly marks the other windows as reused, not actual middle
or tail coverage. `Retry-After` deferrals do not take this fallback early.
Raw sample bodies are removed after aggregate profiling, including errors.

Distinguish these outcomes:

- Non-null values observed: an actual bounded type/presence profile exists.
- Explicit nulls or omitted keys: presence evidence, not observed non-null values.
- Empty sample: no values can be profiled; preserve this outcome.
- Live field removed: a schema change to reconcile, not an invented replacement.
- Access failed or not yet attempted: an open gap with its exact assignment.

An absent field in 60 sampled rows is **not proof of a globally empty column**.
Source-native aggregate checks use [Socrata count](https://dev.socrata.com/docs/functions/count.html)
and [SELECT](https://dev.socrata.com/docs/queries/select.html) instead of fetching
every row; they must remain separate from sampled type evidence.

When source-native counts prove a field contains values missed by all three
windows, the immutable `sparse-recovery-contract.json` permits one additional
query of at most three non-null rows per assigned field. These targeted samples
are explicitly non-representative: they establish observed types, not population
null rates, distributions, uniqueness or cardinality. Every query has the same
byte, retry and host-rate limits and its own receipt. No raw values are retained.

Only the manifest hashes committed in `gap-profiles/progress.json` are consumed
while the queue runs. A checkpoint in a currently changing batch is not a stable
publication. Source schema additions/removals are retained separately in
`live-schema-drift.jsonl.gz`; they do not silently rewrite the frozen inventory.

## Commands

Run from the native-stack repository. Without `--live`, the first command only
prepares/verifies the immutable assignment. Reuse the same output for resumption.

```sh
uv run python -m releases.native_stack_r1.source_foundation_gap_profiles \
  --root releases/native_stack_r1/data/source-foundation \
  --output releases/native_stack_r1/data/source-foundation/gap-profiles --live
```

`--max-batches N` bounds the prefix of the assignment, not N new datasets.
`--retry-failures` explicitly revisits failed resources after their recorded
retry deadlines; successful resources reuse their checkpoints.

A retry can recover a failed count after the original samples. That receipt is
stored separately: it cannot retroactively turn an offset-zero fallback into
middle/tail sampling. Original failures remain in history. Managed wait receipts
include routine throttling as well as backoff, so their number is **not** reported
as an HTTP retry count.

For `RESPONSE_TOO_LARGE` during full-row sampling, an explicit retry can project
only the assigned missing fields and `:id`, with one row per start/middle/tail
window. Unselected fields are not labeled null or absent. The original byte-cap
failure remains in the checkpoint and the profile declares the narrowed scope.
Use `--only-batches batch-0027 batch-0028` with `--live --retry-failures` to
recover selected frozen batches without re-requesting unrelated failed stages.
Other committed batch hashes are verified and preserved in the progress ledger.

For failed native column counts, a bounded exact-field `IS NOT NULL` query can
still retrieve up to three values. An empty successful response is recorded as
`source_native_empty_non_null_query`, scoped to that endpoint and query time;
it does not invent a total row count or null count. The independent verifier
reconstructs the exact filtered request fingerprint. Use `--skip-count-recovery`
with an explicit selected-batch retry to avoid repeating expensive count failures.
All recorded host Retry-After deadlines still apply.

`--live --original-identity-only` rechecks the returned metadata identity of the
original seven profiles without resampling them or relabeling their old counts.

```sh
uv run python -m releases.native_stack_r1.verify_source_gap_profiles \
  --root releases/native_stack_r1/data/source-foundation \
  --output releases/native_stack_r1/data/source-foundation/gap-verification
uv run python -m releases.native_stack_r1.build_source_foundation \
  --data releases/native_stack_r1/data \
  --output releases/native_stack_r1/data/source-foundation
```

The verifier accounts for **all 4,127 target fields**, including unattempted and
failed ones, and checks checkpoint/profile agreement, timed request/body hashes,
sample caps and presence-count arithmetic. The combined build consumes only
finalized, exact-assignment batches and independently validates its graph.
Runtime summary verification rejects changed component and review dependencies.

The builder itself now invokes the specialized gap verifier; updating generic
artifact hashes cannot bypass dataset-identity, sample arithmetic or query-plan
validation. Metadata parsing requires the returned Socrata `id` to match the
requested ID. Older checkpoints receive a bounded metadata identity recheck;
their original profiles are retained, and changed revision markers invalidate
current-revision reuse rather than silently refreshing old samples.

The resource ledger exposes count observation time and method alongside sample
coverage. A metadata check is valid **as of its recorded source request**, not
forever. Artifact generation time is never substituted for source observation
time. Missing geometry/CRS evidence likewise must not be reported as a verified
spatial join just because the non-spatial attributes were readable.

## Refreshing dependent evidence without resampling

After rebuilding the root, refresh the SIEP mapping and join-validation sidecars
offline so they pin the current field/resource artifacts. If that changes the
SIEP mapping-file hash, run the SIEP values module with `--finalize-only`.
It compares every property of the frozen assignment except the upstream mapping
file hash. Any changed flow, field, query, dictionary, bound or historical source
status rejects reuse. An explicit compatibility receipt records old/new mapping
hashes; the original assignment and observation receipts are not rewritten.
No HTTP client is used by this finalization command. Rebuild the root once more
to pin the final sidecar manifests, then run runtime and full-suite verification.

## Semantic acceptance

Reviewed mappings have a real ingestion path through
`source_foundation_review_registry.py` into the combined build. Reviews under
`source-foundation/semantic-reviews` must pin the resource, current source
revision, exact field set, evidence files and passing mapping-test receipts.
Missing or stale evidence fails closed. A self-authored PASS and its matching
hash establish integrity, **not independent semantic truth**; main review still
has to assess the mappings before placing approved artifacts there.

The root manifest and `gap-verification/manifest.json` are the current numerical
receipts. Do not infer completion from this runbook, a started process, or a
passing unit test. Broader access, documented meaning, units, grain and tested
joins remain separate acceptance gates.

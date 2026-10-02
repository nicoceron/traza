# Durable retained geographic refresh outcomes

R070, S34 and S40 require the last source attempt to remain distinct from the
accepted retained edition. Geo refresh already owns the geographic filesystem
and exclusive root lock; this extension keeps those owners and grants no P05,
network, serving, quarantine or generation-promotion authority.

Each explicit refresh records an immutable admission, optional prepared candidate
and terminal outcome under `.refresh-runs/<layer>/<run>/`. Hashes and predecessor
bindings cover the exact specification, prior pointer and candidate manifest.
Records contain no source rows, credentials or arbitrary paths. Each record is
bounded to 16 KiB; at most 100 attempts per layer are admitted. Capacity exhaustion
refuses acquisition. This slice performs no journal garbage collection.

The deployment supplies the canonical absolute root. Local callers may resolve
their trusted temporary root once before creating the store; individual revision
and journal descendants must not be normalized later to accept a substituted
symlink. Noncanonical roots and symlinked descendants are refused.

Publication flushes retained files and the revision directory before installing
the revision; it flushes the new pointer and its parent before pruning. The
journal records publication separately from derived exposure work. A source or
build failure before publication cannot be represented as a new accepted edition.

An interrupted attempt blocks another refresh of that layer until an explicit
`reconcile --layer <id> --run-id <id>` under the same root lock. Reconciliation
performs no acquisition, publication or pointer rollback. It checks the exact
prior/candidate bindings and current retained files: a verified candidate already
at the pointer is published; the unchanged prior pointer means interrupted before
publication. Any third pointer, malformed receipt, changed manifest or corrupt
artifact refuses reconciliation. A live lock refuses all writer actions. Completed
receipt replay returns the original outcome without source work. Other layers and
retained case/report evidence remain unaffected.

Use the same configured root and the exact attempt ID shown in source operations:

```bash
python -m ops.runtime.geo_city reconcile --root /srv/cpdi/work/geo \
  --layer bogota-buildings --run-id geo-bogota-buildings-0123456789ab
```

The example ID is illustrative. This is an explicit operator action, not an API
write or automatic retry. Incomplete receipt installation, unknown files in an
attempt directory, capacity exhaustion and tampering require operator review;
this command does not repair those conditions. The journal retains every admitted
attempt within its cap, while the source operations response shows the latest 20.

The source operations index reads the bounded receipts and displays attempt
outcomes separately from its freshly verified accepted edition. An unresolved
attempt is labelled as awaiting reconciliation, not assumed active or successful.
A receipt does not approve schema meaning, rights, serving or source freshness.
Missing journals on older installations mean no attempts recorded, not zero source
failures. Existing per-layer controls and retained-integrity incident authority
remain unchanged. Upstream schema/meaning quarantine is outside this slice.

Acceptance must use actual subprocess termination before and after pointer
replacement, no-fetch reconciliation, exact outcome replay, corrupt/ambiguous
refusal, live-lock refusal, file/parent fsync ordering, unchanged old state and
unaffected layers. Isolated real API/BFF/browser acceptance must show a failed
attempt beside the accepted edition. Process-kill tests and fsync-order checks do
not establish physical storage-loss or power-failure recovery.

Local acceptance on 2026-10-02 passed 70 focused Python tests, including actual
SIGKILL before and after pointer replacement, and 51 web client tests; TypeScript,
the production web build and package boundaries passed. An isolated real API,
BFF and Chrome session showed a failed source attempt beside the unchanged
accepted edition, a working census map with 200 synthetic residents, an actual
killed process awaiting reconciliation, and the exact normal CLI reconciliation
receipt after selection reload. Reconciliation and replay made no additional
source requests. At 375 CSS pixels the document also measured 375. No source
incidents or serving decisions were created. The tab, viewport override, local
listeners and temporary state/credentials were removed. Evidence is retained in
`artifacts/geo-refresh-browser/acceptance.json`; it is local acceptance, not a
deployment or upstream-source acceptance claim.

Independent review added list-level receipt and subject verification, explicit
selected-detail reloading, and invalidation of old views during revalidation or
denial. The normal UI reload preserves an unsent decision draft. A second isolated
browser run reconciled another killed refresh without switching the selected
layer, then revoked its disposable operator through the normal P05 owner. The
next read removed both the list history and selected accepted edition; retry did
not resurrect them. Late-response and successful-retry behavior is covered by
the shared read coordinator tests. This follow-up receipt is
`artifacts/geo-refresh-review-browser/acceptance.json`, with its own complete
credential/state/server/tab teardown. Publication review also verified a final
parent-directory flush after removing each temporary receipt name; cleanup
failure cannot replace the original installation error.

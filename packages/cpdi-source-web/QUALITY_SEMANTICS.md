# P12 silver quality semantics

P12 normalization runs before P13 in the P21 DAG. A missing `quality_result`
therefore does not mean that the source passed quality checks. P12 emits the
typed, provenance-complete silver batch with `quality_status=pending_review`
and `record_status=review_required`. This state is eligible for P13 input only;
it is not a certification or promotion decision.

When a P13 result is supplied, it must be pinned to the effective source
revision. `pass` produces a passing quality state and `warning` produces a
warning state. `fail`, `error`, `skipped`, unknown statuses, and revision
mismatches fail closed. P12 never converts a missing or non-passing result to
`pass`.

P13 must run after silver normalization and its promotion gate remains
required before any downstream curated or published projection is promoted.

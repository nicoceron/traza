# Assigned review queue and workflow library

Status: implemented as an authorized private workflow queue. Relevant requirements are R003, R024, R054 and R055; this covers the assigned-work and saved-library portion of S03 and S27. This is not a claim that every dashboard metric or notification channel in those screens is complete.

`/review-queue` opens a dedicated screen with shared customer login and operator access. The default view is cases owned by the current principal or containing an open task assigned to that principal, excluding attention states they already marked as viewed. Filters cover title, workflow kind, exact case owner, personal assignment, retained business disposition, overdue work, required-evidence freshness, and personal acknowledgements. Every result links to `/cases?case=<case_id>`. Task reassignment remains a saved workflow revision in the existing case workspace.

The additive [accountable escalation contract](REVIEW_ESCALATIONS.md) keeps assigned
finding reviews in these same workflow tasks and queue projections. Its dedicated
commands preserve the exact retained basis and current reviewer authority; ordinary
edits cannot remove or resolve a managed escalation. The source implementation is
awaiting coordinated isolated validation, and adds no external delivery channel.

## Priority and freshness

The default versioned rule is `mandatory_gaps_then_candidate_findings_then_routine/1`:

1. Missing or stale mandatory evidence, including a relationship without its required pinned published policy.
2. Unresolved candidate findings when mandatory current evidence is available.
3. Routine review.

A published policy may instead select `candidate_findings_then_mandatory_gaps_then_routine/1`, which swaps the first two tiers. Each case is ranked by the rule of its own pinned policy revision; see [decision lifecycle](DECISION_LIFECYCLE.md). The server applies this ordering to the full authorized tenant projection **before** selecting a page. Equal tiers use newest retained revision time, then case ID. It never sorts a recent bounded sample and represents that sample as a complete library priority. Each item reports its rule and tier, and the page reports its ordering and the default rule.

Each required check contributes at most one missing or stale count. Missing means the check was not executed successfully, a required source observation is absent/incomplete/future-dated, the outcome is not checked/unavailable, or no supported validity deadline exists. A stored stale outcome with an otherwise complete observation is stale even if its date has not expired. Source policy deadlines use the producer's observation time and the pinned rule's freshness hours. Check `valid_until` dates include that entire UTC day. The earlier supported deadline wins. The maximum representable check date saturates at the end of that date without overflowing. Manual policy requirements remain missing until a supported collection path exists.

Freshness is evidence availability at the queue's time boundary. It is separate from identity confidence, match review, scope date and the business decision. Candidate matches are not asserted identities. A `current` filter is not approval readiness; full policy and approval checks still run in the existing workflow engine. Open task due dates are overdue after their UTC calendar day. Business decision expiry applies on its stated UTC expiry day.

## Persistence, authorization and snapshot pagination

P05 owns migration `p05_0019__review_queue_projection.sql`. Immutable derived rows retain each projected revision, mandatory evidence windows and open task assignments. The existing workflow repository calls `session.review_queue.project(work)` immediately after inserting the authoritative revision in the same transaction. Failure rolls back the work save. Projection creation verifies the retained work hash, immutable source binding and previous-revision hash. Queue reads verify each returned projection and its indexed windows/tasks against that retained source; mismatches fail closed and do not repair or rewrite historical hashes.

The first page freezes a projection sequence watermark and precise UTC `as_of`. A cursor is bound to tenant, actor and all filters and expires after 15 minutes. Subsequent pages use historical projections at that watermark, so a concurrent revision does not omit or duplicate a case. Current authentication, tenant active state, quarantine and lifecycle restrictions are rechecked on every request. A restriction can remove a result from an existing snapshot. Evidence timestamps and acknowledgement timestamps are compared with fixed microsecond precision; lifecycle deadlines use P05's precise UTC comparison helper.

`GET /v1/review-queue` requires `case:read`, uses the filters above, and accepts `limit` from 1 through 50 and an optional cursor. It returns a typed page, next cursor, snapshot time, projection watermark, ordering and default priority rule; each item carries its own rule and tier. The UI requests 20. The result count describes that page, not an organization total. Unknown or repeated query parameters are rejected. Private responses are not cached.

`POST /v1/review-queue/{case_id}/acknowledge` requires `case:write`, the current revision number, work hash, attention hash, reason and an idempotency key. Cookie requests also follow shared origin/CSRF protection. Acknowledgement records the actor and exact attention state and emits an audit event. It does not approve, change disposition, finish tasks or write a new work revision. A new revision, newly missing/stale evidence, overdue task or expired decision makes attention visible again. A stale acknowledgement is rejected. Replaying a committed key returns its original receipt and cannot silence a later revision.

The browser reuses one key while retrying the displayed attention state and validates the returned actor, tenant, case, revision and hashes before accepting success. Page navigation can discard that in-memory key; a fresh query reveals a committed acknowledgement. Retrying the same attention with a different key reuses the unique actor/revision/attention acknowledgement, without duplicating the acknowledgement or changing case truth. There is no bulk auto-acknowledgement or automatic approval. Editing filters hides stale page actions until the new query is submitted.

## Retained database backfill

Startup uses the existing internal `dagster-callback` identity and at most ten transactions of 100 latest cases. `backfill(context, limit=100)` requires a global context with no tenant and an `internal_service` principal holding `internal:review_queue_backfill`; a tenant-bound administrator, including wildcard administrators, cannot run it. Each source revision is verified before projection insertion. Completed batches remain committed, so interrupted runs resume without copying or changing source evidence.

If any latest revision in the tenant is unprojected, the queue returns `503 REVIEW_QUEUE_INDEX_PENDING` rather than showing a misleading partial library. Startup does not loop without a bound, and health checks do not mutate the queue. Libraries larger than 1,000 retained cases may need additional trusted batches. With the normal API runtime environment already configured and the database migrated and internal identity registered by normal startup, an authorized operator can resume one batch at a time from the repository root:

```sh
uv run python - <<'PY'
from cpdi_api.runtime import RuntimeClock, RuntimeIds
from cpdi_app_state import SQLiteApplicationState
from cpdi_config import load_api_settings
from cpdi_contracts import MutationContext

settings = load_api_settings()
state = SQLiteApplicationState(
    settings.app_db_path,
    clock=RuntimeClock(),
    id_factory=RuntimeIds(),
    pepper_file=settings.app_token_pepper_file,
    production=settings.common.environment == "production",
)
context = MutationContext(
    trace_id="operator-review-queue-backfill",
    principal_id="dagster-callback",
    purpose_code="review_queue_backfill",
    idempotency_key="operator-review-queue-backfill-batch",
)
with state.write(context) as session:
    result = session.review_queue.backfill(context, limit=100)
print(result.model_dump_json())
PY
```

Repeat only while `remaining` is true. Output contains only processed count and a remaining-work boolean. This command does not issue credentials, create memberships, delete data, change work content or bypass an integrity failure. Inspect a failure through the established evidence-integrity process; do not change retained hashes or migration checksums. No network endpoint exposes this global backfill.

## Verified limits

Automated isolated tests cover full-library ranking beyond the page size, complete cursor traversal, snapshot stability after updates, live restrictions, assigned task deadlines, evidence expiry at exact microseconds, tenant isolation, backfill authorization and resumption, safe maximum dates, exact-revision acknowledgements and authenticated API/client handling. The implementation does not deliver email/push notifications, invent organization totals, provide bulk decision approval, or implement retention deletion of projection history. Historical rows are retained to preserve snapshot and audit semantics; storage compaction is a separate lifecycle concern. Runtime source refresh remains the existing repeated-work engine.

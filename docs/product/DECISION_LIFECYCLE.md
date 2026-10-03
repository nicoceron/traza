# Accountable decisions over time and a policy-ordered review queue

Status: source implementation with isolated Pegasus source tests. No deployment,
real-browser journey, live sensor run or customer acceptance is claimed.

This slice addresses R050, R024 and the assignment-accountability part of R054
for S28 (case and decision) and S09 (finding review). It extends the existing
P05 work revision, review-queue projection, audit chain and signed P21 callback
patterns. It adds no table, migration, role or browser storage. Escalation,
reassignment and rebase of policy checks remain the
[accountable escalation contract](REVIEW_ESCALATIONS.md).

## Structured alternatives

`WorkDecision.alternatives` is a bounded list of at most ten
`{option, rationale, rejected_reason}` entries (300/1,000/1,000 characters, all
required, options distinct ignoring case). Revisions saved earlier hold free text,
and their SHA-256 covers that exact string, so the contract still reads a string
and serializes it unchanged. The workflow writer accepts a string only when it is
the prior revision's value carried forward unchanged; any new or edited text is
refused with `DECISION_ALTERNATIVES_STRUCTURED_REQUIRED`. Replacing retained text
with a list is an ordinary decision change: an approval keeps the existing
review and independence rules. The case editor shows retained text read-only and
replaces it only when the user adds an alternative; the text stays in earlier
revisions and their reports. A server draft from before this change that recorded
`""` for "none" is restored as an empty list unless the case itself retains text.
Case reports label each option, its rationale and its rejection reason.

## Owner and assignee changes

Every revision appended by the central workflow writer compares the case owner
and the owner of each task present in both revisions. When any differ, the
existing `case.workflow.revised` audit event carries `owner_changes`
(`scope`, `task_id`, `before`, `after`); the event principal is the actor who
made exactly that change. Ordinary edits, escalation reassignment and the bulk
case-assignment command all pass through this writer. A newly created task is an
assignment, not a change, and is visible in the revision itself.

`GET /v1/workflows/{case_id}/history` now returns `WorkHistoryItem`s: the
previous summary plus `reopened_reason` and `owner_changes`, derived from the
hash-verified preceding revision with the same function the audit uses. The diff
is therefore also available for revisions saved before this change, while the
audit metadata exists only for new revisions. "Informes e historial" shows each
change with the actor who saved it.

## Expiry of lapsed approvals

An `approved` or `conditionally_approved` decision with `expires_on` lapses on
that UTC day, the same rule the review queue already used for `decision_expired`.
The brief named conditional approvals; a dated unconditional approval states the
same validity limit, so both are expired. Undated approvals and other
dispositions never expire.

`decision_expiry_sensor` (hourly, **stopped by default**) runs
`decision_expiry_job`, which calls the signed `/internal/v1/decisions:expire`
callback at most ten times per run, following its cursor. Each call:

1. Reads, as `dagster-callback` without a tenant, up to 100 current case heads
   whose projection is an approval with `expires_on` on or before today, in a
   stable tenant/case order, excluding inactive tenants and quarantined,
   restricted or retention-expired cases. It reports `index_pending` when any
   latest revision is not yet projected, instead of claiming completeness.
2. Opens one tenant-bound write transaction per case with the deterministic key
   `decision-expiry:<sha256(ticket)>`. P05 reloads and verifies the exact head;
   a newer revision, a hidden case or a decision that no longer lapses returns
   `superseded` and writes nothing.
3. Appends through the normal writer: decision `expired` with a system rationale
   that names the lapsed revision and date, the original conditions, expiry date
   and alternatives kept; `reopened_reason = DECISION_EXPIRED`; and one open
   task "Registrar una nueva decisión…" owned by the case owner and due on the
   expiry date. Checks, evidence and every earlier revision are unchanged. The
   same transaction writes the queue projection, the operation receipt, the
   `case.workflow.revised` and `case.decision.expired` audit events and any
   existing webhook revision event.

The system actor holds only `internal:decision_expiry`, granted to the
code-owned internal service role by the existing trusted-startup upgrade. It
never receives member `case:read`, `case:write` or `case:review`: the writer's
authority hook accepts it only for the exact lapsed-approval transition, and a
generic workflow update with the same context is refused. A retried run replays
the retained operation receipt. A case-specific refusal (for example an inactive
case or task owner, `WORK_TASK_LIMIT` at 100 tasks, or the size bound) is recorded
once per revision and code as `case.decision.expiry_blocked` and retried against
the current head on later runs; the queue keeps showing the lapsed decision.
Configuration, authorization and integrity failures fail the run. The job's
output metadata reports expired, superseded and blocked counts, blocked codes,
`remaining` and `index_pending`.

### Runbook: start the sensor

After the API and Dagster images containing this change are deployed and the API
has completed trusted startup (which grants the new internal permission), start
only this sensor from the existing Dagster workspace:

```sh
docker compose exec dagster-daemon dagster sensor start \
  --workspace /etc/cpdi/dagster/workspace.yaml decision_expiry_sensor
```

Kubernetes equivalent:

```sh
kubectl -n cpdi exec deployment/dagster-daemon -- dagster sensor start \
  --workspace /etc/cpdi/dagster/workspace.yaml decision_expiry_sensor
```

Verify the first `decision_expiry_job` run's output metadata. With no lapsed
approvals it reports zero counts. Investigate any `blocked_codes` through the case
(for example reassign an inactive owner) rather than editing SQLite or receipts.
Replace `start` with `stop` to pause it; already recorded expiries remain.

## Policy-selected review priority

`PolicyContent.priority_rule` is a closed, versioned choice:

| Rule | Tier 0 | Tier 1 | Tier 2 |
| --- | --- | --- | --- |
| `mandatory_gaps_then_candidate_findings_then_routine/1` (default) | missing or stale required evidence | unresolved candidate findings | routine |
| `candidate_findings_then_mandatory_gaps_then_routine/1` | unresolved candidate findings | missing or stale required evidence | routine |

Both order the same categories, so a tier means the same depth under either rule
and one queue can hold cases governed by different policies. Each case is ranked
by the rule of its own pinned published policy revision; cases without a policy
use the default. The projection records `priority_rule` only for a non-default
rule, so every projection retained before this change keeps its exact hash. The
complete-library SQL ranking applies the rule before pagination; ties remain the
newest retained revision and then the case ID. Each queue item returns its
`priority_rule`, `priority_tier` and category, P05 re-derives them while
verifying the projection, and the browser recomputes them and rejects a page that
is out of order. The page declares
`ordering = case_policy_priority_tier_then_newest_revision_then_case_id/1` and the
default rule. Policy authors choose the rule in the policy editor; publication,
pinning and test preview are unchanged and the preview explains the chosen rule.
This is work ordering, not a risk score or a decision.

## Finding view

`/w/{workspace}/findings/{case}?revision=N&check=ID` is a workspace-bound S09
route beside `/review-queue`; queue items with unresolved candidate findings link
to it. The session must match the address workspace before any read. The view
reads the hash-verified case head and, when an older revision was requested, that
exact revision, and labels it historical. For each candidate finding it shows the
selected directory subject and masked identifier, the check's execution, source
outcome, identity, provenance, processing, review, receipt, rationale and
validity date, the source's retained candidate rows (listing identifier, listed
name, matched value, method), unchecked scope, and customer private-list matches
through the existing card. Evidence opens in the existing evidence inspector.
Reviewer information is the escalation requester, assignee and resolution when a
managed task exists; otherwise the view says that no individual check reviewer
is recorded and names who saved the revision. Actions are listed with the
authority they need: record acceptance/rejection in the case, escalate a pinned
policy check, resolve an escalation assigned to the viewer, open the current
revision. Deciding the case is never offered from a finding.

## Verified and not verified

Pegasus runs under the shared execution lock: `decision-lifecycle-r1` found lint
issues and two API fixture errors (93 client tests passed); `decision-lifecycle-r2`
passed format, OpenAPI export, lint, boundaries, TypeScript and the full web
suite (786 client and 82 BFF/node tests) and 1,772 focused backend tests, with
two more API fixture errors, one existing test stub broken by an audit-call
change (since kept call-compatible) and two setup errors from the host's missing
WeasyPrint native libraries; `decision-lifecycle-r3` passed static checks, 111
focused backend tests and 20 client tests. These isolated source tests cover: contract
bounds and legacy hash round trips; real P05 writes for legacy text carry-forward
and conversion, owner/assignee audit and paged history, expiry with replay,
superseded/hidden tickets, inactive owner and task-limit refusals, absence of
member authority and unindexed reporting; queue ranking under both rules with
mixed policies; signed callback, history and queue routes through real
middleware; Dagster definitions, cursor bounds, failure propagation and client
signing; report labelling; and browser client validation and server-side
rendering of the editor, history, queue rules and finding view.

Not verified: a real-browser journey (including 375 px layout and keyboard use
of the new controls), the sensor running on the cluster against deployed data,
concurrent reviewers, delivered notifications (none are sent), and customer
acceptance. The finding view adds no server endpoint; its actions are performed
in the existing case editor and escalation panel.

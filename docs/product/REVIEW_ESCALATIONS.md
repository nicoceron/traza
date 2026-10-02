# Accountable escalation of a retained policy check

Source implementation for R020, R050, R054 and S09/S28. This slice is limited to
saved relationship checks governed by a retained published policy. It does not
create a supervisor role, authorize a final business decision, connect another
source, or establish external notification/customer acceptance. Tests have been
authored for isolated state/API/client execution; Pegasus validation is pending.

The case's existing immutable `WorkRevision` owns each `WorkTask`. An optional
`review-escalation/1` task field retains requester/time/reason, exact case revision
and SHA, check SHA, published policy revision and SHA, selected subject and check
evidence IDs/hashes/source revisions, reviewer membership proof and deadline.
Absence of the field is excluded from serialization, preserving old task/work
hashes and original report inputs. No table or separate task state is added.

`POST /v1/workflows/{case_id}/review-escalations` requires normal current
`case:write`, an idempotency key, expected work revision/SHA, selected check SHA,
reason of at least ten characters, assignee and due date. The assigned member
must be active, in the same workspace, different from the requester, and have
current case read/write/review access. A workspace membership list is a choice
list, not evidence of that eligibility; the command verifies the actual target.
An unavailable check can be escalated without claiming the source ran.

The transaction sets the check to escalated, resets the business decision to
pending, appends the task/work revision, projects the normal assigned review
queue, writes the ordinary actor/request-bound `work_operation`, and audits the
request. Any append/projection/audit/receipt failure rolls back the transaction.
The task is visible in the assignee's existing queue with its due date. No email,
push notification or external message is sent by this command.

`POST /v1/workflows/{case_id}/review-escalations/{task_id}` requires the exact
current revision/SHA and an explicit reason. Its closed actions are:

- `reassign`: an eligible current reviewer and explicit due date replace routing.
- `resolve`: only the currently assigned actor with `case:review` may record
  accepted, rejected match, or needs information, with a reason and receipt.
  The result pins the actual reviewed work revision/SHA, actor and time. It does
  not assert corroborated identity, remove evidence gaps or approve the case.
- `cancel`: retains the task and its original basis with a cancellation reason.
- `rebase`: explicitly pins the current version of the same check after a
  material change; it clears the old resolution from the new task version.
  The old resolution remains in immutable earlier work revisions.

Routing and cancellation require current case-write access, not the previous
assignee's live credential. If that revoked member also owns the whole case,
the existing case-owner reassignment must happen first; escalation does not
bypass the active case-owner invariant. A stale, missing, revoked or unauthorized
target cannot receive a new assignment. Cancellation cannot be used as approval.

All work producers pass the central append hook. Changes to scope, the exact
directory subject, pinned policy or linked check/source evidence reopen the
authoritative task and reset its check/decision. The old basis and resolution
remain attached and explicitly marked stale until rebase. Unrelated notes and
generic task edits do not change the basis. Removing/replacing a policy check
keeps its task open against the old binding; cancel it explicitly before creating
a different review. The server does not guess a replacement check. New source
publications outside the case are not substituted or fetched to reinterpret its
retained bytes; existing readiness/current source-impact checks remain separate.

Only one non-cancelled, non-superseded task governs a check. A new explicit request
after a completed review records `superseded_by` on that older task in the new
work revision. Later material changes reopen only the newest authoritative task;
earlier completed resolutions stay historical. An already open task must be
resolved or cancelled before another request. Generic create/update cannot
introduce a new unbound escalated label, alter managed metadata, remove a managed
task, or override its resolved review fields. Historical unbound escalated labels
remain readable and may remain unchanged; creating a managed task is explicit.

The browser uses the ordinary workflow operation marker and exact revision
readback. A lost reply, auth failure or denied lookup keeps the same key. A closed
correctable refusal permits correction only after an authorized exact
`WORK_OPERATION_NOT_FOUND` HTTP 404. Late session/editor responses cannot write,
clear a newer marker or update the current panel. The retained-basis inspector
verifies the old work/check/policy/evidence hashes and material digest through
normal current case-read authorization; historical/read-only viewers can inspect
it independently of mutation permissions. Unsaved edits and in-flight operations
continue to block conflicting actions.

Final business approval keeps the existing independent-review policy and
preparation history. Resolving an escalated finding is a material review step;
it does not erase that actor's preparation history or grant a new approval power.
Old case revisions and generated report artifacts are immutable. New reports
retain the task metadata through the existing whole-task evidence section.

Focused validation commands (run on Pegasus under the shared execution lock):

```sh
uv run pytest packages/cpdi-app-state/tests/test_workflow_escalations.py packages/cpdi-app-state/tests/test_case_assignment.py packages/cpdi-app-state/tests/test_workflow_policy.py packages/cpdi-app-state/tests/test_policy_review_regressions.py apps/api/tests/test_review_escalation_routes.py packages/cpdi-reports/tests/test_escalation_legacy_report.py --basetemp artifacts/tmp-review-escalations -q
cd apps/web
npm exec vitest run tests/review-escalations.test.ts tests/workflows.test.ts
node --test tests/private-proxy-function.test.mjs
npm run typecheck
```

The combined integration includes both routes in the product and protected-route
inventories. They remain outside the earlier finite R001 acceptance slice even
though their dedicated API fixture proves foreign-tenant refusals.

## Verification checkpoint

The first Pegasus run passed 52 backend tests, 37 client tests, 28 BFF checks,
TypeScript and package boundaries. Two test-fixture errors and remaining Ruff
formatting were corrected without relaxing runtime guards. The next run passed
54 backend tests, including those corrections and the actual foreign-tenant
task-change refusal; its newly added private-list fixture lacked a required name.
After supplying that normal fixture field, checkpoint `0518c59` passed all 20
escalation-state tests plus lint and formatting. The repeated client and
TypeScript checks passed. Retained receipts are `escalation-pegasus-focused-r1.log`,
`r2.log` and `r3.log` under the completion artifacts directory. These are focused
runs plus corrections, not a clean full regression result.

The final state test covers exact private-list revision/evidence retention across
a normal refresh. Actual browser interaction and integrated full regression are
still required. No deployment or genuine customer acceptance is claimed.

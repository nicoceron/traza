# Versioned tenant review policies

Implements the policy authoring portion of R017, R024 and S38 from the
[full plan](FINAL_PRODUCT_PLAN.md). This contract describes executable policy
configuration, not universal legal applicability, source-access approval,
probabilistic scoring, or final live acceptance.

The P01 `PolicyContent` binds a name, purpose, subject type and jurisdiction to
up to twenty explicit source/evidence checks. Every check states required,
optional or not-applicable status, justification, collection method and a
freshness bound between one hour and one year. The configuration may contain
optional/not-applicable rules without inventing a universally mandatory source.
All approvals still require an independent authorized reviewer.

Only the existing OFAC SDN and UN Security Council readers may be configured as
connected readers. Their check IDs match the existing case capture pipeline.
Other requirements use `manual_evidence`; that does not create a connection,
execute a provider, verify a document or satisfy the requirement. Several
distinct manual requirements may share a source, but connected-reader checks
cannot be duplicated to create contradictory source requirements.

The priority rule is a closed, versioned choice. The default
`mandatory_gaps_then_candidate_findings_then_routine/1` orders required
missing/stale evidence first, unresolved candidate findings next, then ordinary
review; `candidate_findings_then_mandatory_gaps_then_routine/1` swaps the first
two. The review queue ranks each case by its pinned policy's rule
([decision lifecycle](DECISION_LIFECYCLE.md)). Identity, source outcome, review
and business disposition remain separate. There is no numerical probability or
automatic legal verdict.

## Persistence and commands

P05 migration `p05_0009` adds immutable revision and operation tables. Creating
or changing a draft appends a revision; publishing appends a separate immutable
published revision. An older publication remains available when a later draft
is saved. SQL triggers prevent updates/deletes of revisions and receipts. Each
revision is hash checked against its full content, tenant/ID/actor/row bindings
and predecessor. The API cannot rewrite a publication in place.

Draft create/update/publish requires explicit `policy:manage`. Published reads
require `case:read`; drafts and operation reconciliation require management
permission. Workspace administrator is the intended manager; analyst/reviewer
permissions do not implicitly grant policy editing. Authorization is checked
again when replaying an old operation.

Every mutation uses an actor/tenant-bound idempotency key and canonical digest
of `{action, body}`. Replays return the original revision. Expected revision
prevents lost edits; publication additionally requires the exact tested draft
content hash. Writes, operation receipt and audit event share a transaction and
savepoint. A caught command failure leaves no partial publication.

Routes registered by `register_policy_routes`:

| Method | Route | Behavior |
| --- | --- | --- |
| GET | `/v1/policies` | Cursor list of latest published version per policy; managers can request latest draft/publication instead. |
| POST | `/v1/policies` | Create saved draft. |
| POST | `/v1/policies/test` | Validate configuration and explain required/manual/readers/priority/limits; no source calls or findings created. |
| GET | `/v1/policies/:id` | Exact revision or latest publication; manager can request draft. |
| GET | `/v1/policies/:id/history` | Bounded descending revision history, draft visibility permission checked. |
| POST | `/v1/policies/:id/draft` | Append changed draft using expected revision. |
| POST | `/v1/policies/:id/publish` | Publish exact saved draft using expected revision and content hash. |
| GET | `/v1/policy-operations/:key` | Reconcile original actor/request to immutable saved revision. |

Lists and history are bounded to fifty records per page. Unknown query fields
are rejected. Requests and responses remain private/no-store through the
existing private BFF. The browser retains only uncertain operation key/digest
and action in session storage, namespaced by tenant and actor; it stores no
credential or private policy body there. Successful writes are reopened and
hash checked before clearing the marker. Saved drafts recover from P05.

## Case integration

`ApplyPolicyRequest` carries the expected case revision plus policy ID,
published revision and hash. The workflow producer resolves
`session.policies.published(id, revision, context, sha256)` and retains the full
immutable policy snapshot in `WorkEvidence(kind="policy")`. The case scope
stores the policy name and exact `id@revision:sha256` reference. A new published
version does not retroactively replace that evidence.

The root workflow implementation owns enforcement of applicability, mandatory
check immutability/freshness, evidence validity, re-review and source capture.
Only the current relationship/legal-entity workflow can apply a policy; other
subject types may be authored without claiming their execution is implemented.
Mandatory unsupported manual evidence remains a gap. An optional flag in an
edited check cannot bypass a pinned required rule. The ordinary policy authoring
endpoint does not grant case write/review permission.

Policy execution calls the existing runtime through `screening_sources(name,
source_ids)`. Only required/optional connected sources in the pinned version are
executed and retained; not-applicable and omitted sources are never requested.
Unknown/duplicate/empty selections fail before fetching. The returned source
IDs must exactly match the selection before case persistence. The public
`screening(name)` contract continues returning both independent sources.

Applying a new policy resets check review even when source versions are
unchanged. A subsequent refresh populates the reset checks without carrying
the previous policy's human review. Source observation time controls policy
freshness; editing a review's validity date cannot extend source freshness.
The API rejects a policy whose jurisdiction differs from the case.

Final approval is a separate action: it cannot simultaneously change scope,
checks or evidence. Its actor must differ from the case owner and every actor
who prepared these fields during the current policy cycle. An intervening
note/task edit does not erase earlier preparation. The read-only history check
validates retained hashes and predecessor links and scans at most 1,000
revisions; exceeding that bound fails closed and requires reapplying the policy
and repeating review. It does not silently grant an independence exemption.

`PolicyWorkspace` provides permission-aware list/edit/test/publish, saved draft
reconciliation and immutable history. `ApplyPolicyPanel` receives the selected
work/token/tenant, disables incompatible published choices, reads the exact
selected version again, and uses the existing workflow mutation/reconciliation
path. A late application response for a different selected case is discarded.

## Verification boundary

Focused tests cover contract validation, unknown connected readers, freshness
bounds, required/optional/not-applicable configurations, independent review,
publication/hash mismatch, immutable SQL, tenant/role denial, stale expected
versions, restart/readback, original-publication retention, audit integrity and
transport reconciliation. These are isolated test policies, not legally approved
customer policies. Actual browser policy authoring and case application, final
integrated migration tests and the full-plan acceptance matrix still need their
own receipts before this slice is called accepted.

The focused integration regressions additionally prove unchanged-source refresh
after policy replacement, future/exact-expiry/stale source rejection, source
outcome/execution tampering denial, independence across intervening edits,
independent approval success, same-action preparation denial and jurisdiction
mismatch atomicity. The real runtime with isolated source publications verifies
OFAC-only and UN-only network selection, excluded-source non-retention and
wrong-source response rejection; the legacy multisource suite remains passing.

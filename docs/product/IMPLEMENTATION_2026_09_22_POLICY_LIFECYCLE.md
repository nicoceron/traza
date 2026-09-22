# Published policies, scheduled reviews and report lifecycle — September 22

This checkpoint follows `9f3799c`, which was pushed to both the implementation
branch and `main`. The full target remains 116 requirements and 46 screens in
the [acceptance matrix](ACCEPTANCE_MATRIX_2026_09_22.md). This is an implemented
and tested extension, not a claim that the entire product or production rollout
is finished.

## Implemented behavior

- `/policies` authors, tests, publishes and reopens immutable tenant policy
  versions. Case application pins the complete published content, revision and
  hash. Required checks cannot be removed or weakened through ordinary case
  edits. Policy execution queries only selected supported sources. Freshness
  comes from retained source observation times, not editable review dates.
- Relationship approval requires a published policy and an independent
  decision maker. Scope/check/evidence preparers in the current policy cycle
  cannot approve it after someone else edits a note. Approval cannot prepare
  material and decide it in the same command. History inspection is bounded
  and fails closed. Prior revisions and historical reports remain intact.
- Dagster has a real stopped-by-default watch sensor and job. Signed internal
  discovery issues bounded opaque tickets. Execution rechecks the original
  creator and current owner, exact policy/configuration, case visibility,
  leases and current permissions. The production API now has an independent
  private callback listener on port 8001; it is absent from public routes.
  Compose/Kubernetes wiring and serialized startup preserve existing secrets.
- `/lifecycle` manages holds, retention deadlines, normal-access restrictions,
  workspace offboarding, and a bounded deletion review inventory. Expired or
  restricted cases disappear from ordinary case/report reads and lists.
  **Retained evidence deletion is not implemented or claimed.** Session verifier
  cleanup removes only bounded expired/revoked authentication state.
- Managed report links pin exact report/case versions, PDF/HTML hashes, allowed
  kinds and expiry. The external capability has its own short-lived HttpOnly
  cookie; it cannot authenticate ordinary case/workspace routes. Every read
  rechecks the grantor, grant, tenant, lifecycle and artifact integrity, including
  after artifact retrieval. Revocation is auditable. Full report contents require
  explicit acknowledgement; field-level redacted exports remain unfinished.
- Uncertain lifecycle commands reconcile through actor-bound operation receipts
  and exact object reads, including shares beyond the first list page. Lost
  one-time link secrets require revocation/reissue; they are not recoverable from
  server storage. An uncertain offboarding response requires operator inspection
  because the command may have revoked the current access.

Contracts and activation instructions:
[review policies](REVIEW_POLICY_CONTRACT.md),
[scheduled work](SCHEDULED_WORK.md), and
[lifecycle/report sharing](LIFECYCLE_AND_REPORT_SHARING.md).

## Migration and compatibility

P05 remains the sole application-state writer and P21 the sole scheduler.
Migrations `p05_0009`–`p05_0014` are additive. Existing serialized case hash
fields and frozen R1 contracts are preserved. Current OpenAPI describes both
workspace authentication and the separately scoped report capability.

Local validation exposed an older health-check bug: integrity inspection called
the migration initializer and could apply newly appearing SQL while an older
process was running. Health checks now compare migration IDs/checksums without
applying DDL. Pending migrations fail readiness until trusted startup. The
already-applied original `p05_0010` bytes were preserved; later privilege changes
went into separate additive migrations. Stored checksums were never rewritten.
Existing exact administrator/reviewer roles receive their new declared actions
without reactivating revoked identities. Case summaries count subjects without
materializing the full subject history.

## Verification

Automated records are isolated test fixtures. Integration checks include:

- 1,006 P01/P05 contract/state tests passed.
- 51 report tests passed; existing artifact generation remains compatible.
- Web type checking, 39 Node gateway/server tests and 175 Vitest tests passed.
- 164 API/current-contract tests passed, one skipped. The combined Dagster,
  private-listener and release suite passed 159 tests, one deselected, after
  declaring the additive private runtime service.
  Independent security tests revoke a share or
  grantor, restrict a case, or offboard a tenant during artifact retrieval and
  verify that no bytes leave the API. An endless stream is bounded and closed.
- Package boundaries, lock validation, migration preservation, Ruff and diff
  whitespace are checked before commit. No fixture establishes real customer
  usefulness, source rights or an actual positive screening match.

The retained local service published and applied a clearly labeled local
OFAC/UN verification policy to an existing source-selected relationship. One
actual Dagster sensor evaluation produced one run request; the actual Dagster
job called the signed private API and persisted a successful watch result with
source revisions. Replay returned the completed dispatch. The watch was paused
afterward. Private receipt:
`artifacts/workflow-live/policy-scheduled-20260922.json`; Dagster run:
`21a25b55-8960-4676-acfc-d6696ee54229`. Source adapters use their normal bounded
retrieval/reuse paths; no synthetic production records were supplied. Unused
Dagster services were explicitly unconfigured for this isolated local run.

This proves one real local sensor/job/API execution, **not continuous daemon or
cluster activation**. No business approval or positive change event was invented.
Browser inspection confirmed the policy/lifecycle entry points and disabled
customer-login state. Full authenticated browser journeys, a configured real
identity provider, live share-receiver acceptance, production deployment and
customer UAT remain outstanding. This commit neither enables a production watch
nor sends a report link to another person.

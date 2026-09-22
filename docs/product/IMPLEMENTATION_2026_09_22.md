# Customer access, repeated work and scenario implementation — September 22

This historical checkpoint was committed as `9f3799c`. Subsequent policy,
scheduled-execution and lifecycle implementation is recorded in
[the next checkpoint](IMPLEMENTATION_2026_09_22_POLICY_LIFECYCLE.md), which
supersedes the corresponding remaining-work statements below.

This extends the September 12 implementation. **The complete product plan is
still unfinished.** [The full acceptance matrix](ACCEPTANCE_MATRIX_2026_09_22.md)
tracks all 116 requirements and 46 screens, including missing engineering and
external acceptance gates. This checkpoint does not reduce that target.

## Implemented

- Standards OIDC login through Authlib, authorization code with PKCE/state/nonce,
  verified issuer/subject/email, tenant invitations, four customer roles,
  expiring revocable sessions, CSRF protection and audited membership changes.
  The same-origin gateway forwards only the two named authentication cookies.
  Team administration has bounded member and invitation pagination. See
  [configuration and access lifecycle](CUSTOMER_IDENTITY.md).
- Private portfolios; at most 100 original batch rows with explicit existing
  relationship-case selection, preview hashes, duplicate correspondence,
  bounded execution, durable leases, cancellation/resume, and uncertain-command
  reconciliation. Claims pin the original case revision and operation key so a
  source-save/worker-completion crash reuses the committed result.
- Watch definitions and manual execution, source-specific comparisons, alerts
  with owner/acknowledgement receipts, and retained usage. Partial, unavailable
  and incompatible snapshots do not prove removals. Usage counts accepted
  logical work once; shared reuse counts zero. `source_calls` counts completed
  source refreshes, not individual HTTP requests or failed network attempts.
  Each source may require several files; no paid provider is enabled.
- Paint, laundry and delivered-cost scenarios with decimal-string arithmetic,
  explicit units/origin/locator/revision/validity/scope, dimensional and tax
  guards, one-input sensitivity, and deterministic hashes. Scenarios save into
  existing private cases. Reports independently recompute the formula and show
  readable input/result/sensitivity evidence. Household estimation and forecasts
  remain disabled until their statistical gates are satisfied.
- Shared customer access throughout existing case panels; recent authorized
  cases on Home; `/team`, `/work` and `/scenarios`; readable retained scenario
  evidence. A shared field component removes the case editor's circular import.

P05 remains the only application-state writer. Migrations `p05_0007` and
`p05_0008` are additive; released migrations and existing work-revision hash
fields are unchanged. Current OpenAPI and the additive product route registry
document customer-cookie or bearer authorization. Frozen R1 files are preserved.

## Verification performed

All records in automated tests are isolated fixtures, not production source
records. The following suites passed during integration:

- P05 plus API: 208 passed, one skipped; later identity/configuration,
  repeated-work and current-contract changes also passed focused reruns.
- P18 reports: 51 passed, including scenario recomputation/tamper rejection.
- P01 contracts: 858 passed in the scenario workstream.
- P21/release integration: the broad run passed 135 tests and exposed a stale
  expected migration list; after updating that expectation, the combined
  repeated-work/workflow/release rerun passed 45 tests, one deselected.
- Web: 37 Node gateway/server tests and 163 Vitest tests passed during
  integration, with additional identity-pagination checks in its workstream.
- TypeScript, package boundaries, lock verification, Ruff and diff whitespace
  checks passed. Final commit validation is recorded in the task receipt.

The isolated OIDC provider test signs real RSA ID tokens and exercises Authlib
through the configured FastAPI middleware: PKCE, state/nonce, issuer/audience,
expiry/signature/email failures, consumed flows, CSRF, logout and revocation.
This is protocol verification, **not acceptance with a deployed customer IdP**.

## Actual local source and persistence checks

The retained local acceptance service used an existing explicitly selected
public-company relationship, with actual bounded OFAC/UN readers. A two-row
batch executed one relationship and retained the second row as its duplicate,
with the same result revision and one logical usage entry. A watch then
completed a manual source check. It was paused after acceptance. Both reopened
after stopping and restarting the API and web server; the pause command response
was checked as well as the subsequent read.

Private receipts are intentionally ignored under
`artifacts/workflow-live/repeated-work-20260922.json` and
`artifacts/workflow-live/watch-20260922.json`. No raw dataset or credential is
part of this commit. No actual source-change event occurred, so a live positive
change/acknowledgement journey is not claimed; its failure/diff rules have
isolated tests. Browser inspection confirmed the public scenario entry and the
explicit disabled-login state. Full authenticated browser acceptance remains
outstanding.

## Remaining delivery work

The P21 bounded execution helper is tested, but production scheduled watch
discovery, signed execution callbacks and the deployed sensor/job are not wired
yet. Manual execution does not establish unattended monitoring. Customer webhook
delivery is also outstanding. The full matrix additionally retains policy
studio, identity resolution, KYB/private documents/ownership, lifecycle/holds,
managed sharing, customer integrations, feedback/support and source/statistical
acceptance work.

Pegasus and Thinker were both observed Ready during this task. The old Pegasus
node blocker has cleared, but this checkpoint has not been deployed to the
cluster. No real customer identity provider is configured locally, and the UI
states that plainly. Customer production release still requires source/privacy,
security, operational recovery and representative-user acceptance; none is
inferred from passing code tests or Ready nodes.

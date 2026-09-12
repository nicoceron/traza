# Durable workflows: implementation and acceptance

September 12, 2026. Continues [the September 11 implementation](IMPLEMENTATION_2026_09_11.md)
and the [complete product plan](FINAL_PRODUCT_PLAN.md). This change implements
its next dependency-ordered workflow layer. It does **not** complete all 116
requirements or all 46 screens, and it is not a cluster deployment.

## Implemented behavior

| Workflow | New working behavior | Boundary |
| --- | --- | --- |
| Find customers | Existing saved SECOP evidence can become an owned opportunity with commercial stages, fit/exclusions, reasons, next action, due date and tasks. Stage transitions are validated; a claimed win needs a customer receipt. | Keyword discovery does not establish fit, current tender eligibility or a market-wide unit price. |
| Find suppliers | Explicit directory selections become a persistent shortlist of up to ten candidates. Identity, capability, operating site, certificate holder/scope/expiry and delivery evidence are separate customer records. | The directory does not establish capacity; receipt text is not issuer authentication or a newly connected certificate source. |
| Compare quotes | Decimal prices compare only for equal currency, quantity, unit, tax, delivery and Incoterm bases within quote validity. Incompatible quotes have no ranking. Selection requires an explicit candidate and reason. | No exchange-rate conversion, product equivalence inference or commercial recommendation is manufactured. |
| Review a relationship | A selected source identity can be retained, checked against the existing real OFAC/UN readers, and reviewed under explicit relationship/activity/jurisdiction/policy scope. Origin, processing, execution, identity, source outcome and human review are independent. | Source-level no-name-candidate is not company clearance. Required checks need reviewed, current evidence and a separate authorized approver. Customer-defined policies are not legally validated policies. |
| Changes and tasks | A changed accepted screening revision resets review, preserves the previous decision and creates a deterministic follow-up task. Retrying the same change does not duplicate the task. Owners must belong to the tenant; closing a task requires a receipt. | Refresh is explicit. This is not scheduled monitoring, portfolio monitoring, notification delivery or batch processing. |
| Market work | The existing reviewed digital-access/AI-use brief can be retained with private scope, notes, tasks, outcome and a durable report. Published percentages retain their separate population, period, geography, source URL and cell. | This is the existing bounded question pack, not arbitrary market analysis, cross-survey totals, demand modelling or scenario sensitivity. |
| Reports | A recorded needs-information/decision outcome can issue a frozen case revision through P18/P03. HTML, PDF, complete input JSON and evidence-reference JSON are retained with hashes and downloadable through current tenant/case authorization. | `ready_for_review` means retained verified artifacts. It is not an independent release approval, regulatory certification or a public share link. |
| Private workspace | One in-memory operator identity survives route navigation. Cases are searchable and paginated; revisions reopen read-only; conflicting edits are rejected; uncertain operations retain reconciliation keys. | This uses existing operator credentials. Customer login, OIDC provisioning, invitations and tenant onboarding remain unimplemented. |

Scoped coverage extends C112, C114–C115, C118–C121, C129 and C131–C132. C117 is
partially implemented as structured certificate evidence entry, without an
independent issuer verifier. C129 is limited to explicit refresh of a saved
relationship. Existing source/retrieval controls remain in effect. S45 and S46
now have durable case/shortlist work; this is not acceptance of every target
interaction in those screen specifications.

## Persistence and implementation boundaries

The new contract is [WORKFLOW_CONTRACT.md](WORKFLOW_CONTRACT.md). Public models
are additive in P01; P05 stores complete workflow revisions, actor-bound
operation receipts and report/revision bindings. Migrations `p05_0005` and
`p05_0006` preserve the existing migration checksums and cases. No frozen R1
schema or generated frozen contract was rewritten.

Every workflow command uses the existing P05 transaction and a savepoint so a
caught command failure cannot leave half a case behind. Expected revisions
prevent lost updates. Each revision verifies its complete content, evidence
hashes and predecessor binding on reads. Replay returns the original revision,
not a newer version. A later note preserves the original decision actor/time.
Source facts are resolved from trusted existing producers by selected IDs;
a browser cannot submit authoritative evidence in the creation request.

The 12 additive API operations cover listing, members, reconciliation,
creation/read/update, history, readiness, report listing/issuance/execution and
screening refresh. Private routes remain absent from the public BFF. Cookies
and shared public credentials never substitute for the caller's private bearer.
Private responses and attachments use `no-store`; downloaded files are hash
checked before the browser offers them. Report access attempts are audited;
the audit does not claim that a client finished receiving every byte.

Report rendering uses a fixed hash-pinned template, exact reconstruction of
content from the retained case, P18's existing fetch-free HTML/PDF renderer,
P03 retention/readback and the existing P05 lifecycle. A two-minute durable
execution lease prevents competing local workers; interrupted requests can
recover. Failed reports stay failed, with an explicit new-attempt action.
P21 dispatches the new template through its existing report execution path.
Private observations are never routed through shared analytical result caches.

## Verification

Unit fixtures remain in isolated test databases; real acceptance uses the
loopback-only local application and actual retained/public source readers.
Distinct pytest temporary roots prevent parallel suites from clearing one
another's temporary SQLite files.

| Check | Result |
| --- | --- |
| P05 + API + web-contract regression | 198 passed, 1 skipped before four additional workflow failure tests |
| Expanded focused P05 workflow tests | 11 passed: commercial transitions, atomicity, tenant scope, revision/replay/conflict, ownership, quotes, report binding, tampering, decision attribution, changed-source tasks and worker leases |
| P18 existing report regression | 46 passed |
| P21 orchestration regression | 108 passed |
| Final API report/ETag plus workflow journeys | 12 passed, including actual isolated SQLite/object-store render and reopening |
| Web production build, TypeScript and Node BFF tests | Passed; 34 Node tests |
| Complete final Vitest run with one worker | 145 passed |
| Package boundaries, Python lint, current OpenAPI/frozen compatibility, whitespace | Passed |

Counts overlap; do not add them into a unique total. An earlier combined pytest
collection collided on existing `conftest` names, and overlapping default
`artifacts/tmp` roots invalidated a test database. Those were rerun with the
existing ASGI integration client, appropriate suite grouping and separate roots.
A later concurrent web run hit local Python producer timeouts under machine
load; the complete one-worker run passed without changing assertions, replacing
source data or raising timeouts. The existing large-bundle build warning remains.

### Actual local journeys

- Browser sign-in, public `RAPPI` directory lookup, explicit RAPPI S.A.S.
  selection, shortlist creation, save/readback, needs-information outcome and
  report generation passed through the actual Node BFF and API.
- A full API restart preserved the case, both historical revisions and all four
  report files with identical hashes. The browser reopened the case and saved
  a third revision; the decision actor/time remained attributable.
- Actual relationship creation and same-key replay passed. The source readers
  returned completed OFAC_SDN and UN_SECURITY_COUNCIL checks with no name
  candidate within their scopes. These were stored as unreviewed source
  outcomes; no approval or clearance was asserted.
- The real retained DANE digital/AI brief became a private market case with
  same-key replay, a needs-information outcome and retained report artifacts.
- HTML/PDF/input JSON/reference JSON passed authenticated download, byte-hash
  and `no-store` checks. Browser-visible report state became verified and
  downloadable. Report PDF pages were rendered and visually inspected.
- No browser responses were intercepted or replaced. Source capability claims,
  successful provider checks and fixture-only failure tests are distinguished.

Receipts, downloaded private reports, screenshots, tokens, source caches and
SQLite databases stay under ignored `artifacts/`. None is a Git deliverable.
The reusable tests and report template are checked in. The isolated local
acceptance records are labelled acceptance work, not customer purchases,
certifications, contracts, generated commercial activity or compliance decisions.

## Remaining plan work and release gates

The next implementation scope still includes scheduled monitoring and portfolios,
itemized batch runs, scenario inputs/sensitivity, additional reviewed market
question packs, evidence document upload/issuer verification, customer login and
tenant administration. Formal business-usefulness measurements and human
accessibility/customer acceptance remain outstanding. New licensed/private
sources need their own rights, adapter and semantic acceptance; these changes
have not fabricated them or provisioned paid providers.

Deployment has not been attempted in this change. The September 11 Pegasus
`NotReady` finding remains the last recorded cluster observation, not a fresh
node-status claim. Image rollout, retained-volume migration, recovery exercises,
load/cost acceptance and live cluster UI/API verification are separate gates.
The implementation is committed and pushed before any deployment work.

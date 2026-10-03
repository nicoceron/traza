# Tenant isolation acceptance checkpoint

This is a bounded R001 / S02 / S37 acceptance slice. It does not close the
all-route tenant-isolation requirement in
[the acceptance matrix](ACCEPTANCE_MATRIX_2026_09_30.md). The earlier middleware
audit at `ec113bb` exercised missing, invalid and revoked credentials across 275
operations; those refusals do not prove separation between two authorized tenants.

## Exact registry scope

The baseline is `883112e7b3f1c7ef67cae83ba6450c79a55c2882`. Its checked-in OpenAPI
has 283 operations declaring `BearerAuth` or `CustomerSession`. The original
OpenAPI SHA-256 is
`a67751ac18760d019067c671b811fd841760a458fd80bfad04737cfac28cf1b4`.
The integrated route registry at `3c99272` adds six `report_retention` operations.
The consumer-brief and review-escalation follow-up adds two operations each,
bringing that inventory to 293. Contract-renewal preview/save adds two more,
bringing that inventory to 295. The published-consumer catalog, preview and save
add three more, reaching 298. Four private relationship read/command routes bring the
combined source inventory to 302. The retained DANE profile catalog, preview and save
add three more, reaching 305. Original audit provenance remains unchanged. The normal
Pegasus OpenAPI export includes all twenty-two additions.

[The inventory](../../apps/api/tests/tenant_isolation_registry.json) lists every
operation in that finite scope. These are classifications of the new scenario
assertions, not claims that every existing test for each family was audited:

| Classification | Operations | Assertion in this slice |
| --- | ---: | --- |
| `resource_refusal` | 112 | A real owning principal succeeds; a different tenant with equivalent roles receives 403/404 for the same existing resource and otherwise valid request. |
| `collection_filtering` | 14 | The owner collection must contain a concrete eligible fixture ID; the other tenant's collection cannot contain that identity or private canaries. |
| `row_unavailable` | 1 | Batch preview returns `CASE_UNAVAILABLE` for the foreign case instead of revealing case details. |
| `setup_only` | 5 | Creation constructs owner records. It is not counted as a foreign-resource refusal. |
| `not_exercised_in_this_slice` | 173 | No new acceptance claim. This includes all six report-retention and four consumer-brief/review-escalation operations, plus the two renewal-review commands, three published-consumer operations, four private relationship routes and three DANE profile operations. Some already have separate family tests; others are shared-source, stateless or privileged-global operations requiring different expected behavior. |

The registry test requires explicit classification when the protected operation
set changes. It also checks that referenced scenario sources still contain each
classified operation. That static check is bookkeeping, not authorization proof.
Cookie logout, counterparty/share capability routes, public BFF routes and signed
internal callbacks are not counted in the 305-operation denominator.

## Real owners and valid commands

The scenarios use the normal P05 SQLite migrations, two real tenant records,
normal API-client issuance and the actual API credential resolver. Both tenant
clients have `workspace_admin` and `reviewer` roles. Tests neither stub
authorization nor insert permissions with SQL. An independent same-tenant actor
reviews extracted values and ownership declarations where the product requires
independent review.

For writes, the foreign request runs before the owning request with the same
body and operation key. Its refusal must be 403/404, with an error envelope and no
private canary; 400/422/503 is not accepted as isolation evidence. The owning
request must then succeed through the same registered route. Read tests first
prove an owner success. Selected owned business tables are snapshotted around
foreign refusals; credential last-use and denial diagnostics are deliberately
outside that comparison. Authentication metadata has its own owner and lifecycle.
Collection checks run while their positive records are eligible: the draft is
listed before discard, the service account before revocation, and the unfinished
batch while it is queued. All fourteen collection assertions bind a real owner
identity; a changed label or state cannot make a leaked identity pass.

The tests reuse existing fixture adapters for external boundaries. Reports render
real P18 HTML/PDF/JSON through the normal P05 report owner, but their object port
is the existing in-memory, hash-checked test store. Document tests use real PDF
extraction plus a loopback ClamAV protocol fixture. They do not prove production
object-store behavior, antivirus detection quality, external source authenticity
or OIDC-provider configuration. No source network fetch, live customer record,
provider account, Docker service or deployed mutation is part of this checkpoint.

## Scenarios

| Test file | Retained records and boundaries |
| --- | --- |
| [Reports](../../apps/api/tests/test_tenant_isolation_reports.py) | Exact old work/report versions after a new head, all four rendered artifact kinds, foreign ETag refusal, redaction preview, derivative identity and operation receipt, shares, holds and workflow operation. A valid report paired with a different case is refused. |
| [Documents](../../apps/api/tests/test_tenant_isolation_documents.py) | Upload, private bytes and page text, correction history, exact correction receipt, independent review, declared ownership revisions, deletion and a genuinely unavailable scan's rescan. |
| [KYB](../../apps/api/tests/test_tenant_isolation_kyb.py) | Submitted request, submission, template history/publish, case lifecycle and submitted-document retention admission/receipt. Submission identity and hash remain bound after retirement. |
| [Private lists](../../apps/api/tests/test_tenant_isolation_lists.py) | Valid mapped import, private entry history/edit, CSV export, operation recovery, retirement and eligible entry-content purge/receipt. |
| [Workspace](../../apps/api/tests/test_tenant_isolation_workspace.py) | Private draft save/discard/receipt, policy draft/publish, evidence-linked feedback, support follow-up, service-account identity/revocation and tenant collections. |
| [Repeated work](../../apps/api/tests/test_tenant_isolation_repeated.py) | Portfolios, safe batch preview, cancel/resume/execute, private-only refresh, watches, signed-scheduler occurrence identity, retained change history/review and collection filtering. |
| [Sessions](../../apps/api/tests/test_tenant_isolation_sessions.py) | The same verified issuer/subject receives distinct normal memberships and sessions in two tenants. Foreign case/report/artifact/operation reads fail; logout revokes only the selected session; membership revocation blocks retained reads and an old command replay. Verified claims are an isolated input fixture, not a provider acceptance claim. |

The BFF seam received a separate read-only review and 44 existing transport tests:
public/Geo routes construct fixed public-reader headers; private routes forward
either the validated bearer or customer-session/CSRF credentials; share and
counterparty cookies have separate allowlists. Closed paths/methods/query rules
and private `no-store` behavior remained intact. That seam review does not prove
the resource-ID authorization of every backend route.

## Validation handoff

The integrated Pegasus run passed eight tests, including the corrected positive
collection assertions and registry check. The two report/session scenarios could
not initialize because native Pango libraries were absent. That run is retained
as `artifacts/completion-20261002/r8-pegasus-tenant.log`; it is not a complete
pass. After installing the documented native prerequisites, rerun the suite on
Pegasus. The four follow-up routes remain explicitly unexercised in this finite
slice even where their separate family tests contain foreign-tenant refusals.
Do not start local Docker or a heavy Mac suite:

```sh
uv run pytest apps/api/tests/test_tenant_isolation_*.py --basetemp artifacts/tmp-tenant-isolation -q
uv run ruff check apps/api/tests/tenant_isolation_support.py apps/api/tests/test_tenant_isolation_*.py
uv run ruff format --check apps/api/tests/tenant_isolation_support.py apps/api/tests/test_tenant_isolation_*.py
uv run python scripts/check_boundaries.py
```

All owned TestClient, loopback scanner and report subprocess fixtures have exited.
The checkpoint changes tests and this acceptance record only. It establishes no
production fix or completed all-route release gate.

## Remaining acceptance work

Use the inventory's exact operation IDs when expanding coverage. Highest-value
remaining private-resource families are investigations and their runs/attachments,
webhook delivery and operation receipts, identity mappings, membership/invitation
administration, case assignment, review queue, usage budgets and operation receipts,
and the scenario/brief/commercial/screening workflow commands. Existing family
tests should be inspected and reused rather than counted from their names alone.

Generic agent/query/report creation and reads also need their actual owner records
and supported execution contract. Shared catalog, organization, geographic and
survey reads are not automatically tenant-private: acceptance must prove intended
shared access without forwarding private credentials or leaking retained private
records. Source operations and generations are privileged global controls; test
current source-specific authorization and actor-bound receipts rather than
inventing a tenant partition for shared source authority. Public share and
counterparty capabilities require their separate exact grant/session boundaries.

The six report-family artifact-retention operations are explicitly classified as
unexercised: `report_retention.reports`, `plan`, `retire`, `operation`, `status`
and `resume`. Other routes added after the current registry require explicit new
inventory entries and actual owning/foreign records. An
authentication-only refusal, invalid-body refusal or route not present in this
baseline must never be silently counted toward R001 completion.

The published-consumer follow-up adds three private POST operations (catalog,
preview, save) to `not_exercised_in_this_slice`. The original inventory source
commit/hash remain unchanged; dedicated family acceptance is separate. The
published-consumer checkpoint contained 296 protected operations, with 164 entries
in that residual category. Adding the two renewal-review commands produces the
298/166 counts. Four private relationship routes bring the combined source inventory
to 302/170. These additions do not claim that the baseline isolation scenario exercised
the new routes. Dedicated family regression evidence remains separate.

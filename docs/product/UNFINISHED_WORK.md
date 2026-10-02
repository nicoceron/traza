# Unfinished work on Home (R003 / S03)

Home's **Ejecuciones pendientes** section reads four existing P05 execution
owners through `GET /v1/unfinished-work`. It does not launch, resume, reconcile or
write an execution, create another queue, or estimate a total.

| Category | Existing owner | Included states | Recorded ownership |
| --- | --- | --- | --- |
| Investigation | `investigation_run` | queued, running | Run creator |
| Batch | `repeat_batch` | queued, running | No single owner recorded; shown as unknown |
| Scheduled watch occurrence | `repeat_scheduled_dispatch` | pending, running | Owner captured at occurrence admission |
| Case report | `reports_report_request` joined to `work_report` | pending, running | Requester |

Generic `agent_agent_run` requests are excluded: the optional synchronous endpoint
has no retained approved-request/case binding or resumable UI owner. Unbound
generic reports and source/administrative jobs are also excluded. A watch's
activity is not the state of an occurrence. Dispatches have creation, due and
terminal times, but no general update timestamp; the UI leaves that unknown.

## Authorization and pagination

The API accepts only `kind`, `limit` (1–50, default 5) and `cursor`; unknown and
repeated parameters fail. The category filter, tenant, current case lifecycle,
quarantine and every batch member's case visibility are applied in SQL before
`LIMIT`. Accessible kinds derive from the current principal's normal permissions:
`investigation:read`, `case:read`, and additionally `report:read` for case reports.
Each selected row is then read through its normal repository owner in the same
read transaction. Hash checks and current case access remain with those owners.

Pages order by immutable creation time descending, then category and identity.
The first page captures per-table rowid high-water bounds (including the report
binding table) and an upper creation cutoff. The cursor binds those bounds, the
last ordering key, tenant, actor, selected filter and effective readable kinds.
It expires after 60 minutes. Later/backdated/same-timestamp inserts cannot enter
subsequent pages. Status and authorization remain live: completed or newly hidden
rows can disappear, so this is not an execution-state snapshot, total count, or
promise that a later page is full. Restart from the first page to include new work.

## Exact destinations

- Investigation links reuse the normal investigation/run owner and retained plan
  version/hash validation.
- `/work?tab=batches&tenant=…&batch=…` opens the exact current batch and its normal
  per-row state/controls, regardless of whether it remains in the Home feed.
- `/work?tab=watches&tenant=…&watch=…&dispatch=…` opens the exact tenant/watch/
  occurrence through `GET /v1/watches/{watch_id}/occurrences/{dispatch_id}`. Its
  state, due time, captured owner, attempts, terminal time and configuration
  compatibility are shown separately from the current watch editor. Current watch
  actions do not resume the selected historical occurrence. Reload rechecks both.
- `/cases/{case_id}?tenant=…&report=…` calls the exact private report getter
  `GET /v1/workflows/{case_id}/reports/{report_id}` and reads the bound retained
  WorkRevision, verifying its hash. It opens that revision as historical, even if
  the case has a newer head or the report has finished. No recent-list prefix or
  current-head fallback is used. Existing report execution/download owners remain
  responsible for any later user command. Opening a row alone performs no writes.

Malformed or mismatched tenant selections do not mount private destination
readers. Components remount for actor, tenant, token, expiry, permissions and
selection changes; Home responses also carry their filter/cursor/refresh identity
so late results cannot replace a newer page. Errors hide the affected view rather
than converting it to an empty result. This is separate from global invalidation
of unrelated already-read operator-mode sections.

## Verification and boundary

Real SQLite tests cover all four owners, restart/read-only behavior, SQL ordering,
filtering before pagination, a restricted last member of a batch, same-time and
backdated insertion, completion between pages, changed permission/cursor scopes,
terminal occurrence binding, retained report revision after a new head, and
current case restriction. Actual middleware tests cover tenant isolation, exact
report lookup and closed query/private cache rules. Client/BFF tests cover
cross-scope responses, late session completion, exact report readback, malformed
addresses and read-only private routes.

Isolated browser acceptance used the actual built app, BFF, FastAPI and P05 with
six synthetic test executions. Keyboard paging reached the older run; filtering,
exact batch selection and report revision 2 after case head 3 were verified. A
watch changed from queued to cancelled after listing; its exact link and reload /
reauthentication still showed that occurrence, separately from the paused watch.
A mismatched tenant address issued zero owner reads. Revoking the disposable
operator token and refreshing hid the new feed's rows. Desktop was measured at
966×768; mobile was 375×812 with document width 375. The existing Home queue/change
sections hit this fixture's deliberate four-request concurrency ceiling; the
same full requests succeeded sequentially through API and BFF. Their broad
acceptance is not claimed here.

Secret-free receipts/screenshots and reproduction scripts are retained under
ignored `artifacts/unfinished-work-20261002/browser/`. Temporary SQLite state,
credentials and certificates were removed; both local servers and the test tab
were closed and the viewport override cleared. No live/customer records, source
fetches, worker runs, OIDC acceptance, external delivery or deployment were part
of this proof. Customer-session first-run/returning acceptance remains separate.

# Persisted investigations on Home

Home now also has a separate [four-owner unfinished-work overview](UNFINISHED_WORK.md).
The saved-investigation section below retains its distinct purpose, including
unexecuted and terminal plans; it is not used as a substitute for that overview.

R003/S03 now includes an independent **Investigaciones guardadas** section. It
uses the existing authorized `GET /v1/investigations?limit=5` list and its opaque
cursor. Ordering is investigation creation time, with each investigation's latest
persisted run summary. This is a bounded saved-work page, not a global queue of
all unfinished runs or a total count. A plan without a run says **Plan sin
ejecutar**. Loading, access/service failure, an empty first page and an empty later
page have separate states. No sample investigations are inserted.

The first-case guide only describes an empty case/draft library. It does not hide
investigations, review failures or other independent Home sections. Investigation
rows link to the existing opaque investigation/run address; no question, token or
private evidence is placed in the URL. Opening a run rechecks current tenant access,
its investigation identity and the exact retained approved plan hash. Existing
P05-backed resume, foreground execute and cancel controls remain the execution
owners; Home does not launch work or infer that every unfinished run is resumable.

Home remounts on actor, tenant, token or customer-session expiry changes. Page
results are bound to their cursor and refresh attempt, so an older completion
cannot replace a newer page. Investigation destination queries use a fresh opaque
namespace for each mounted session and address, never the credential as a query
key. Unmount cancels/removes that namespace and late callbacks cannot navigate,
refetch or clear another session's pending marker. Current authorization failures
hide retained plan/evidence immediately. Retrying access remounts into an empty
namespace and waits for fresh reads before showing private content.

The existing marker still stores only key, digest and action in session storage.
Permission denial after an uncertain command cannot establish that no mutation
committed, so it retains the original marker. An old completion only removes the
exact marker it owns; the UI no longer offers to discard an unverified operation.

## Isolated acceptance, October 2

The actual built web app and Node private gateway were exercised against the
actual FastAPI/P05 owners, isolated SQLite state and deterministic external-reader
fixtures. Six approved investigations covered unexecuted, queued, failed,
succeeded and cancelled states with no cases/drafts. Keyboard pagination reached
the sixth item; Home opened the exact cancelled run, existing resume and execute
controls retained two observations, and reload reopened the same run. A child
403 removed plan/evidence; access retry held behind deferred fresh parent reads
showed neither cached plan nor evidence. Actor revocation cleared Home rows;
signout and a second tenant showed a genuine empty list, and the old direct run
address returned unavailable under that tenant. The Home section measured
375-pixel viewport and document width and was visually inspected.

Secret-free reproduction inputs and screenshots are under the ignored
`artifacts/completion-20261002/home-runs-ui/` directory. Browser proof used operator
access to disposable local state. It does not establish customer OIDC acceptance,
live scheduled execution or delivery, or a global unfinished-run feed. The old
mobile drawer's Inicio link closed without navigating during this fixture run;
that independent AppShell issue was reported separately and is not changed here.

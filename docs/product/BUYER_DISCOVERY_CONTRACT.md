# Executable public-buyer slice: buyer-discovery/1

This contract implements part of [the final product plan](FINAL_PRODUCT_PLAN.md),
not the whole roadmap. DTOs: `cpdi_contracts.opportunities`. R1 remains frozen.

## HTTP and permissions

| Route | Input | Output / permissions |
| --- | --- | --- |
| GET /v1/buyer-preview | stage, literal term, year | Dated national preview, up to 10 rows, entity:read, capability-gated, no proof or export |
| GET /v1/buyer-discovery | stage, literal term (3–80), year 2022 through current Bogotá year, optional reviewed department, limit 1–50, buyer channel, order, window_start, page and revision | BuyerResult; entity:read; allowlisted public BFF; only `public_institutions` is answerable |
| POST /v1/cases/from-opportunity | Server snapshot ID, 1–10 observation IDs, title, offering kind, private commercial context/specification/note; Idempotency-Key | OpportunityCaseEvidence; tenant case:create, case:read and case:write; caller credential only |
| GET /v1/cases/{case_id}/opportunity | Case ID | Original immutable source snapshot and intent; case:read; respects quarantine |
| GET /v1/case-operations/{operation_key}?request_sha256=… | Original key and canonical request hash | Private reconciliation after uncertain write; matching tenant/request, no fresh source request |

All query lists are closed and reject duplicates. No arbitrary SQL, URLs,
financial aggregation, or caller-supplied evidence body is accepted. A public
search phrase is disclosed as going to the source; private customer requirements
are separate fields and never enter the shared cache/query. Private credentials
are memory-only and refused on non-loopback cleartext HTTP.

## Independent source contracts

| Stage | Source | Grain/date/filter | Geography |
| --- | --- | --- | --- |
| plans | SECOP PAA acquisitions `9sue-ezhx` | Socrata :id row; literal identificador_unico; annio | National only: no department column in this projection |
| processes | SECOP II processes `p6dx-8zbt` | Socrata :id row; id_del_proceso; first-publication year | Buyer registration department; not execution location |
| contracts | SECOP II electronic contracts `jbjy-vk9h` | Socrata :id row; id_contrato; signature year | Buyer registration department; not delivery location |

The source metadata and exact field types were inspected on 2026-09-11. Runtime
must independently bracket each bounded query with metadata reads and fail on
used-schema or revision change. This reduces inconsistent-read risk; it is not a
claim of database-level snapshot isolation from Socrata. :id is distinct from a
business record ID, and duplicate business IDs do not establish duplicate rows.
Portfolio/process bridges remain review-only or rejected as previously declared.

Projection selects buyer name/identifier, description, classification, original
status/date, source record locator and approved HTTPS source link. It excludes
supplier identifiers/names, contact fields and money. Public description text is
source-authored and may itself mention people; it is not warranted PII-free or
independently verified. It is displayed as a source observation, escaped, with
purpose/rights controls still applicable. It never becomes a personal dossier.

Use one chosen stage and explicit submit, at most 50 results plus one overflow
sentinel and 2 MiB per response. A single process holds the shared fill lock
while up to four independent searches use separate work directories. Identical
in-flight searches share a task. The buyer reader shares a connection pool and
limits each source host to two concurrent HTTP requests and two starts per
second, with burst size one. The 45-second search deadline includes admission
to the fill lock (up to 22 seconds), source reads (up to 41 seconds each),
retries and evidence checks. Every fresh search still fetches its own metadata
before and after its own projection.

The browser sends `Prefer: respond-async` for live discovery. The Node gateway
admits two queued searches at once and keeps at most 768 pending tickets in
memory. HTTP 202 includes a one-use ticket, count ahead and poll delay of 1–45
seconds. Follow-up requests repeat the exact scope with `X-Traza-Queue`.
A ticket expires after 150 seconds without polling or 75 minutes in total.
A host change or restart can lose a pending ticket. Cancellation releases the
waiting place. It cannot recall a request already sent to the publisher.
After a source timeout the browser waits 65 seconds and retries once. Each
admitted attempt has its own source deadline. Neither waiting nor polling
supplies a cached result. The standard six-hour reuse rule continues to
apply after admission.

## National preview

The lightweight form offers a separate search over a dated copy of five
fields for the current and previous Bogotá calendar years. Only a live
submission sends a phrase to the publisher. Each stage and year uses the
same date basis as discovery. Refresh checks the licence, metadata revision,
selected schema, stable truth header, page digests, row identity, count and
file integrity. An unchanged revision, truth header and count can be
revalidated locally. The displayed timestamp denotes verification time.
The reader rejects missing or invalid generations and those older than 48 hours.

A case-sensitive trigram index of uppercase description text produces up to
4,096 candidates. The reader checks the exact uppercase substring in the
first 12,000 characters, requires a buyer and record locator, and returns up
to ten matches in source row order. Empty previews are inconclusive. There
is no date ranking, departmental filter, total, eligibility decision,
CSV or case evidence on this path. Request live discovery for those supported
operations. Preview responses are never stored as search results. The
application rechecks authorization on every request and the capability
before and after the read. The preview has its own 1,200 per minute visitor
budget and a separate pool of eight requests, with up to 768 waiting.
Both search routes disable HTTP and Worker response caching.
Returned count is not a population count. A literal hit is not product equivalence,
a plan is not a purchase, and a process/contract is not necessarily actionable.
Unknowns stay unknown; no amount or open-tender metric is derived by this slice.

## Date filters, continuation and export

With no order specified the legacy source row order is preserved. Processes and
contracts accept `order=recent` for descending first publication or signature
date and `order=upcoming` with an explicit `window_start=YYYY-MM-DD`. That second
mode sorts by response or end date ascending, from midnight on the selected day
through the next 89 calendar days. The year still applies to the original
publication or signature. A deadline earlier today can appear. Plans only
have source text for expected months. They use the original order.

Every sort ends in `:id ASC`. Omit page and revision for page one. Subsequent
pages 2–10 require its `source_revision`, identical filters and page size and
a valid first page with overflow. A source change requires a fresh search.
Each page has its own evidence hash. The UI requests 20 rows and an overflow
indicator, preserves per-page choices in memory and allows 1–10 selections from
one page per case. CSV export verifies the retained hashes and includes public
observations from that page, its source, time, revision and attribution. An
empty selection exports the current page. Optional extension fields are omitted
when absent to preserve historical hashes.

## Retention and reproducibility

P07 owns HTTP policy, P03 owns public evidence objects, P05 owns disposable cache
accounting and private case state. Public lookup has six-hour reuse, no stale
fallback and no shared daily request quota. A failed lookup has a 60-second
same-key cooldown. Each new fill requires its 16 MiB reservation plus 2 GiB
free on the evidence and scratch filesystems. A rolling 24-hour ledger records
attempts for operations. Neither successful nor failed reads reduce a daily
allowance. Temporary working directories are deleted. Public snapshots remain
resolvable independently of cache TTL on the current host. Host replacement
discards this cache. Saved cases retain their own evidence.

The snapshot hashes normalized projected rows, scope, source revision, used
schema, query and observation time. Hashes detect alteration; they do not certify
the publisher's assertions. Saving resolves the snapshot server-side and copies
the bounded immutable snapshot with private intent into P05, at most 1 MiB per
case evidence object. This small copy makes private case reopening independent
of public cache retention, recent-note pagination and future upstream changes.
It is not a general permission to store bulk source rows in application SQLite.

Save, source subjects, immutable note/evidence binding, and audit event commit
together. Same key/content replays without a new source request or duplicate
case; changed content conflicts. Stored evidence includes the original case
version. A source observation is not promoted to canonical company identity.

Across reload, only operation ID, request digest and known case ID may be kept in
session storage. No credential, private text or original request is persisted
there. The authorized operation reader can reconcile a successful write. A 404
does not prove a delayed POST cannot still finish; it must not trigger a new key.

## Buyer intent and answerability

The intake requires an explicit channel: public institutions, private businesses
or households. Only public institutions can execute this SECOP reader. Browser
and API both reject the other two channels before source access, with
`BUYER_CHANNEL_UNSUPPORTED`; an unavailable channel is never converted into a
public purchasing result. Omitting `buyer_channel` in an older API call retains
its original public-only meaning. Duplicate channel parameters are rejected.
Instead of an error alone, the browser shows the channel's answer from
`GET /v1/market-answerability` ([market answerability](MARKET_QUESTION_ANSWERABILITY.md)).
Households are routed to the exact published-consumer families. Private
businesses get an explicit "not answerable with current sources" answer with
context routes.

Private `commercial_context` uses `buyer-intent/1`. It records `buyer_channel`
and a separate `buyer_industry`, either `{ "status": "unknown" }` or an explicit
customer declaration with `status`, `scheme`, `version` and `code`. The supported
declaration shapes are CIIU/ISIC, a bounded published-version label and a
four-digit class code. Shape validation does **not** verify the code exists,
classify a buyer or prove industry membership. No product-to-industry mapping is
guessed. SECOP does not filter by this field. The browser resolves the
declaration locally against the reviewed CIIU Rev. 4 A.C. 2022 crosswalk. Only a
reviewed relation selects a sector pack, as context. UNSPSC segments appear
only as pending suggestions that are never applied to the query. The UI and
report state those limits.

Offering kind remains independent. Industry, specification and notes travel
only in the private save; they never enter the public URL, source query or shared
snapshot. Editing channel or industry invalidates the pending result just like
other intake edits. The private save binds the submitted context to the original
snapshot/selection with its request and evidence hashes. New opportunity
qualification starts with that saved context, offering and specification; the
server rejects a different initial context or offering. Subsequent private
versions, retained evidence and reports preserve the distinction. A procurement
workflow cannot relabel its buyer channel as private business or household.

`buyer-discovery/1` snapshots remain unchanged. Older intent and workflow records
omit absent context during serialization, preserving their hashes and replay
receipts; the UI describes missing historical industry as unrecorded. The
October 2 regression checks cover legacy hashes, unknown/declared industry,
unsupported-channel zero-acquisition, save/replay/restart/tenant denial,
qualification binding and report records. They do not establish reviewed
classification coverage, real customer acceptance or a production deployment.

## Acceptance required

Real-source fetch/reuse/resolve for all three stages; schema/revision drift,
truncation, malformed/unsafe source data and concurrent-fill tests; private
atomic persistence, retry/conflict, tenant denial, quarantine, hash tamper,
operation reconciliation and process restart tests; browser empty/error/result
states; immutable R1 contract compatibility. A source JSON receipt is not a
completed reviewed PDF report, supplier qualification or production approval.

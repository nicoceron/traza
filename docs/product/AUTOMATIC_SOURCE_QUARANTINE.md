# Automatic source quarantine

This bounded C128/R071 implementation covers automatic detection in the SECOP
buyer-discovery adapter and an explicit operator probe of the Supersociedades
directory schema. It does not claim general drift detection for every source or
infer changed meaning from dates, row counts or source availability.

## Detection and ownership

The existing P22 buyer producer validates the declared columns of its three
code-reviewed SECOP projections before and after acquisition. Only its typed
`BUYER_SCHEMA_CHANGED` result, obtained from verified HTTP 200 JSON metadata for
the expected dataset, produces an incident. Transport failures, access pages,
invalid customer inputs, changing publication revisions, row limits and generic
validation errors do not trigger this transition. P09 remains the schema owner.

P22 binds each observation to the exact dataset, adapter version, expected schema,
observed schema and response digest. The capability is code-owned
`buyer_discovery`; publisher content cannot nominate another capability. No
query text, names, tenant context, metadata body or source row is recorded in the
incident. P05 persists immutable, hash-verified incidents and observations in the
application database under the registered local `source-monitor` service.
Customer routes cannot record incidents. Each serving check verifies resolution
content and its linked privileged restore decision before excluding any incident;
a malformed resolution cannot silently reopen service. Repeated observations of an unresolved
failure share one incident; replay of a producer observation is idempotent.

The serving gate combines unresolved incidents with existing operator decisions
and meaning reviews. A failure closes only buyer discovery. Existing case and
report artifacts remain readable and unchanged. Reads check this gate at entry
and again before accepting a successful result, so an incident detected by a
concurrent request cannot be hidden by an earlier cache hit. Failure to persist
the incident still fails the detecting request; it never turns drift into a
successful or stale response.

## Explicit restoration

The existing `source:operate` restore action remains the only way to reopen the
capability. The server snapshots unresolved incident identities, revalidates
their exact source schemas through bounded P07 metadata requests, then commits
the decision and resolutions atomically. The commit checks that the same incident
set remains current and that each proof matches its dataset, adapter version and
expected schema. A concurrent incident, stale proof, continuing schema mismatch,
transport failure or rejected meaning contract prevents restoration. Revalidation
never serves data, alters an accepted index, or automatically restores service.
Existing manual withdrawal remains effective until an explicit allowed restore.

A restore probe has a 45-second deadline, at most three declared dataset metadata
reads and a two-MiB response bound per source, under the normal host retry policy.
It uses the buyer cache's normal daily-attempt, cooldown and storage-reservation
admission; metadata probes are not presented as successful data refreshes. The
proof expires after five minutes and must retain the deployed adapter version and
expected schema. An adapter version or reviewed schema change needs a separately
reviewed recovery path rather than accepting an old incident against new meaning.

Resolution records retain the privileged actor, human rationale, decision hash
and probe evidence. Old incidents and evidence are never deleted. A later
recurrence after restoration creates a new incident rather than reopening an old
immutable record or being hidden by historical deduplication. Verification is
bounded to 20 active incidents and 1,000 historical resolutions. Exceeding those
bounds fails closed and requires an explicit reviewed archival/checkpoint design;
this release never silently discards old incidents or skips their verification.

## Acceptance boundary

Tests must cover real producer detection using isolated transport fixtures,
correct dataset binding, transport/schema distinction, duplicate and replay
observations, concurrent incidents during restore, restart persistence, denied
customer mutation, explicit privileged restore, tampered rows/proofs, an
in-flight result blocked at return, unaffected capabilities and immutable old
case/report bytes. No live source operation is authorized by these tests.

Other producers, geo layers and field-meaning changes retain their existing
fail-closed read checks and manual operations. Extending automatic detection
requires a separately reviewed typed trigger and corresponding source proof.

## Manual Supersociedades directory probe

In **Operación de fuentes → Directorio empresarial**, a current `source:operate`
principal can start a fixed metadata check of `www.datos.gov.co:6cat-2gcs` using
the deployed `supersoc-company-directory/1` adapter. The closed command accepts
no source, URL, headers, schema, observations, paths or executable code. These
normal private API/BFF endpoints are available:

- `POST /v1/source-operations/company-directory/schema-probes` with `{}` and an
  idempotency key admits a new manual check or replays that key's original receipt.
- `GET /v1/source-operations/company-directory/schema-probes/{key}` reads that
  exact actor/tenant-bound receipt under current authorization.
- `POST /v1/source-operations/company-directory/schema-probes/{key}/reconcile`
  with `{}` and the same key closes an expired admitted attempt as interrupted;
  it never makes another source request.

P05 migration `p05_0034` preserves every previous SECOP incident, observation,
resolution, payload/hash, relationship and observation sequence. It extends the
capability CHECK only to the code-bound directory variant, and adds immutable
probe admissions and immutable terminal results. An admission binds the actor,
tenant, key, source, adapter, expected schema hash and optional restore-incident
snapshot before I/O. Replay never admits another fetch, including after restart
or an interrupted worker. An explicit new key is required for another attempt.
The original requester is reauthorized after I/O before the receipt is returned.
A detected system incident still closes serving if that requester was revoked.
If reconciliation already retained an interrupted result, a late verified drift
observation still records its incident without rewriting that result. The exact
observation is idempotent, including after a human restoration.

The platform admits one active directory metadata probe at a time, at least 60
seconds apart, and no more than 20 in one hour. Each attempt makes one P07 GET,
without redirects or retries, to the code's exact metadata URL, with a 2,000,000
byte response cap, a 45-second deadline and a 60-second lease. At 1,000 retained
admissions the probe refuses new work pending a reviewed checkpoint/retention
design; no receipt is silently deleted. Missing monitor configuration refuses
before admission or fetch. Raw metadata and provider text are never retained.

Only exact HTTP 200 expected JSON, a matching final URL and body digest, the
expected dataset identity, and P09's typed `DIRECTORY_SCHEMA_DRIFT` can produce
the directory incident. Partial responses, redirects, warnings, transport,
identity, license and missing-revision failures produce failed probe receipts,
not invented schema drift. The schema check itself does not establish rights or
semantic approval. A verified probe never restores service, changes an accepted
generation or publishes the staging buffer. The ordinary privileged restore
command takes a fresh probe bound to the current incident snapshot and commits
its decision and resolutions only after current authorization, meaning gates,
decision-version and incident CAS checks. Directory reads check the gate both
before and after local lookup. Original case/report evidence remains immutable.

The directory refresh CronJob remains deliberately secretless and continues to
write its existing local success/failure status only. It does **not** call these
routes or automatically persist P05 incidents. Automatic refresh-to-incident
integration, RUES drift detection, new-source onboarding, changed field meaning
and production scheduling acceptance remain open; this manual probe does not
claim any of them. The tests use isolated real SQLite state and bounded transport
fixtures, without production records or live publisher requests.

The isolated browser check on 2026-10-02 used the built web app, actual private
BFF and TLS API, real P04/P05 databases, and fixture metadata only. It exercised
drift quarantine, same-key transport replay, a committed healthy result hidden
by a lost response, reload/reconnect/recovery, and cooldown refusal before fetch.
Two admitted operations produced exactly two fixture metadata requests; recovery
made none. A healthy result left the directory quarantined. The observed desktop
viewport was 1488×1038; the mobile viewport and document width were both 375
pixels. The fixture clock advanced 70 seconds between admissions. Disposable
databases, credentials and servers were removed after validation. Secret-free
receipts and screenshots are retained locally under
`artifacts/directory-schema-probe-20261002/browser/`; this is isolated acceptance
evidence, not live provider or deployment evidence.

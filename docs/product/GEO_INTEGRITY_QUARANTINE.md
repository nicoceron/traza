# Automatic retained geographic integrity quarantine

This bounded extension of R070/R071 and C128 records a durable incident when the
existing P14 reader positively computes a different SHA-256 for a stable, same-size
regular retained
`features.parquet` or `tiles.mbtiles` file than the exact validated manifest binds.
P14 emits typed evidence; P22 records it through the existing P05 `source-monitor`.
Only that manifest's code-owned geographic capability is quarantined. This does
not infer upstream schema or field-meaning drift.

Missing files, permission errors, symlinks, malformed manifests, retired specs,
unknown layers, query timeouts and network failures still fail their ordinary
read checks. They do not become cryptographic mismatch incidents. A file changing
while it is hashed is also an unstable read, not a positively bound observation.
The existing R5 manifest/file-identity cache remains in place, with no permission
or serving-state decision cached.

Incident evidence binds the layer, revision, specification and manifest hashes,
the closed artifact filename, expected/observed artifact hashes and the manifest-bound byte count.
The opened descriptor and canonical path must keep device, inode, size, mtime and
ctime unchanged. P14 rechecks those identities and the exact parsed manifest
inside the existing P05 writer before recording the observation.
Callers supply canonical retained/build paths. Test fixture owners resolve a
platform temporary-root alias before building; readers never normalize a
symlinked revision or artifact into an apparently valid retained path.
It records no customer input, source rows, tenant context or arbitrary path.
Identical unresolved mismatches share one incident; repeated detections remain
bounded and idempotent. A later recurrence after an explicit restore creates a
new incident. Persistence failure never makes the detecting read successful.
Catalog detection must persist before classifying the layer unavailable; other
healthy layers remain usable. A concurrent incident is checked at the existing
read and capture acceptance boundaries.

Restoration uses the existing privileged action and exact incident snapshot.
The server freshly hashes each incident's exact retained revision and verifies
its unchanged manifest/specification, then verifies the current accepted revision.
The proof path uses a 45-second deadline and one concurrent hash job per service;
it bypasses the normal successful-integrity cache. The final decision writer
rechecks manifest, artifact and current-pointer identities before accepting it.
A missing/pruned historical revision or continuing mismatch refuses restoration;
this slice does not repair or replace files. A separately reviewed data-recovery
procedure is needed when the original bytes are unavailable. No healthy read or
refresh automatically resolves an incident. The normal meaning gate, current
authorization, decision CAS and incident CAS remain required.

The additive P05 migration preserves all existing SECOP/directory incident,
observation and resolution bytes, hashes, relationships, triggers and observation
sequence. It expands the closed capability set for this typed producer and increases the
bounded resolution envelope from 16 KiB to 64 KiB. Geo proof sources allow up to
20 distinct incident revisions plus one separately verified current head; older
buyer/directory proofs retain their three-source limit. Device, inode, byte-count
and timestamp integers have finite wire bounds. This matches the admitted
20-incident ceiling without leaving repaired historical revisions unrestorable.
No retained manifest, layer specification or previous case/report artifact changes.

Acceptance must exercise actual P14 reads and real P05 state: exact digest
mismatch, warm-cache tampering, catalog isolation, denied authority, duplicate
observation, restart, concurrent incident, persistence failure, absent/unreadable
files without incidents, unchanged legacy receipts, explicit exact restore,
restore recheck races and immutable old evidence. Fixture corruption stays in
isolated temporary retained stores. No production data mutation is authorized.

Upstream ArcGIS schema/meaning monitoring remains separate: the current refresh
Job mounts only its geographic root, without app state or credentials. Connecting
that producer to incident persistence needs a reviewed authority boundary and
typed required-schema classification; generic refresh error strings are insufficient.

## Local verification, 2026-10-02

The final combined geographic/source-incident/API/migration regression run passed
92 tests. Its real P14/P05 threat cases prove that replacing the manifest before
hashing cannot bind a false incident. The populated 0036→0037 upgrade preserves prior SECOP and directory
receipts, every prior row, immutable triggers, foreign keys and the SQLite
observation sequence; injected rebuild failure rolls back the entire migration.
All four current migration inventories include 0037, while exact historical
upgrade fixtures retain their original bounds. The closed client transport and
incident tests passed 42 tests, with TypeScript checking, a production web build,
Ruff and package-boundary checks. The 16 specification-hash golden remains unchanged.

Actual isolated Chrome acceptance used three synthetic layers through the real
P14 reader, P05 state, API, production BFF and built client. Manual primary
quarantine produced its retained decision receipt; a later map request cleared
old totals/charts and the reviewed Save action, disabled export/capture, and
listed the blocked layer in the catalog. Construction analysis still worked.
Manual restore verified the retained revision. Hazard-only quarantine preserved
census totals with an explicit unavailable exposure, never a zero-risk result.

A same-size corruption of the isolated retained Parquet file then produced one
automatic incident, one observation and one resolution. The operator UI showed
the exact revision/file and expected/observed hashes. Restore was refused while
the file was corrupt; recovering original bytes did not itself unblock serving.
An explicit privileged restore with freshly verified exact revisions succeeded,
and the ordinary map again showed the expected 200 synthetic persons.

Receipts, request traces without credentials, DOM snapshots and screenshots are
retained in `artifacts/geo-integrity-browser/acceptance.json` and its hashed
artifact set. Both browser tabs and fixture servers were closed; the disposable
database, credentials and TLS material were removed. No live decision, refresh,
source call or production-data modification occurred. These are local acceptance
results, not deployed or continuous-monitoring acceptance.

Independent review identified the former three-source restore limit as too small
for the admitted Geo incident set. The correction includes actual four-revision
and twenty-revision incident/repair/restore tests, each with a different healthy
current head. Historical test recovery copies are explicit: normal publication
still retains only two revisions. A separate maximum-field-size contract test
binds twenty affected revisions and the twenty-first current proof within the
64 KiB resolution ceiling; it uses the longest declared capability, maximum
incident IDs, digest widths, timestamps and bounded filesystem integers. That
maximum-field envelope is 32,367 bytes. Independent review reran 27 threat,
restoration, contract-bound and populated-migration tests and found no remaining
material blocker within this bounded producer/authority/restore scope.

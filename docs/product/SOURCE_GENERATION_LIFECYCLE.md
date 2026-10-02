# Retained Supersociedades directory generations

This implements the existing `supersoc-company-directory/1` projection over the
code-bound `www.datos.gov.co:6cat-2gcs` publication. It does not register another
provider, execute metadata URLs, approve financial metrics, merge identities,
change RUES, or confer legal clearance. The explicit directory meaning contract
is derived from the reviewed adapter and appears in the ordinary meaning-review
studio. A current source steward must approve its exact hash before publication.
The fixed metadata reuse gate remains `CC_40_BY_SA`.

## Authority and data ownership

P04 migration `p04_0003` owns immutable `source_generation` candidates,
`source_generation_head` (version, current, previous), and immutable
`source_generation_promotion` receipts. Pointer CAS and receipt insertion share
one catalog transaction and a repository savepoint. A caught failure cannot leave
a receipt without its pointer change. Every command binds tenant, actor,
idempotency key, exact candidate/hash, reviewed head/version, action, preview
hash, reason and the current P05 authority hash. Replaying the same key returns
the original receipt; a different actor or request fails. Rollback selects only
the exact previous generation and creates another version/receipt.

The shared files live only at
`/srv/cpdi/state/company-directory/generations/<artifact_sha256>.sqlite`.
They are coherent SQLite backup copies, switched to DELETE journal mode, checked
by the actual reader, hashed, fsynced, chmod 0400 and installed without overwrite.
All existing path components must be canonical and free of symlinks. The original
publication manifest, observations, serving rows and search entries are checked;
every retained observation is reprojected by the fixed adapter before promotion.
Retained `-wal`, `-shm` or `-journal` sidecars always refuse verification, even
when the main file hash still matches. Accepted reads verify before and after
their transaction and use SQLite's documented [immutable URI mode](https://www.sqlite.org/uri.html)
so concurrent sidecar bytes cannot participate in the result. The mutable source
buffer retains ordinary SQLite locking/journal behavior and may be copied from WAL.
Candidate contracts bind exact reader and adapter code hashes, meaning hash,
source revision, reuse declaration, manifest hash and independent artifact hash.
Hashes prove integrity, not publisher authenticity or semantic/legal approval.

Staging is bounded to 100 MB per file, a 30-second coherent-copy deadline, 100
retained files and 1 GB total retained files. Existing identical bytes are reused.
There is no automatic garbage collection. Capacity exhaustion refuses staging;
accepted, previous and historical files are never deleted to make room. A failed
catalog registration can leave a safe unreferenced immutable copy, which remains
inside the same retention cap and requires separately reviewed maintenance.

P05 `p05_0033` adds only an immutable, idempotent audit projection keyed by the
catalog receipt hash. Promotion holds a P05 write transaction while checking
current permission, directory serving state and the exact current meaning approval
and while committing the P04 transaction. This fences concurrent revocation and
review changes during that decision window. **There is no transaction spanning
the two databases.** P04 is authoritative; a later P05 audit failure returns
`pending_reconciliation`, or an uncertain transport response. Same-key receipt
recovery repairs the P05 projection without promoting again. Current authorization
is required for receipt access and projection. Recovery retains the original actor.

## Operator journey

1. Run the existing bounded fixed-source acquisition job when a new publication
   is needed: `python -m ops.runtime.company_directory refresh --root /srv/cpdi/state/company-directory`.
   Its complete result is the retained `directory.sqlite` buffer. This command
   never changes an adopted catalog pointer.
2. In **Operación de fuentes**, open **Directorio empresarial** and prepare a copy
   of the retained file. This private API action has an empty closed body; it
   accepts no source URL, executable code or filesystem path, and performs no
   provider request. It changes neither serving nor the accepted pointer.
   The required idempotency key binds this copy intent to its original actor and
   candidate in immutable `source_generation_stage`. Candidate registration and
   this receipt commit in one P04 transaction. The same key replays that candidate
   after restart or a later buffer refresh, without recopying; a new explicit key
   is required to stage newer bytes. Current authorization is checked on replay.
3. Review/approve the exact `supersoc-company-directory/1` meaning contract in
   **Revisión de significado**. An absent, stale or rejected approval blocks
   preview/publication. A quarantine or withdrawal also blocks new promotion.
4. Review the candidate count, observation cutoff, immutable hashes and current
   catalog version, enter a reason, and confirm publication. The server repeats
   file, contract and authority validation and exact CAS at execution time.
5. For an uncertain result, **Recuperar publicación** reads the actor-bound receipt
   and repairs its audit. **Reintentar la misma operación** explicitly resends the
   stored command with its original key; it never allocates a new intent. The UI
   keeps recovery state across reload, scopes it by tenant/actor, and discards
   stale session/selection replies. Only an explicit pre-admission rejection plus
   an authorized absent-receipt response clears an unsuccessful marker.
6. **Revisar reversión** offers only the catalog's exact previous generation. It
   must still pass today's code, rights and meaning contract. This is data-pointer
   rollback, not an application-image or database downgrade.

Before first adoption, the existing mutable directory remains compatible. After
adoption, every normal runtime read resolves and verifies the catalog-selected
immutable file; missing bytes, incompatible code or corrupt hashes fail closed.
There is no fallback to the historical buffer. Existing RUES behavior is separate.

The [explicit directory schema probe](AUTOMATIC_SOURCE_QUARANTINE.md#manual-supersociedades-directory-probe)
can quarantine this capability after a verified metadata schema mismatch. A
healthy probe does not publish a generation or reopen serving. The secretless
refresh worker retains its existing failure-status boundary; it has no P05 or
callback credentials and does not automatically submit these incidents.
The operations index then derives the served Supersociedades evidence from that
accepted generation, not a newer staging job's status file.

## Private API

- `GET /v1/source-generations?before=<generation-id>&limit=1..50`
- `POST /v1/source-generations/stage-retained` with `{}` and Idempotency-Key
- `GET /v1/source-generations/{id}/preview?action=promote|rollback`
- `POST /v1/source-generations/promotions` with the exact preview-bound command
- `GET /v1/source-generation-operations/{key}?request_sha256=<hash>`
- `POST /v1/source-generation-operations/{key}/reconcile` with `{request_sha256}`

All routes use the normal `source:operate` boundary, normal credential/CSRF
handling, closed BFF allowlists and bounded schemas. A workspace administrator
alone does not gain platform source privileges. Immutable catalog receipts stay
readable when a later promotion advances the head; an old receipt is not proof of
the current head.

## Release and recovery

Catalog changes require the explicit paired app/catalog cutover mode, maintenance
closure and pretraffic acceptance. Copying catalog.sqlite alone is insufficient:
all retained `source_generation` file references, including accepted, previous
and historical candidates, must be verified before backup and after restore.
The paired operator rejects unknown schemas, missing/changed files, symlinks,
sidecars or exceeded bounds. Generation files are retained unchanged across an
app/catalog restore. An app-only backup is not valid recovery evidence for a
release which changes the catalog schema. No automatic old backup restoration is
allowed after public writes reopen.

## Validation scope

Real isolated SQLite tests exercise immutable history, current/previous rollback,
concurrent CAS, actor/body replay conflicts, failure after receipt insertion,
audit-failure recovery, schema/adapter/serving verification and symlink refusal.
Client tests exercise exact hash readback, actor/tenant binding, lost replies,
audit-pending recovery, same-key retry, stale sessions, concurrent admission and
compare-and-delete refusal clearing. An isolated actual API/P04/P05/P09/BFF browser
journey also staged two generations, enforced exact meaning approval, recovered
the first committed promotion after a deliberately dropped response and reload,
published the second generation and rolled back to the exact previous generation.
The read-only receipts verified three catalog versions and three audit projections,
retained file hashes and the actual accepted reader. Expanded hashes were checked
at an observed 375 by 812 viewport with document width 375. Temporary state,
credentials, TLS material, servers and the browser tab were removed afterward.
These fixtures prove software behavior only. They are not a live publisher refresh,
production promotion, legal approval, real customer acceptance or a completed
lifecycle for arbitrary new sources. R066/S34 remain open for other providers.

# Private-list entry retention — October 2, 2026

This is a bounded R022/R032 implementation checkpoint, not whole-product deletion
or live customer acceptance. It removes all historical entry payloads and match
keys for one retired, expired tenant-private list. It does not remove list
administration metadata, version hashes, case/report evidence, exported files,
backups, older WAL content or physical storage copies.

## Eligibility and atomic removal

Migration `p05_0036` adds immutable `private_list_purge` receipts. Upgrading a
populated database changes no existing list, entry, key, version or case-use row.
Normal entry updates/deletes remain forbidden. A receipt permits exactly one
transition of each entry payload to `{"purged":true}` and deletion of that list's
match keys; all identifying columns and historical hashes remain unchanged.
Reinserting entry rows or keys after removal is forbidden.

The read-only plan requires `private_list:manage`, the current tenant, a retired
list and an elapsed **inclusive** retention date. Any active preservation hold on
any historically linked case blocks removal, even if the case is no longer in
the current visible projection. Inventory is bounded at 20,000 entry revisions,
100,000 keys, 100,000 case uses and 32 MiB of entry JSON; exceeding a bound blocks
removal. The plan hash binds date, exact list head, inventory and hold state.

The user reviews counts and limitations, acknowledges the scope and types the
exact list ID. The ordinary P05 write transaction rechecks current authority,
head and plan, enables and verifies SQLite `secure_delete`, inserts the receipt,
replaces all entry payloads, removes keys, verifies counts and appends the minimal
audit event. Any failure rolls back everything. Later content/history/export
reads refuse with `PRIVATE_LIST_CONTENT_PURGED`; governance reads still work.

The receipt's hash binds actor, time, exact head/plan/inventory and counts. It
explicitly says `wal_scrub_verified: false`, `backups_erased: false` and
`exported_copies_recalled: false`. SQLite documents the ordinary table-page scope
of [secure_delete](https://www.sqlite.org/pragma.html#pragma_secure_delete) and
independent [WAL checkpoint behavior](https://www.sqlite.org/wal.html). No receipt
claims a general secure erase or recollection of previously downloaded evidence.

## HTTP, browser and recovery

Four exact manager-only routes expose plan, purge, immutable receipt and
actor-bound operation recovery. The private BFF accepts only their closed methods
and query keys; the public gateway exposes none. The browser verifies schema,
canonical hashes, tenant, list, actor and independent receipt readback. Its pending
marker contains only IDs/hashes and is scoped to tenant/actor. Lost replies,
permission denial, failed readback and session changes retain the marker. Only a
specific correctable refusal plus authorized exact-operation absence can clear
it. Retry reuses the original key and body. A replacement marker cannot be erased
by an earlier response. Refresh/failure clears the old plan and confirmation.
The ordinary list editor likewise no longer offers an unchecked forget-key path.

Paired pretraffic recovery validates tombstones/receipts inside its sealed
candidate without opening the failed live database. Its permanent
`public-writes-open.json` fence continues to forbid rollback after public writes
have reopened. Internal backup consistency alone cannot establish freshness.

For a separately governed disaster-restore procedure, export an authoritative
current identifier/hash inventory before retiring its source of truth:

```sh
uv run python -m ops.kubernetes.snapshot_release.private_list_retention inventory \
  --database /absolute/current-app.sqlite \
  --output /absolute/new-purge-inventory.json
uv run python -m ops.kubernetes.snapshot_release.private_list_retention verify-restore \
  --database /absolute/candidate-app.sqlite \
  --inventory /absolute/new-purge-inventory.json \
  --expected-sha256 EXACT_SHA256_RETURNED_BY_INVENTORY
```

This host-side operator lives with the paired-recovery tooling and is not
included in the API or worker runtime package. Inventory output is write-once
mode 0600 with file/directory fsync and no entry
text. Verification is read-only and rejects missing/changed receipts,
reintroduced content or keys. The supplied inventory must independently be known
current and its hash preserved. A stale or missing authoritative inventory is a
restore blocker, not proof that nothing was removed. Automatic off-host inventory
replication and backup destruction are not implemented; R032/R077 remain open.

## Verified scope

- 28 combined private-list state tests pass, including restart/replay, holds,
  permissions, stale plans, rollback, SQL fences and populated 0035 upgrade.
- The real P05/API journey passes removal, current-authority recovery and export
  refusal; an independent reviewer repeated nine new state/API tests.
- 16 client tests and 19 BFF checks pass; three inventory tests plus all 53 paired
  recovery tests pass. Independent inventory tests also pass.
- Actual built UI → Node BFF → TLS API → isolated SQLite: failed plan refresh
  removes confirmation, accepted POST response is lost, first recovery response
  is lost, reload/reauthentication recovers the same receipt. One POST, one
  receipt, two tombstoned revisions, zero remaining match keys. Exact observed
  375 × 812 CSS viewport/document width 375, keyboard receipt access and signout
  pass. No console errors were captured. Inherited 67% browser zoom required
  calibrated device dimensions; requested viewport size alone was not evidence.

Secret-free browser receipts/screenshots and transport logs are under
`artifacts/completion-20261002/private-list-retention-ui/`. The temporary services,
credential, certificate and database were removed. No production private list was
created or deleted. Deployment, customer acceptance and broader evidence/backup
purge remain separate conditions.

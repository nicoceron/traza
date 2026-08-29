# Mutable-state recovery contract proposal

Status: implemented in P22 operations; production proof remains operator-gated.

The P02 application contract now permits the production
`LITESTREAM_ENABLED=true` setting. The production Compose overlay also owns
`CPDI_LITESTREAM_REQUIRED=true`, a pinned sidecar, and the
fail-closed preflight for the recovery inputs. This is an operational
composition, not a claim that a real bucket restore has already passed.

The remaining release-owner actions are:

1. provide a real Hetzner bucket, prefix, DNS/network reachability, and
   credentials through the operator secret directory;
2. reserve a versioned recovery prefix without reusing immutable raw/lake,
   report, or release-evidence prefixes;
3. define retention, encryption, and lifecycle policy for the four mutable
   state classes;
4. run the real isolated restore drill and confirm SQLite/Dagster integrity and
   measured RPO/RTO;
5. define replication/checkpoint semantics for all four mutable state classes,
   including Dagster run state;
6. update release evidence so `off_host_mutable_state_recovery` becomes true
   only after an actual isolated restore passes; and
7. document rollback to the disabled mode without deleting the last good
   off-host copy.

Until credentials and measured production RPO/RTO are supplied,
`ops/runtime/recovery_drill.py --execute` exits non-zero and records `blocked`.

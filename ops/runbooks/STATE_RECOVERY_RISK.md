# Mutable-state recovery risk

The production Compose overlay now starts a pinned Litestream 0.5.16 sidecar
and makes its configuration mandatory through `CPDI_LITESTREAM_REQUIRED=true`.
Non-production Compose intentionally has no sidecar. Production requires both
`LITESTREAM_ENABLED=true` and the P22
`CPDI_LITESTREAM_REQUIRED=true` operational gate.

Replication is not the same as recovery evidence. A release owner must run the
isolated restore drill, verify all required SQLite/Dagster files, and record
measured RPO/RTO before treating off-host mutable-state recovery as proven.
Until that happens, the release must report recovery as configured but
unverified. A local MinIO round-trip does not prove the production Hetzner
bucket, credentials, retention, or network path.

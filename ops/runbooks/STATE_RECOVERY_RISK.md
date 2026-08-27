# R1 mutable-state recovery risk

`LITESTREAM_ENABLED=false` is mandatory. No Litestream process exists in Compose or systemd. Therefore `catalog.sqlite`, `app.sqlite`, `ducklake_catalog.sqlite`, and Dagster state have no automatic off-host recovery guarantee at launch. Object-backed immutable artifacts may be recoverable, but mutable coordination and review state may require manual reconstruction. Every release manifest must repeat this accepted limitation.

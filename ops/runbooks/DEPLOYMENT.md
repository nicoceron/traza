# Deploy, drain, rollback, and reboot

Before deployment, stop schedules/sensors and wait for active Dagster runs to finish. DefaultRunLauncher does not guarantee automatic child-worker recovery; record and manually reconcile any interrupted run before replacement.

1. Verify package evidence, migrations, image digests, free disk, certificates, and `LITESTREAM_ENABLED=false`.
2. Build/pull the checksummed release images and run migration checks without destructive changes.
3. Run `docker compose config --quiet`, then `systemctl restart cpdi-compose.service`.
4. Require API readiness, Dagster code health, daemon heartbeat, and private/public port assertions.
5. Keep the previous release directory and image digests. Roll back by draining, switching `/opt/cpdi` to the recorded prior release, applying only explicitly approved backward-compatible migration action, and restarting.

After reboot, `systemctl is-active cpdi-compose.service` and all health probes must pass. A failed check keeps the release failed; do not mask it with sleeps or manual container starts.

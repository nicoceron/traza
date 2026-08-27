# Disk, certificate, and service incidents

At disk pressure, stop new schedules first, preserve immutable raw manifests, identify rebuildable spool/extract/cache data, and delete only through an approved bounded target. Never remove SQLite WAL/SHM files from a running service. Run integrity checks after an unclean stop.

For certificate expiry, renew in direct mode and validate the chain before Nginx reload. In Cloudflare mode, validate origin certificate, authenticated origin pulls, IP allowlist, and Full (strict) edge mode. A failed validation rolls back Nginx config without changing API routes.

Use journald, Dagster run records, and application safe error codes to classify failures. Do not copy personal data or secrets into incident tickets.

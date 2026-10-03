# Disk and service incidents

At disk pressure, stop new schedules first, preserve immutable raw manifests, identify rebuildable spool/extract/cache data, and delete only through an approved bounded target. Never remove SQLite WAL/SHM files from a running service. Run integrity checks after an unclean stop.

Use Dagster run records and application safe error codes to classify failures. Do not copy personal data or secrets into incident tickets.

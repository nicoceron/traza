-- database: catalog
-- package: P04
-- migration: p04_0002
-- depends-on: p04_0001
-- reversible: no

CREATE INDEX registry_source_asset_source_status_url_idx
    ON registry_source_asset(source_system_id, status, canonical_url);

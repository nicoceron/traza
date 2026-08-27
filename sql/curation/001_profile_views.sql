CREATE SCHEMA IF NOT EXISTS gold;

CREATE OR REPLACE VIEW gold.catalog_profiles AS
SELECT
    asset_id,
    preferred_title AS title,
    preferred_publisher AS publisher,
    quality_status,
    source_revision_ids
FROM gold.catalog_asset_profile
WHERE review_status = 'approved';

CREATE OR REPLACE VIEW gold.organization_profiles AS
SELECT
    entity_id,
    entity_type,
    preferred_name,
    status,
    identifier_summaries,
    source_revision_ids,
    updated_at
FROM gold.entity_current
WHERE entity_type IN ('legal_entity', 'public_body')
  AND review_status = 'approved';

CREATE OR REPLACE VIEW gold.entity_relationships AS
SELECT
    relationship_id,
    relationship_type,
    source_entity_id,
    target_entity_id,
    valid_from,
    valid_to,
    confidence,
    review_status,
    source_revision_ids
FROM gold.entity_relationship
WHERE review_status IN ('approved', 'source_asserted')
  AND cardinality(source_revision_ids) > 0;

CREATE OR REPLACE VIEW gold.quality_profiles AS
SELECT
    target_id,
    status,
    severity,
    source_revision_ids
FROM quality.current_profile;

CREATE SCHEMA IF NOT EXISTS gold;

CREATE OR REPLACE VIEW gold.geography_current AS
SELECT
    geography_id,
    scheme,
    code,
    name,
    geography_level AS level,
    parent_geography_id,
    geography_version_id,
    effective_from AS valid_from,
    effective_to AS valid_to,
    source_revision_id
FROM gold.geography_version
WHERE effective_to IS NULL
  AND review_status = 'approved';

CREATE OR REPLACE VIEW gold.geography_history AS
SELECT
    geography_id,
    scheme,
    code,
    name,
    geography_level AS level,
    parent_geography_id,
    geography_version_id,
    effective_from AS valid_from,
    effective_to AS valid_to,
    source_revision_id
FROM gold.geography_version
WHERE review_status = 'approved';

CREATE OR REPLACE VIEW gold.geography_crosswalks AS
SELECT
    source_geography_id,
    target_version_id,
    target_geography_id,
    relation,
    weight,
    review_status,
    source_revision_id
FROM gold.geography_crosswalk
WHERE review_status = 'approved';

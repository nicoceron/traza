CREATE SCHEMA IF NOT EXISTS gold;

CREATE OR REPLACE VIEW gold.metric_observations AS
SELECT
    metric_version_id,
    geography_version_id,
    entity_id,
    observation_start,
    observation_end,
    value_decimal,
    value_double,
    value_text,
    unit,
    estimate_status,
    source_revision_ids,
    query_artifact_id,
    query_result_hash,
    quality_status
FROM gold.metric_observation
WHERE quality_status IN ('pass', 'warning');

CREATE OR REPLACE VIEW gold.territorial_profiles AS
SELECT
    geography_version_id AS geography_id,
    geography_version_id,
    metric_version_id,
    concat_ws(' / ', CAST(observation_start AS VARCHAR), CAST(observation_end AS VARCHAR)) AS period,
    coalesce(CAST(value_decimal AS VARCHAR), CAST(value_double AS VARCHAR), value_text) AS value,
    unit,
    source_revision_ids,
    query_result_hash
FROM gold.metric_observation
WHERE geography_version_id IS NOT NULL
  AND quality_status IN ('pass', 'warning');

CREATE SCHEMA IF NOT EXISTS quality;

CREATE OR REPLACE VIEW quality.current_results AS
SELECT
    quality_result_id,
    target_id,
    rule_id,
    rule_version,
    status,
    severity,
    affected_rows,
    pipeline_run_id
FROM catalog_quality_results
QUALIFY row_number() OVER (
    PARTITION BY target_id, rule_id
    ORDER BY rule_version DESC, quality_result_id DESC
) = 1;

CREATE OR REPLACE VIEW quality.open_anomalies AS
SELECT *
FROM catalog_quality_anomalies
WHERE status IN ('open', 'under_review');

CREATE OR REPLACE VIEW quality.preferred_assertions AS
SELECT *
FROM catalog_preferred_assertions
WHERE selected = TRUE;

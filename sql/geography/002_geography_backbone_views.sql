-- Package-owned projections emitted by CanonicalGeographyBackboneBuilder.
-- These views intentionally remain separate from the frozen P01 approved-view
-- registry until P15 promotes a release-wide analytical contract.

CREATE OR REPLACE VIEW gold.geography_population AS
SELECT
    geography_version_id,
    geography_id,
    scheme,
    code,
    level,
    reference_date,
    population_value,
    population_series,
    source_revision_id,
    evidence_ids
FROM gold.geography_population_projection;

CREATE OR REPLACE VIEW gold.geography_profile AS
SELECT
    geography_id,
    geography_version_id,
    scheme,
    code,
    name,
    level,
    parent_geography_id,
    reference_date,
    population_value,
    population_series,
    geography_source_revision_id,
    population_source_revision_id,
    source_revision_ids,
    comparable,
    caveats,
    evidence_ids,
    profile_hash
FROM gold.geography_profile_projection;

CREATE OR REPLACE VIEW gold.geography_reconciliation_issues AS
SELECT
    issue_id,
    issue_type,
    severity,
    message,
    geography_version_id,
    geography_id,
    code,
    source_revision_ids,
    evidence_ids,
    details_json
FROM gold.geography_reconciliation_issue_projection;

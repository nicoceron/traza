-- P15 curated domain boundary.  Each source must be resolved by P14 and
-- quality/evidence checked before it can enter an analytical view.
CREATE SCHEMA IF NOT EXISTS gold;

CREATE OR REPLACE VIEW gold.curated_departmental_gdp_activity_observations AS
SELECT domain, metric_code, geography_code, geography_version_id, period_start,
       period_end, period_semantics, entity_id, entity_type, gdp_value AS value,
       unit, estimate_status, quality_status, source_asset_id, source_revision_id,
       evidence_id, evidence_type
FROM silver.departmental_gdp_activity
WHERE geography_resolution_status = 'resolved'
  AND entity_resolution_status IN ('resolved', 'not_applicable')
  AND source_revision_id IS NOT NULL AND evidence_id IS NOT NULL
  AND quality_status IN ('pass', 'warning');

CREATE OR REPLACE VIEW gold.curated_labor_geih_aggregates_observations AS
SELECT domain, metric_code, geography_code, geography_version_id, period_start,
       period_end, period_semantics, entity_id, entity_type, indicator_value AS value,
       unit, estimate_status, quality_status, source_asset_id, source_revision_id,
       evidence_id, evidence_type
FROM silver.labor_geih_aggregates
WHERE geography_resolution_status = 'resolved'
  AND entity_resolution_status IN ('resolved', 'not_applicable')
  AND source_revision_id IS NOT NULL AND evidence_id IS NOT NULL
  AND quality_status IN ('pass', 'warning');

CREATE OR REPLACE VIEW gold.curated_sipsa_price_availability_trends_observations AS
SELECT domain, metric_code, geography_code, geography_version_id, period_start,
       period_end, period_semantics, entity_id, entity_type, indicator_value AS value,
       unit, estimate_status, quality_status, source_asset_id, source_revision_id,
       evidence_id, evidence_type
FROM silver.sipsa_price_availability_trends
WHERE geography_resolution_status = 'resolved'
  AND entity_resolution_status IN ('resolved', 'not_applicable')
  AND source_revision_id IS NOT NULL AND evidence_id IS NOT NULL
  AND quality_status IN ('pass', 'warning');

CREATE OR REPLACE VIEW gold.curated_cenu_business_density_observations AS
SELECT domain, metric_code, geography_code, geography_version_id, period_start,
       period_end, period_semantics, entity_id, entity_type, business_density AS value,
       unit, estimate_status, quality_status, source_asset_id, source_revision_id,
       evidence_id, evidence_type
FROM silver.cenu_business_density
WHERE geography_resolution_status = 'resolved'
  AND entity_resolution_status IN ('resolved', 'not_applicable')
  AND source_revision_id IS NOT NULL AND evidence_id IS NOT NULL
  AND quality_status IN ('pass', 'warning');

CREATE OR REPLACE VIEW gold.curated_secop_procurement_demand_observations AS
SELECT domain, metric_code, geography_code, geography_version_id, period_start,
       period_end, period_semantics, entity_id, entity_type, demand_value AS value,
       unit, estimate_status, quality_status, source_asset_id, source_revision_id,
       evidence_id, evidence_type
FROM silver.secop_procurement_demand
WHERE geography_resolution_status = 'resolved'
  AND entity_resolution_status IN ('resolved', 'not_applicable')
  AND source_revision_id IS NOT NULL AND evidence_id IS NOT NULL
  AND quality_status IN ('pass', 'warning');

CREATE OR REPLACE VIEW gold.curated_supersociedades_company_financial_ratios_observations AS
SELECT domain, metric_code, geography_code, geography_version_id, period_start,
       period_end, period_semantics, entity_id, entity_type, ratio_value AS value,
       unit, estimate_status, quality_status, source_asset_id, source_revision_id,
       evidence_id, evidence_type
FROM silver.supersociedades_company_financial_ratios
WHERE geography_resolution_status = 'resolved'
  AND entity_resolution_status = 'resolved'
  AND entity_type = 'legal_entity'
  AND source_revision_id IS NOT NULL AND evidence_id IS NOT NULL
  AND quality_status IN ('pass', 'warning');

CREATE OR REPLACE VIEW gold.curated_banrep_macro_series_observations AS
SELECT domain, metric_code, geography_code, geography_version_id, period_start,
       period_end, period_semantics, entity_id, entity_type, indicator_value AS value,
       unit, estimate_status, quality_status, source_asset_id, source_revision_id,
       evidence_id, evidence_type
FROM silver.banrep_macro_series
WHERE geography_resolution_status = 'resolved'
  AND entity_resolution_status IN ('resolved', 'not_applicable')
  AND source_revision_id IS NOT NULL AND evidence_id IS NOT NULL
  AND quality_status IN ('pass', 'warning');

CREATE OR REPLACE VIEW gold.curated_dian_trade_observations AS
SELECT domain, metric_code, geography_code, geography_version_id, period_start,
       period_end, period_semantics, entity_id, entity_type, trade_value AS value,
       unit, estimate_status, quality_status, source_asset_id, source_revision_id,
       evidence_id, evidence_type
FROM silver.dian_trade
WHERE geography_resolution_status = 'resolved'
  AND entity_resolution_status IN ('resolved', 'not_applicable')
  AND source_revision_id IS NOT NULL AND evidence_id IS NOT NULL
  AND quality_status IN ('pass', 'warning');

export interface Page<T> {
  items: T[];
  next_cursor?: string | null;
}

export interface EvidenceRef {
  evidence_id: string;
  evidence_type: string;
  object_id: string;
  source_revision_id?: string | null;
  label: string;
  access_class: string;
  as_of?: string | null;
  uri?: string | null;
}

export interface CatalogItem {
  asset_id: string;
  title: string;
  resource_kind: string;
  source_system_id: string;
  publisher_name?: string | null;
  status: string;
  access_class: string;
  current_revision_id?: string | null;
  evidence: EvidenceRef[];
}

export interface CatalogResult {
  items: CatalogItem[];
  next_cursor?: string | null;
  total_estimate?: number | null;
}

export interface ColumnContract {
  name: string;
  logical_type: string;
  nullable: boolean;
  description: string;
  privacy_class?: string;
  source_field?: string | null;
}

export interface AssetDetail {
  asset: CatalogItem & { canonical_url?: string | null; source_metadata?: unknown };
  current_revision?: Revision | null;
  distributions: Array<{ distribution_id: string; url: string; role: string; access_class: string; format?: string | null }>;
  assertions: Array<{ field_path: string; value: unknown; assertion_type: string; confidence?: number | null; evidence?: EvidenceRef[] }>;
  schema: ColumnContract[];
  quality_results: Array<{ quality_result_id: string; rule_id: string; status: string; severity: string; source_revision_ids: string[]; observed: unknown; expected: unknown }>;
  evidence: EvidenceRef[];
  warnings: string[];
}

export interface Revision {
  revision_id: string;
  asset_id: string;
  body_hash: string;
  retrieved_at: string;
  source_updated_at?: string | null;
  status: string;
  source_row_count?: number | null;
  parsed_row_count?: number | null;
  checkpoint?: unknown;
}

export interface CoverageResult {
  as_of: string;
  totals: { discovered: number; classified: number; inaccessible: number; unresolved: number; dimensions?: Record<string, string> };
  buckets: Array<{ dimensions: Record<string, string>; discovered: number; classified: number; inaccessible: number; unresolved: number }>;
  scan_run_ids: string[];
  warnings?: string[];
}

export interface Anomaly {
  anomaly_id: string;
  target_type: string;
  target_id: string;
  anomaly_type: string;
  severity: string;
  status: string;
  summary: string;
  rule_id: string;
  evidence: EvidenceRef[];
  first_seen_at: string;
  last_seen_at: string;
}

export interface GeographyUnit {
  geography_id: string;
  scheme: string;
  code: string;
  name: string;
  level: string;
  parent_geography_id?: string | null;
  valid_from?: string | null;
  valid_to?: string | null;
  geography_version_id: string;
}

export interface GeographyProfile {
  geography: GeographyUnit;
  as_of?: string | null;
  metrics: MetricResult[];
  source_revision_ids: string[];
  boundary_version?: {
    geography_version_id: string;
    scheme: string;
    label: string;
    valid_from?: string | null;
    valid_to?: string | null;
    source_revision_id: string;
    status: string;
  } | null;
  caveats: string[];
}

export interface EntitySummary {
  entity_id: string;
  entity_type: string;
  preferred_name: string;
  status: string;
  identifiers: Array<{ scheme: string; value_masked: string; verified: boolean; evidence: EvidenceRef[] }>;
  evidence: EvidenceRef[];
  updated_at: string;
}

export interface EntityDetail extends EntitySummary {
  names: string[];
  facts: Array<{ fact_id: string; fact_type: string; value: unknown; valid_from?: string | null; valid_to?: string | null; assertion_type: string; evidence: EvidenceRef[] }>;
  source_asset_ids: string[];
  warnings: string[];
}

export interface Relationship {
  relationship_id: string;
  relationship_type: string;
  source_entity_id: string;
  target_entity_id: string;
  source_entity_name?: string | null;
  target_entity_name?: string | null;
  valid_from?: string | null;
  valid_to?: string | null;
  review_status: string;
  confidence?: number | null;
  evidence: EvidenceRef[];
}

export interface MetricDefinition {
  metric_code: string;
  display_name: string;
  description: string;
  unit: string;
  dimensions: string[];
  current_version_id: string;
  methodology_document_ids: string[];
}

export interface MetricResult {
  metric_version_id: string;
  query_execution_id: string;
  columns: Array<{ name: string; logical_type: string }>;
  rows: Array<Record<string, unknown>>;
  result_hash: { hex_digest: string };
  evidence: EvidenceRef[];
  warnings: string[];
}

export interface CaseSummary {
  case_id: string;
  tenant_id: string;
  title: string;
  status: string;
  classification: string;
  subject_count: number;
  updated_at: string;
  version: number;
}

export interface CaseDetail extends CaseSummary {
  description?: string | null;
  purpose_code: string;
  created_by: string;
  created_at: string;
  subjects: Array<{ case_subject_id: string; subject_type: string; subject_id?: string | null; label: string; reason?: string | null }>;
  recent_notes: Array<{ note_id: string; body: string; evidence: EvidenceRef[]; author_id: string; created_at: string }>;
}

export interface ReportState {
  report_id: string;
  tenant_id: string;
  requested_by: string;
  template_code: string;
  template_version: number;
  parameters_hash: { hex_digest: string };
  status: string;
  dagster_run_id?: string | null;
  result?: { status: string; artifacts: Array<{ kind: string; artifact_hash: { hex_digest: string } }>; warnings: string[] } | null;
  safe_error_code?: string | null;
  created_at: string;
  updated_at: string;
  version: number;
}

export interface HealthReady {
  ready: boolean;
  release_id: string;
  degraded_features: string[];
  safe_codes: string[];
}

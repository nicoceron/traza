# DATA_MODEL.md

## Colombian Public Data Intelligence Platform — First Release Data Model

| Field | Value |
|---|---|
| Status | Proposed logical and physical model baseline |
| Analytical compute and table catalog | DuckDB over DuckLake |
| Operational stores | Separate SQLite databases for catalog/control and application state |
| Structured storage | Parquet/GeoParquet in private Hetzner Object Storage |
| Document/vector projection | Lance snapshots in private Hetzner Object Storage with a local read cache |
| Modeling rule | Source assertions are immutable; normalized and reviewed values are separate |
| Time rule | Source, effective, observation, retrieval, and processing time are distinct |

## 1. Model objectives

The model must represent:

- a complete catalog of heterogeneous resources;
- every version of every materialized source;
- source metadata that may be incomplete or wrong;
- normalized and reviewed interpretations without rewriting source truth;
- data files, tables, columns, variables, dictionaries, and schemas;
- DANE studies, methodology, access conditions, and statistical periods;
- Socrata views, system fields, derived assets, and sync checkpoints;
- ArcGIS services, layers, geometries, CRS, and territorial versions;
- organizations, entities, identifiers, facts, and relationships with evidence;
- quality rules, anomalies, review decisions, and exceptions;
- metrics, queries, reports, claims, approvals, and audit history;
- tenants, users, roles, cases, saved searches, watchlists, and API clients;
- agent runs and tool calls without storing prohibited sensitive context.

The model is provenance-first. A convenient profile or metric is a projection over assertions and revisions, not an untraceable overwrite.

## 2. Modeling conventions

### 2.1 Identifiers

- Internal IDs use UUIDv7 where supported, otherwise UUIDv4 with server-generated timestamps.
- External IDs are stored as text exactly as issued, including Socrata 4x4 IDs and DANE catalog IDs.
- A natural key is never used as the sole database primary key when the source can change or reuse it.
- IDs displayed to users may be opaque public IDs distinct from internal database IDs.

### 2.2 Timestamps

Use timezone-aware UTC timestamps in storage and render in the user's locale.

Distinct fields:

```text
source_created_at       time asserted by source
source_updated_at       source-level update time
observation_start/end   period the data describes
effective_from/to       legal, geographic, or business validity
retrieved_at            time platform obtained the representation
ingested_at             time parsed rows were loaded
processed_at            time a derived output was produced
reviewed_at             time a human decision was made
generated_at            time a report/artifact was generated
```

A source date is never substituted for a missing observation period without an explicit inference assertion.

### 2.3 Hashes

- `sha256`: raw byte hash.
- `schema_hash`: stable canonical schema representation hash.
- `row_hash`: deterministic source-row representation hash.
- `query_hash`: normalized query plus parameter-contract hash.
- `result_hash`: deterministic query result hash.
- `artifact_hash`: generated file hash.
- `mapping_hash`: normalization/mapping specification hash.

Hashes are stored as lowercase hex or `BYTES`, consistently by physical store.

### 2.4 Enumerations

Prefer lookup/reference tables when values are expected to evolve. Database enums may be used only for stable infrastructure states.

Core enumerations:

```text
source_kind
resource_kind
access_class
materialization_tier
asset_status
revision_status
assertion_type
quality_severity
review_status
relationship_status
report_status
claim_type
approval_status
```

### 2.5 Source versus canonical values

For fields that may conflict, use an assertion table rather than a single mutable column.

```text
source value:    literal upstream assertion
normalized value: deterministic cleanup or machine proposal
reviewed value: approved canonical interpretation
```

Convenience projections may expose `preferred_value`, but must include the selected assertion ID and selection reason.

### 2.6 Multi-tenancy

Government-source catalog, raw evidence, and approved public curated data are global platform assets. Cases, notes, saved searches, watchlists, user-generated reports, private mappings, and tenant policy overrides are tenant-scoped.

Every tenant-scoped table contains `tenant_id`. Because SQLite has no database-enforced row-level security, every P05 repository method requires tenant and principal context, authorization is evaluated before object lookup, tenant predicates are mandatory in SQL, and cross-tenant contract tests are non-waivable.

## 3. High-level entity relationship diagram

```mermaid
erDiagram
    SOURCE_SYSTEM ||--o{ SOURCE_ASSET : publishes
    PUBLISHER_ORG ||--o{ ASSET_PUBLISHER_ASSERTION : asserted_as
    SOURCE_ASSET ||--o{ SOURCE_REVISION : has
    SOURCE_ASSET ||--o{ RESOURCE_DISTRIBUTION : exposes
    SOURCE_ASSET ||--o{ ASSET_RELATION : source
    SOURCE_ASSET ||--o{ ASSET_ASSERTION : described_by
    CATALOG_SCAN ||--o{ SCAN_OBSERVATION : records
    SOURCE_ASSET ||--o{ SCAN_OBSERVATION : observed
    SOURCE_REVISION ||--o{ DATA_FILE : contains
    SOURCE_REVISION ||--o{ TABLE_REVISION : parses_to
    TABLE_REVISION ||--o{ COLUMN_REVISION : has
    SOURCE_REVISION ||--o{ QUALITY_RESULT : evaluated_by
    QUALITY_RESULT ||--o{ QUALITY_ANOMALY : may_create
    QUALITY_ANOMALY ||--o{ REVIEW_DECISION : resolved_by

    SOURCE_ASSET ||--o| DANE_STUDY : specializes
    DANE_STUDY ||--o{ STUDY_VARIABLE : documents
    DANE_STUDY ||--o{ METHODOLOGY_DOCUMENT : has
    SOURCE_ASSET ||--o| SOCRATA_VIEW : specializes
    SOCRATA_VIEW ||--o{ SOCRATA_COLUMN : has
    SOURCE_ASSET ||--o| GEO_LAYER : specializes
    GEO_SERVICE ||--o{ GEO_LAYER : contains
    GEO_LAYER ||--o{ GEOMETRY_REVISION : produces

    GEOGRAPHY_UNIT ||--o{ GEOGRAPHY_VERSION : changes
    GEOGRAPHY_VERSION ||--o{ GEOMETRY_REVISION : represented_by
    GEOGRAPHY_VERSION ||--o{ GEOGRAPHY_CROSSWALK : maps_from

    ENTITY ||--o{ ENTITY_IDENTIFIER : identified_by
    ENTITY ||--o{ ENTITY_NAME : named_by
    ENTITY ||--o{ FACT_ASSERTION : has
    ENTITY ||--o{ RELATIONSHIP : subject
    ENTITY ||--o{ RELATIONSHIP : object
    RELATIONSHIP ||--o{ RELATIONSHIP_EVIDENCE : supported_by
    SOURCE_REVISION ||--o{ FACT_ASSERTION : supports
    SOURCE_REVISION ||--o{ RELATIONSHIP_EVIDENCE : supports

    METRIC_DEFINITION ||--o{ METRIC_VERSION : versioned_as
    METRIC_VERSION ||--o{ QUERY_ARTIFACT : implemented_by
    REPORT_TEMPLATE ||--o{ REPORT_RUN : instantiates
    REPORT_RUN ||--o{ REPORT_CLAIM : contains
    REPORT_CLAIM ||--o{ CLAIM_EVIDENCE : supported_by
    SOURCE_REVISION ||--o{ CLAIM_EVIDENCE : cited_by
    QUERY_ARTIFACT ||--o{ CLAIM_EVIDENCE : computed_by
```

## 4. Physical placement and schemas

The logical model is split by workload and write ownership. A logical entity may have an authoritative operational record and one or more analytical/search projections, but each field has one declared source of truth.

### 4.1 `catalog.sqlite` — catalog/control state

Owned by P04 and written by Dagster-owned workflows:

```text
registry_source_system
registry_publisher_org
registry_source_asset
registry_asset_alias
registry_asset_relation
registry_resource_distribution
registry_asset_assertion
registry_catalog_scan
registry_scan_observation
registry_asset_status_event
registry_source_revision
registry_http_observation
registry_pipeline_run
registry_data_file
registry_table_revision
registry_column_revision
registry_value_dictionary
registry_schema_change
registry_schema_mapping
registry_dane_study
registry_study_version_relation
registry_study_variable
registry_methodology_document
registry_study_access_condition
registry_socrata_view
registry_socrata_column
registry_socrata_sync_state
registry_socrata_replacement_event
quality_rule
quality_result
quality_anomaly
quality_review_decision
quality_policy_exception
geography_registry
materialization_state
search_index_state
catalog_event
```

SQLite table names use stable prefixes instead of SQL schemas. P04 repositories are authoritative for source registry, scan/revision/checkpoint, assertion, quality-workflow, and projection-pointer state.

### 4.2 `app.sqlite` — application state

Owned by P05 and written by FastAPI-owned workflows:

```text
identity_tenant
identity_app_user
identity_membership
identity_role
identity_permission
identity_api_client
cases_case
cases_case_subject
cases_case_note
cases_watchlist
cases_watchlist_item
cases_watchlist_hit
reports_report_request
reports_report_approval
agent_agent_run
agent_tool_call
audit_audit_event
```

All tenant-scoped repository methods require `tenant_id` plus principal context. No raw SQL connection leaves P05.

### 4.3 DuckLake — analytical tables

Owned by P06; writes are serialized through Dagster. Logical schemas:

```text
bronze        source-shaped tables with mandatory lineage
silver        normalized and validated records
quality       rule outputs, anomalies, and quarantine projections
gold          approved profiles, entities, geography, facts, and metrics
report        report-ready pinned datasets
```

Source-specific table names use stable prefixes, for example:

```text
bronze.socrata__<asset_slug>
bronze.nada__<study_slug>
bronze.arcgis__<layer_slug>
bronze.web__<asset_slug>
silver.catalog_asset
silver.document_chunk
gold.geography_version
gold.metric_observation
```

DuckLake table data is stored as Parquet/GeoParquet under the object-store lake prefix. Primary/foreign/unique/domain constraints described by the logical model are enforced by ingestion/quality contracts and acceptance tests when the table format/catalog does not enforce them physically.

### 4.4 Object storage

```text
raw/                    immutable source bytes
manifests/              immutable retrieval/source manifests
lake/                    DuckLake-managed Parquet data
geoparquet/              versioned interoperability exports
search/                  versioned Lance snapshots
reports/                 immutable report inputs, HTML, PDF, evidence manifests
release-evidence/        checksummed release evidence
fixtures/recorded/       immutable recorded test fixtures
staging/                 bounded temporary uploads only
```

### 4.5 Lance projection

Lance is a rebuildable search projection of approved document chunks. Canonical document metadata and evidence references remain in DuckLake/catalog state; the current Lance snapshot is selected by a P04 pointer after full validation.

### 4.6 Logical-to-physical type mapping

The entity definitions below use logical types. Implementations map them consistently:

| Logical type | SQLite | DuckLake/DuckDB/Parquet |
|---|---|---|
| UUID | canonical lowercase `TEXT` with validation | `VARCHAR` |
| TIMESTAMPTZ | RFC 3339 UTC `TEXT` | `TIMESTAMPTZ` |
| DATE | ISO `TEXT` | `DATE` |
| BOOLEAN | constrained `INTEGER` 0/1 | `BOOLEAN` |
| JSON | canonical JSON `TEXT` plus generated/indexed fields only when justified | `JSON` or typed `STRUCT`/`LIST` |
| text array | normalized association table or canonical JSON `TEXT` | `VARCHAR[]` |
| numeric | constrained `INTEGER`/`REAL` or canonical decimal text when exactness requires | `DECIMAL`, `BIGINT`, or `DOUBLE` by contract |
| geometry | not stored as the analytical geometry body; registry references only | DuckDB spatial `GEOMETRY` plus GeoParquet encoding |

The same logical entity may be projected into more than one store. The table contract names the authoritative writer, canonical key, projection source, refresh rule, and evidence lineage.

## 5. Catalog and source registry

### 5.1 `registry.source_system`

Represents a platform or authoritative source family.

| Column | Type | Rules |
|---|---|---|
| `source_system_id` | UUID | PK |
| `code` | TEXT | Unique; e.g. `DATOS_GOV_CO`, `DANE_NADA`, `DANE_ARCGIS`, `DANE_WEB` |
| `name` | TEXT | Required |
| `source_kind` | TEXT/FK | Required |
| `base_url` | TEXT | Canonical HTTPS root |
| `authoritative_scope` | TEXT | What this source is authoritative for |
| `owner_org_id` | UUID | FK nullable |
| `default_access_class` | TEXT/FK | Default only; per-asset may differ |
| `host_policy_id` | UUID | Approved outbound policy |
| `active` | BOOLEAN | Required |
| `created_at` | TIMESTAMPTZ | Required |
| `updated_at` | TIMESTAMPTZ | Required |

### 5.2 `registry.publisher_org`

Organizations asserted as owner, publisher, producer, maintainer, or attribution target.

| Column | Type | Rules |
|---|---|---|
| `publisher_org_id` | UUID | PK |
| `preferred_name` | TEXT | Reviewed/canonical display name |
| `organization_type` | TEXT | Government agency, territorial body, private producer, other |
| `country_code` | TEXT | ISO 3166-1 alpha-2 nullable |
| `website` | TEXT | nullable |
| `review_status` | TEXT | Required |
| `created_at` | TIMESTAMPTZ | Required |
| `updated_at` | TIMESTAMPTZ | Required |

Aliases and raw source names use `publisher_org_name`:

```text
publisher_org_name(
  publisher_org_name_id,
  publisher_org_id,
  name,
  normalized_name,
  source_revision_id,
  assertion_type,
  confidence,
  valid_from,
  valid_to
)
```

### 5.3 `registry.source_asset`

One discoverable resource independent of revisions.

| Column | Type | Rules |
|---|---|---|
| `asset_id` | UUID | PK |
| `public_id` | TEXT | Unique opaque display/API ID |
| `source_system_id` | UUID | FK required |
| `external_id` | TEXT | Source-issued ID; nullable for URL-only resources |
| `canonical_url` | TEXT | Required after classification |
| `resource_kind` | TEXT/FK | Required |
| `materialization_tier` | SMALLINT | 0–3 |
| `access_class` | TEXT/FK | Required; unknown is explicit |
| `current_status` | TEXT/FK | Projection of latest status event |
| `discovered_at` | TIMESTAMPTZ | Required |
| `last_seen_at` | TIMESTAMPTZ | Required |
| `first_materialized_at` | TIMESTAMPTZ | nullable |
| `current_revision_id` | UUID | FK nullable |
| `superseded_by_asset_id` | UUID | self-FK nullable |
| `policy_id` | UUID | FK required |
| `created_at` | TIMESTAMPTZ | Required |
| `updated_at` | TIMESTAMPTZ | Required |

Constraints:

- unique partial key on `(source_system_id, external_id)` where `external_id` is not null;
- normalized URL uniqueness is advisory because distinct assets can share URLs;
- deleting an asset is prohibited; use status/supersession.

### 5.4 `registry.asset_alias`

Alternative identifiers and URLs.

```text
asset_alias(
  asset_alias_id UUID PK,
  asset_id UUID FK,
  alias_type TEXT,
  alias_value TEXT,
  source_revision_id UUID NULL,
  valid_from TIMESTAMPTZ NULL,
  valid_to TIMESTAMPTZ NULL,
  UNIQUE(alias_type, alias_value, asset_id)
)
```

Alias types include `URL`, `SOCRATA_ID`, `DANE_CATALOG_ID`, `ARCGIS_PATH`, `LEGACY_ID`, `SLUG`, `TITLE_KEY`.

### 5.5 `registry.asset_relation`

Relates resources without merging them.

| Column | Type | Description |
|---|---|---|
| `asset_relation_id` | UUID | PK |
| `from_asset_id` | UUID | Source asset |
| `relation_type` | TEXT | `DERIVED_FROM`, `DISTRIBUTION_OF`, `DOCUMENTS`, `SUPERSEDES`, `SAME_OPERATION_VERSION`, `MIRRORS`, `REFERENCES`, `EXTERNAL_RESOURCE_OF`, `LAYER_OF` |
| `to_asset_id` | UUID | Target asset |
| `assertion_type` | TEXT | Source/derived/reviewed |
| `confidence` | NUMERIC(5,4) | 0–1 |
| `evidence_revision_id` | UUID | nullable |
| `status` | TEXT | proposed/approved/rejected |
| `valid_from/to` | TIMESTAMPTZ | nullable |
| `created_at` | TIMESTAMPTZ | required |

No relation implies identity unless `relation_type=SAME_AS` and status is approved.

### 5.6 `registry.resource_distribution`

A downloadable or queryable representation of an asset.

| Column | Type | Description |
|---|---|---|
| `distribution_id` | UUID | PK |
| `asset_id` | UUID | FK |
| `role` | TEXT | data, metadata, dictionary, methodology, questionnaire, API, archive, map, document |
| `url` | TEXT | source URL |
| `format_asserted` | TEXT | source label |
| `format_detected` | TEXT | classifier result |
| `media_type_asserted` | TEXT | source/HTTP value |
| `media_type_detected` | TEXT | signature result |
| `access_class` | TEXT | per distribution |
| `license_assertion_id` | UUID | nullable |
| `current_revision_id` | UUID | nullable |
| `active` | BOOLEAN | default true |
| `first_seen_at` / `last_seen_at` | TIMESTAMPTZ | required |

### 5.7 `registry.asset_assertion`

Generic field-level assertion model.

```text
asset_assertion(
  asset_assertion_id UUID PK,
  asset_id UUID FK,
  field_path TEXT NOT NULL,
  value_json JSON,
  normalized_text TEXT NULL,
  assertion_type TEXT NOT NULL,
  source_revision_id UUID NULL,
  rule_id TEXT NULL,
  reviewer_user_id UUID NULL,
  confidence NUMERIC(5,4) NULL,
  valid_from TIMESTAMPTZ NULL,
  valid_to TIMESTAMPTZ NULL,
  created_at TIMESTAMPTZ NOT NULL
)
```

Examples of `field_path`:

```text
title
publisher.name
period.start
period.end
license.url
geographic_coverage
refresh_frequency
contact.email
```

A view `registry.asset_preferred` selects preferred assertions and includes the selected assertion IDs.

## 6. Scan and coverage model

### 6.1 `registry.catalog_scan`

| Column | Type | Description |
|---|---|---|
| `scan_id` | UUID | PK |
| `source_system_id` | UUID | FK |
| `scan_scope` | JSON | Roots, filters, collections |
| `scanner_name` | TEXT | required |
| `scanner_version` | TEXT | required |
| `git_commit` | TEXT | required |
| `started_at` / `completed_at` | TIMESTAMPTZ | required/nullable |
| `source_reported_count` | BIGINT | nullable |
| `observed_unique_count` | BIGINT | nullable |
| `classified_count` | BIGINT | default 0 |
| `unresolved_count` | BIGINT | default 0 |
| `failed_count` | BIGINT | default 0 |
| `new_count` / `changed_count` / `missing_count` | BIGINT | default 0 |
| `status` | TEXT | running/complete/partial/failed |
| `completion_reason` | TEXT | required when partial/failed |
| `manifest_uri` | TEXT | scan manifest |

A scan is `complete` only when the scanner explicitly closes every pagination/folder frontier.

### 6.2 `registry.scan_observation`

One row per asset observed or attempted in a scan.

```text
scan_observation(
  scan_observation_id UUID PK,
  scan_id UUID FK,
  asset_id UUID NULL,
  external_id TEXT NULL,
  observed_url TEXT NOT NULL,
  observation_status TEXT NOT NULL,
  classifier_kind TEXT NULL,
  classifier_confidence NUMERIC(5,4) NULL,
  http_observation_id UUID NULL,
  failure_code TEXT NULL,
  failure_detail TEXT NULL,
  observed_at TIMESTAMPTZ NOT NULL,
  UNIQUE(scan_id, observed_url, external_id)
)
```

### 6.3 `registry.asset_status_event`

Append-only status history.

```text
asset_status_event(
  asset_status_event_id UUID PK,
  asset_id UUID FK,
  from_status TEXT NULL,
  to_status TEXT NOT NULL,
  reason_code TEXT NOT NULL,
  scan_id UUID NULL,
  pipeline_run_id UUID NULL,
  actor_type TEXT NOT NULL,
  actor_id TEXT NULL,
  created_at TIMESTAMPTZ NOT NULL
)
```

## 7. Revision and raw evidence model

### 7.1 `registry.source_revision`

One immutable representation retrieval.

| Column | Type | Description |
|---|---|---|
| `source_revision_id` | UUID | PK |
| `asset_id` | UUID | FK |
| `distribution_id` | UUID | nullable |
| `retrieved_at` | TIMESTAMPTZ | required |
| `source_created_at` / `source_updated_at` | TIMESTAMPTZ | nullable |
| `http_status` | INTEGER | nullable |
| `etag` / `last_modified` | TEXT | nullable |
| `content_type` / `content_disposition` | TEXT | nullable |
| `content_length` | BIGINT | nullable |
| `sha256` | TEXT | required when bytes retrieved |
| `schema_hash` | TEXT | nullable |
| `row_count_source` | BIGINT | nullable |
| `row_count_parsed` | BIGINT | nullable |
| `raw_uri` | TEXT | required when bytes retained |
| `manifest_uri` | TEXT | required |
| `connector_name/version` | TEXT | required |
| `parser_name/version` | TEXT | nullable |
| `pipeline_run_id` | UUID | required |
| `revision_status` | TEXT | retrieved/parsed/quarantined/approved/superseded |
| `access_class` | TEXT | snapshotted classification |
| `license_snapshot_id` | UUID | nullable |

Uniqueness/idempotency:

```text
UNIQUE(asset_id, distribution_id, sha256, connector_version, parser_version)
```

A repeated retrieval of identical bytes may create an HTTP observation but reuse the content revision according to policy.

### 7.2 `registry.http_observation`

```text
http_observation(
  http_observation_id UUID PK,
  scan_id UUID NULL,
  pipeline_run_id UUID NULL,
  requested_url TEXT NOT NULL,
  final_url TEXT NULL,
  method TEXT NOT NULL,
  status_code INTEGER NULL,
  request_headers_redacted JSON,
  response_headers JSON,
  redirect_chain JSON,
  started_at TIMESTAMPTZ NOT NULL,
  completed_at TIMESTAMPTZ NULL,
  latency_ms BIGINT NULL,
  bytes_received BIGINT NULL,
  retry_count INTEGER NOT NULL DEFAULT 0,
  error_code TEXT NULL,
  error_detail_redacted TEXT NULL
)
```

Authorization, cookies, secrets, and personal query parameters are redacted before storage.

### 7.3 `registry.pipeline_run`

```text
pipeline_run(
  pipeline_run_id UUID PK,
  pipeline_name TEXT NOT NULL,
  environment TEXT NOT NULL,
  trigger_type TEXT NOT NULL,
  trigger_ref TEXT NULL,
  git_commit TEXT NOT NULL,
  pipeline_version TEXT NOT NULL,
  started_at TIMESTAMPTZ NOT NULL,
  completed_at TIMESTAMPTZ NULL,
  rows_read BIGINT DEFAULT 0,
  rows_written BIGINT DEFAULT 0,
  rows_rejected BIGINT DEFAULT 0,
  bytes_read BIGINT DEFAULT 0,
  bytes_written BIGINT DEFAULT 0,
  watermark_before JSON NULL,
  watermark_after JSON NULL,
  status TEXT NOT NULL,
  error_code TEXT NULL,
  run_manifest_uri TEXT NULL
)
```

## 8. Files, tables, and schema model

### 8.1 `registry.data_file`

Represents original or extracted files.

| Column | Type | Description |
|---|---|---|
| `data_file_id` | UUID | PK |
| `source_revision_id` | UUID | FK |
| `parent_file_id` | UUID | for archive contents |
| `relative_path` | TEXT | path inside package |
| `file_role` | TEXT | data/dictionary/methodology/questionnaire/other |
| `extension` | TEXT | asserted suffix |
| `detected_format` | TEXT | signature/parser result |
| `media_type` | TEXT | detected |
| `uncompressed_size` | BIGINT | nullable |
| `sha256` | TEXT | required if extracted bytes retained |
| `object_uri` | TEXT | nullable |
| `archive_depth` | INTEGER | default 0 |
| `parse_status` | TEXT | pending/parsed/quarantined/unsupported |
| `failure_code` | TEXT | nullable |

### 8.2 `registry.table_revision`

A parsed tabular object tied to a source revision.

```text
table_revision(
  table_revision_id UUID PK,
  source_revision_id UUID FK,
  data_file_id UUID NULL,
  source_table_name TEXT NULL,
  source_table_ordinal INTEGER NULL,
  destination_table_ref TEXT NOT NULL,
  schema_hash TEXT NOT NULL,
  row_count BIGINT NOT NULL,
  rejected_row_count BIGINT NOT NULL DEFAULT 0,
  primary_key_status TEXT NULL,
  partition_spec JSON NULL,
  created_at TIMESTAMPTZ NOT NULL
)
```

### 8.3 `registry.column_revision`

| Column | Type | Description |
|---|---|---|
| `column_revision_id` | UUID | PK |
| `table_revision_id` | UUID | FK |
| `source_ordinal` | INTEGER | required |
| `source_display_name` | TEXT | exact source label |
| `source_api_name` | TEXT | nullable |
| `normalized_name` | TEXT | deterministic unique name |
| `canonical_semantic_name` | TEXT | nullable reviewed mapping |
| `declared_type` | TEXT | source declaration |
| `observed_type` | TEXT | profiler result |
| `canonical_type` | TEXT | nullable approved type |
| `description_source` | TEXT | nullable |
| `description_reviewed` | TEXT | nullable |
| `unit_asserted` / `unit_canonical` | TEXT | nullable |
| `nullable_observed` | BOOLEAN | nullable |
| `null_count` | BIGINT | nullable |
| `distinct_count_estimate` | BIGINT | nullable |
| `min_value_json` / `max_value_json` | JSON | nullable |
| `pii_classification` | TEXT | required, default unknown |
| `semantic_roles` | JSON | geography code, date, identifier, amount, etc. |
| `mapping_version` | TEXT | required |

Unique `(table_revision_id, normalized_name)` and `(table_revision_id, source_ordinal)`.

### 8.4 `registry.value_dictionary`

```text
value_dictionary(
  value_dictionary_id UUID PK,
  column_revision_id UUID FK,
  dictionary_name TEXT NULL,
  source_value_json JSON,
  source_label TEXT NULL,
  normalized_value_json JSON NULL,
  reviewed_label TEXT NULL,
  missing_value_kind TEXT NULL,
  sort_order INTEGER NULL,
  source_revision_id UUID NOT NULL
)
```

### 8.5 `registry.schema_change`

```text
schema_change(
  schema_change_id UUID PK,
  asset_id UUID FK,
  from_revision_id UUID FK,
  to_revision_id UUID FK,
  change_type TEXT NOT NULL,
  field_path TEXT NOT NULL,
  before_json JSON,
  after_json JSON,
  breaking BOOLEAN NOT NULL,
  detected_at TIMESTAMPTZ NOT NULL,
  resolution_status TEXT NOT NULL,
  approved_mapping_id UUID NULL
)
```

Change types include add/remove/rename/type/order/description/unit/key/geometry/CRS.

### 8.6 `registry.schema_mapping`

Versioned approved mapping from source schema to canonical schema.

```text
schema_mapping(
  schema_mapping_id UUID PK,
  asset_id UUID FK,
  version INTEGER NOT NULL,
  mapping_spec JSON NOT NULL,
  mapping_hash TEXT NOT NULL,
  effective_from_revision_id UUID NOT NULL,
  effective_to_revision_id UUID NULL,
  approval_status TEXT NOT NULL,
  approved_by UUID NULL,
  approved_at TIMESTAMPTZ NULL,
  UNIQUE(asset_id, version)
)
```

## 9. DANE ANDA/NADA model

### 9.1 `registry.dane_study`

One specialization per DANE/NADA asset.

| Column | Type | Description |
|---|---|---|
| `dane_study_id` | UUID | PK |
| `asset_id` | UUID | unique FK |
| `catalog_id` | TEXT | source ID |
| `collection_code` | TEXT | nullable |
| `study_type` | TEXT | microdata/metadata/time series/geospatial/document/etc. |
| `country` | TEXT | nullable |
| `year_start` / `year_end` | INTEGER | nullable source assertions also retained |
| `unit_of_analysis` | TEXT | nullable |
| `universe` | TEXT | nullable |
| `sampling_procedure` | TEXT | nullable |
| `weighting` | TEXT | nullable |
| `access_class` | TEXT | required |
| `citation_text` | TEXT | nullable |
| `metadata_json_distribution_id` | UUID | nullable |
| `ddi_distribution_id` | UUID | nullable |

Titles, producers, dates, and topics remain assertions because conflicts are expected.

### 9.2 `registry.study_version_relation`

Links operation versions without claiming identical schema.

```text
study_version_relation(
  relation_id UUID PK,
  operation_key TEXT NOT NULL,
  study_asset_id UUID FK,
  predecessor_asset_id UUID NULL,
  period_start DATE NULL,
  period_end DATE NULL,
  comparability_status TEXT NOT NULL,
  comparability_notes TEXT NULL,
  reviewed_by UUID NULL,
  reviewed_at TIMESTAMPTZ NULL
)
```

### 9.3 `registry.study_variable`

| Column | Type | Description |
|---|---|---|
| `study_variable_id` | UUID | PK |
| `dane_study_id` | UUID | FK |
| `source_revision_id` | UUID | FK |
| `file_or_table_ref` | TEXT | nullable |
| `variable_name` | TEXT | exact |
| `variable_label` | TEXT | nullable |
| `question_text` | TEXT | nullable |
| `universe` | TEXT | nullable |
| `concept` | TEXT | nullable |
| `representation_type` | TEXT | nullable |
| `width/decimals` | INTEGER | nullable |
| `is_weight` | BOOLEAN | nullable |
| `pii_classification` | TEXT | required |
| `value_dictionary_id` | UUID | nullable |

### 9.4 `registry.methodology_document`

```text
methodology_document(
  methodology_document_id UUID PK,
  asset_id UUID FK,
  distribution_id UUID FK,
  source_revision_id UUID FK,
  document_role TEXT NOT NULL,
  title_asserted TEXT NULL,
  language TEXT NULL,
  document_date DATE NULL,
  content_sha256 TEXT NOT NULL,
  extracted_text_uri TEXT NULL,
  retrieval_index_status TEXT NOT NULL,
  access_class TEXT NOT NULL
)
```

Document roles include methodology, dictionary, questionnaire, technical sheet, algorithm, legal note, citation, and change log.

### 9.5 `registry.study_access_condition`

```text
study_access_condition(
  study_access_condition_id UUID PK,
  dane_study_id UUID FK,
  source_revision_id UUID FK,
  access_class TEXT NOT NULL,
  terms_text TEXT NULL,
  registration_url TEXT NULL,
  license_id UUID NULL,
  citation_required BOOLEAN NULL,
  redistribution_allowed BOOLEAN NULL,
  external_model_allowed BOOLEAN NOT NULL DEFAULT FALSE,
  reviewed_status TEXT NOT NULL
)
```

## 10. Socrata model

### 10.1 `registry.socrata_view`

| Column | Type | Description |
|---|---|---|
| `socrata_view_id` | UUID | PK |
| `asset_id` | UUID | unique FK |
| `domain` | TEXT | required |
| `view_id` | TEXT | 4x4 ID |
| `view_type` | TEXT | table/map/story/file/measure/derived/etc. |
| `parent_view_id` | TEXT | nullable |
| `publication_stage` | TEXT | nullable |
| `approval_status` | TEXT | nullable |
| `provenance` | TEXT | nullable |
| `api_endpoint` | TEXT | nullable |
| `rows_updated_at` | TIMESTAMPTZ | nullable |
| `metadata_updated_at` | TIMESTAMPTZ | nullable |
| `source_row_count` | BIGINT | nullable |
| `source_column_count` | INTEGER | nullable |
| `system_fields_supported` | BOOLEAN | nullable |
| `soda_version` | TEXT | nullable |

### 10.2 `registry.socrata_column`

```text
socrata_column(
  socrata_column_id UUID PK,
  socrata_view_id UUID FK,
  source_revision_id UUID FK,
  column_id TEXT NULL,
  ordinal INTEGER NOT NULL,
  display_name TEXT NOT NULL,
  field_name TEXT NOT NULL,
  data_type_name TEXT NOT NULL,
  description TEXT NULL,
  format_json JSON NULL,
  flags_json JSON NULL,
  UNIQUE(source_revision_id, field_name)
)
```

### 10.3 `registry.socrata_sync_state`

```text
socrata_sync_state(
  asset_id UUID PK,
  strategy TEXT NOT NULL,
  cursor_field TEXT NULL,
  tie_breaker_field TEXT NULL,
  watermark_json JSON NULL,
  last_complete_revision_id UUID NULL,
  last_incremental_run_id UUID NULL,
  replacement_detection_profile JSON NULL,
  paused BOOLEAN NOT NULL DEFAULT FALSE,
  pause_reason TEXT NULL,
  updated_at TIMESTAMPTZ NOT NULL
)
```

### 10.4 `registry.socrata_replacement_event`

```text
socrata_replacement_event(
  replacement_event_id UUID PK,
  asset_id UUID FK,
  previous_revision_id UUID FK,
  current_revision_id UUID FK,
  updated_fraction NUMERIC(7,6) NULL,
  previous_row_count BIGINT NULL,
  current_row_count BIGINT NULL,
  schema_changed BOOLEAN NOT NULL,
  fingerprint_evidence JSON NOT NULL,
  detected_at TIMESTAMPTZ NOT NULL,
  review_status TEXT NOT NULL
)
```

## 11. Geospatial and territorial model

### 11.1 `geography.geo_service`

```text
geo_service(
  geo_service_id UUID PK,
  asset_id UUID UNIQUE FK,
  service_type TEXT NOT NULL,
  service_path TEXT NOT NULL,
  current_version TEXT NULL,
  capabilities JSON NULL,
  max_record_count INTEGER NULL,
  source_spatial_reference JSON NULL,
  last_edit_at TIMESTAMPTZ NULL
)
```

### 11.2 `geography.geo_layer`

| Column | Type | Description |
|---|---|---|
| `geo_layer_id` | UUID | PK |
| `asset_id` | UUID | unique FK |
| `geo_service_id` | UUID | FK |
| `layer_external_id` | TEXT | required |
| `layer_name` | TEXT | source name |
| `layer_kind` | TEXT | feature layer/table/raster/catalog |
| `geometry_type` | TEXT | nullable |
| `object_id_field` | TEXT | nullable |
| `global_id_field` | TEXT | nullable |
| `max_record_count` | INTEGER | nullable |
| `supports_ids_only` | BOOLEAN | nullable |
| `supports_pagination` | BOOLEAN | nullable |
| `supported_formats` | JSON | nullable |
| `source_crs_id` | UUID | nullable |
| `extent_json` | JSON | nullable |

### 11.3 `geography.crs`

```text
crs(
  crs_id UUID PK,
  authority TEXT NULL,
  authority_code TEXT NULL,
  wkt TEXT NULL,
  projjson JSON NULL,
  axis_order TEXT NULL,
  source_definition JSON NOT NULL,
  UNIQUE(authority, authority_code, wkt)
)
```

### 11.4 `geography.geography_unit`

Stable conceptual territorial/statistical unit.

| Column | Type | Description |
|---|---|---|
| `geography_id` | UUID | PK |
| `public_id` | TEXT | unique |
| `country_code` | TEXT | required |
| `geography_level` | TEXT | department/municipality/etc. |
| `parent_geography_id` | UUID | nullable self-FK |
| `current_preferred_name` | TEXT | convenience projection |
| `status` | TEXT | active/inactive/historical/unknown |
| `created_at` | TIMESTAMPTZ | required |

### 11.5 `geography.geography_identifier`

```text
geography_identifier(
  geography_identifier_id UUID PK,
  geography_id UUID FK,
  identifier_scheme TEXT NOT NULL,
  identifier_value TEXT NOT NULL,
  valid_from DATE NULL,
  valid_to DATE NULL,
  source_revision_id UUID NOT NULL,
  assertion_type TEXT NOT NULL,
  UNIQUE(identifier_scheme, identifier_value, valid_from, geography_id)
)
```

Schemes include DIVIPOLA department, municipality, populated center, ArcGIS source key, and source-specific statistical codes.

### 11.6 `geography.geography_version`

| Column | Type | Description |
|---|---|---|
| `geography_version_id` | UUID | PK |
| `geography_id` | UUID | FK |
| `name` | TEXT | version-specific |
| `parent_geography_version_id` | UUID | nullable |
| `effective_from` / `effective_to` | DATE | nullable |
| `reference_date` | DATE | nullable |
| `source_revision_id` | UUID | required |
| `administrative_status` | TEXT | nullable |
| `review_status` | TEXT | required |

### 11.7 `geography.geometry_revision`

Analytical geometry is stored in DuckLake using DuckDB spatial `GEOMETRY` values and exported as versioned GeoParquet with explicit CRS/provenance metadata. `catalog.sqlite` stores geometry revision metadata and object/table references, not the geometry body.

```text
geometry_revision(
  geometry_revision_id UUID PK,
  geography_version_id UUID NULL,
  geo_layer_id UUID NULL,
  source_revision_id UUID NOT NULL,
  source_record_id TEXT NOT NULL,
  source_crs_id UUID NULL,
  normalized_crs_code TEXT NOT NULL DEFAULT 'EPSG:4326',
  source_geometry_uri TEXT NULL,
  geometry GEOMETRY NULL,
  geometry_type TEXT NOT NULL,
  is_valid BOOLEAN NOT NULL,
  repair_applied BOOLEAN NOT NULL DEFAULT FALSE,
  repair_method TEXT NULL,
  area_source DOUBLE PRECISION NULL,
  area_normalized_m2 DOUBLE PRECISION NULL,
  row_hash TEXT NOT NULL
)
```

### 11.8 `geography.geography_crosswalk`

```text
geography_crosswalk(
  geography_crosswalk_id UUID PK,
  from_geography_version_id UUID FK,
  to_geography_version_id UUID FK,
  relation_type TEXT NOT NULL,
  weight_population NUMERIC NULL,
  weight_area NUMERIC NULL,
  overlap_fraction NUMERIC NULL,
  method TEXT NOT NULL,
  source_revision_id UUID NULL,
  review_status TEXT NOT NULL,
  UNIQUE(from_geography_version_id, to_geography_version_id, method)
)
```

Relation types include same, split, merge, renamed, parent-change, boundary-change, approximate.

### 11.9 `geography.record_geography_link`

Links a source record to a resolved geography without overwriting source codes/names.

```text
record_geography_link(
  table_revision_id UUID,
  source_record_id TEXT,
  geography_version_id UUID,
  resolution_method TEXT,
  confidence NUMERIC(5,4),
  review_status TEXT,
  source_code TEXT NULL,
  source_name TEXT NULL,
  PRIMARY KEY(table_revision_id, source_record_id, geography_version_id)
)
```

## 12. Quality and review model

### 12.1 `quality.quality_rule`

```text
quality_rule(
  quality_rule_id UUID PK,
  code TEXT NOT NULL,
  version INTEGER NOT NULL,
  name TEXT NOT NULL,
  scope TEXT NOT NULL,
  severity TEXT NOT NULL,
  implementation_ref TEXT NOT NULL,
  parameter_schema JSON NOT NULL,
  requires_human_review BOOLEAN NOT NULL,
  effective_from TIMESTAMPTZ NOT NULL,
  effective_to TIMESTAMPTZ NULL,
  owner TEXT NOT NULL,
  UNIQUE(code, version)
)
```

### 12.2 `quality.quality_result`

| Column | Type | Description |
|---|---|---|
| `quality_result_id` | UUID | PK |
| `quality_rule_id` | UUID | FK |
| `pipeline_run_id` | UUID | FK |
| `asset_id` / `source_revision_id` | UUID | target |
| `table_revision_id` / `column_revision_id` | UUID | nullable target |
| `passed` | BOOLEAN | required |
| `severity` | TEXT | snapshot from rule/override |
| `observed_value_json` | JSON | nullable |
| `expected_value_json` | JSON | nullable |
| `evidence_json` | JSON | required |
| `evaluated_at` | TIMESTAMPTZ | required |
| `blocking` | BOOLEAN | required |

### 12.3 `quality.quality_anomaly`

```text
quality_anomaly(
  anomaly_id UUID PK,
  anomaly_code TEXT NOT NULL,
  asset_id UUID FK,
  source_revision_id UUID NULL,
  quality_result_id UUID NULL,
  field_path TEXT NULL,
  severity TEXT NOT NULL,
  confidence NUMERIC(5,4) NULL,
  source_value_json JSON NULL,
  compared_value_json JSON NULL,
  evidence_json JSON NOT NULL,
  current_status TEXT NOT NULL,
  assigned_to UUID NULL,
  first_detected_at TIMESTAMPTZ NOT NULL,
  last_detected_at TIMESTAMPTZ NOT NULL,
  resolved_at TIMESTAMPTZ NULL
)
```

### 12.4 `quality.review_decision`

Append-only decisions:

```text
review_decision(
  review_decision_id UUID PK,
  anomaly_id UUID NULL,
  entity_resolution_candidate_id UUID NULL,
  schema_change_id UUID NULL,
  decision_type TEXT NOT NULL,
  decision_value_json JSON NULL,
  rationale TEXT NOT NULL,
  reviewer_user_id UUID NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  supersedes_decision_id UUID NULL
)
```

A later decision supersedes but does not delete the earlier one.

### 12.5 `quality.policy_exception`

```text
policy_exception(
  policy_exception_id UUID PK,
  scope_type TEXT NOT NULL,
  scope_id UUID NOT NULL,
  policy_code TEXT NOT NULL,
  reason TEXT NOT NULL,
  approved_by UUID NOT NULL,
  approved_at TIMESTAMPTZ NOT NULL,
  expires_at TIMESTAMPTZ NOT NULL,
  status TEXT NOT NULL
)
```

Exceptions cannot disable raw evidence, secret, or restricted-data release gates without designated higher approval.

## 13. Entity, fact, and relationship model

### 13.1 `entities.entity`

| Column | Type | Description |
|---|---|---|
| `entity_id` | UUID | PK |
| `public_id` | TEXT | unique |
| `entity_type` | TEXT | legal_entity, public_body, person, asset, project, contract, location, other |
| `preferred_name` | TEXT | reviewed projection |
| `jurisdiction` | TEXT | nullable |
| `status` | TEXT | active/inactive/unknown/merged |
| `merged_into_entity_id` | UUID | nullable; approved only |
| `created_at` / `updated_at` | TIMESTAMPTZ | required |

Natural-person entity creation is policy-controlled and not enabled merely because a name appears in a source.

### 13.2 `entities.entity_identifier`

```text
entity_identifier(
  entity_identifier_id UUID PK,
  entity_id UUID FK,
  identifier_type TEXT NOT NULL,
  identifier_value_ciphertext BLOB NULL,
  identifier_value_hash TEXT NOT NULL,
  display_mask TEXT NOT NULL,
  issuer TEXT NULL,
  country_code TEXT NULL,
  valid_from DATE NULL,
  valid_to DATE NULL,
  source_revision_id UUID NOT NULL,
  assertion_type TEXT NOT NULL,
  review_status TEXT NOT NULL,
  UNIQUE(identifier_type, identifier_value_hash, entity_id)
)
```

Public legal-entity identifiers may have a display policy; personal identifiers are encrypted/tokenized and normally masked or excluded.

### 13.3 `entities.entity_name`

```text
entity_name(
  entity_name_id UUID PK,
  entity_id UUID FK,
  name TEXT NOT NULL,
  normalized_name TEXT NOT NULL,
  name_type TEXT NOT NULL,
  language TEXT NULL,
  valid_from DATE NULL,
  valid_to DATE NULL,
  source_revision_id UUID NOT NULL,
  assertion_type TEXT NOT NULL,
  confidence NUMERIC(5,4) NULL,
  review_status TEXT NOT NULL
)
```

### 13.4 `entities.source_record_entity_link`

```text
source_record_entity_link(
  source_record_entity_link_id UUID PK,
  table_revision_id UUID NOT NULL,
  source_record_id TEXT NOT NULL,
  entity_id UUID FK,
  link_role TEXT NOT NULL,
  resolution_method TEXT NOT NULL,
  confidence NUMERIC(5,4) NOT NULL,
  review_status TEXT NOT NULL,
  evidence_features JSON NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  UNIQUE(table_revision_id, source_record_id, entity_id, link_role)
)
```

### 13.5 `entities.entity_resolution_candidate`

```text
entity_resolution_candidate(
  candidate_id UUID PK,
  source_record_ref JSON NOT NULL,
  candidate_entity_id UUID FK,
  model_or_rule_version TEXT NOT NULL,
  feature_values JSON NOT NULL,
  score NUMERIC(5,4) NOT NULL,
  explanation JSON NOT NULL,
  proposed_action TEXT NOT NULL,
  review_status TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
)
```

### 13.6 `entities.fact_type`

Defines a typed fact vocabulary.

```text
fact_type(
  fact_type_id UUID PK,
  code TEXT UNIQUE,
  name TEXT,
  subject_entity_types JSON,
  value_schema JSON,
  unit_policy JSON,
  temporal_policy JSON,
  privacy_classification TEXT,
  owner TEXT,
  version INTEGER
)
```

### 13.7 `entities.fact_assertion`

| Column | Type | Description |
|---|---|---|
| `fact_assertion_id` | UUID | PK |
| `entity_id` | UUID | subject |
| `fact_type_id` | UUID | typed predicate |
| `value_json` | JSON | value or object ref |
| `unit` | TEXT | nullable |
| `observation_start/end` | DATE/TIMESTAMPTZ | nullable |
| `effective_from/to` | DATE/TIMESTAMPTZ | nullable |
| `source_revision_id` | UUID | required |
| `source_record_ref` | JSON | required |
| `assertion_type` | TEXT | source/derived/reviewed |
| `confidence` | NUMERIC(5,4) | nullable |
| `quality_status` | TEXT | required |
| `review_status` | TEXT | required |
| `row_hash` | TEXT | required |

Contradictory facts are permitted and surfaced; a preferred fact projection applies explicit policy.

### 13.8 `entities.relationship_type`

```text
relationship_type(
  relationship_type_id UUID PK,
  code TEXT UNIQUE,
  name TEXT,
  subject_types JSON,
  object_types JSON,
  directional BOOLEAN,
  symmetric BOOLEAN,
  privacy_classification TEXT,
  version INTEGER,
  owner TEXT
)
```

### 13.9 `entities.relationship`

```text
relationship(
  relationship_id UUID PK,
  subject_entity_id UUID FK,
  relationship_type_id UUID FK,
  object_entity_id UUID FK,
  effective_from DATE NULL,
  effective_to DATE NULL,
  current_status TEXT NOT NULL,
  confidence NUMERIC(5,4) NULL,
  review_status TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  CHECK(subject_entity_id <> object_entity_id OR relationship_type_allows_self)
)
```

### 13.10 `entities.relationship_evidence`

```text
relationship_evidence(
  relationship_evidence_id UUID PK,
  relationship_id UUID FK,
  source_revision_id UUID NOT NULL,
  source_record_ref JSON NOT NULL,
  evidence_text TEXT NULL,
  assertion_type TEXT NOT NULL,
  confidence NUMERIC(5,4) NULL,
  observed_at TIMESTAMPTZ NULL,
  created_at TIMESTAMPTZ NOT NULL
)
```

A relationship is not shown as approved unless at least one accessible evidence record exists.

## 14. Metrics and analytical results

### 14.1 `metrics.metric_definition`

```text
metric_definition(
  metric_definition_id UUID PK,
  code TEXT UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL,
  owner TEXT NOT NULL,
  domain TEXT NOT NULL,
  default_unit TEXT NULL,
  allowed_geography_levels JSON,
  sensitivity_class TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
)
```

### 14.2 `metrics.metric_version`

| Column | Type | Description |
|---|---|---|
| `metric_version_id` | UUID | PK |
| `metric_definition_id` | UUID | FK |
| `version` | INTEGER | required |
| `definition` | TEXT | exact methodological definition |
| `numerator_definition` / `denominator_definition` | TEXT | nullable |
| `methodology_document_ids` | JSON/association table | source refs |
| `effective_from/to` | DATE | nullable |
| `comparability_group` | TEXT | nullable |
| `approval_status` | TEXT | draft/approved/retired |
| `approved_by/at` | UUID/TIMESTAMPTZ | nullable |
| `definition_hash` | TEXT | required |

Unique `(metric_definition_id, version)`.

### 14.3 `metrics.query_artifact`

```text
query_artifact(
  query_artifact_id UUID PK,
  metric_version_id UUID NULL,
  code_ref TEXT NOT NULL,
  query_language TEXT NOT NULL,
  parameter_schema JSON NOT NULL,
  normalized_query TEXT NOT NULL,
  query_hash TEXT NOT NULL,
  git_commit TEXT NOT NULL,
  approval_status TEXT NOT NULL,
  approved_by UUID NULL,
  approved_at TIMESTAMPTZ NULL
)
```

### 14.4 `metrics.metric_observation`

DuckLake fact table:

```text
metric_observation(
  metric_version_id VARCHAR NOT NULL,
  geography_version_id VARCHAR NULL,
  entity_id VARCHAR NULL,
  observation_start DATE NULL,
  observation_end DATE NULL,
  value_decimal DECIMAL(38, 12) NULL,
  value_double DOUBLE NULL,
  value_text VARCHAR NULL,
  unit VARCHAR NOT NULL,
  estimate_status VARCHAR NOT NULL,
  standard_error DOUBLE NULL,
  lower_bound DOUBLE NULL,
  upper_bound DOUBLE NULL,
  source_revision_ids VARCHAR[] NOT NULL,
  query_artifact_id VARCHAR NOT NULL,
  query_result_hash VARCHAR NOT NULL,
  computed_at TIMESTAMPTZ NOT NULL,
  pipeline_run_id VARCHAR NOT NULL,
  quality_status VARCHAR NOT NULL
)
```

Exactly one of `value_decimal`, `value_double`, or `value_text` is populated according to the metric contract. The table contract defines sort/partition strategy from measured access patterns, not warehouse-specific clustering syntax.

### 14.5 `metrics.query_execution`

```text
query_execution(
  query_execution_id UUID PK,
  query_artifact_id UUID FK,
  parameters JSON NOT NULL,
  parameter_hash TEXT NOT NULL,
  source_revision_ids JSON NOT NULL,
  started_at / completed_at TIMESTAMPTZ,
  row_count BIGINT,
  result_uri TEXT NULL,
  result_hash TEXT,
  bytes_processed BIGINT NULL,
  status TEXT NOT NULL,
  pipeline_run_id UUID NULL
)
```

## 15. Reports, claims, and evidence

### 15.1 `reports.report_template`

```text
report_template(
  report_template_id UUID PK,
  code TEXT UNIQUE,
  name TEXT,
  version INTEGER,
  template_ref TEXT,
  parameter_schema JSON,
  required_metric_versions JSON,
  approval_required BOOLEAN,
  owner TEXT,
  status TEXT,
  template_hash TEXT
)
```

### 15.2 `reports.report_run`

| Column | Type | Description |
|---|---|---|
| `report_run_id` | UUID | PK |
| `tenant_id` | UUID | nullable for global/system report |
| `report_template_id` | UUID | FK |
| `template_version` | INTEGER | pinned |
| `parameters` | JSON | redacted where required |
| `source_revision_ids` | JSON | pinned |
| `metric_version_ids` | JSON | pinned |
| `query_execution_ids` | JSON | pinned |
| `git_commit` | TEXT | pinned |
| `agent_run_id` | UUID | nullable |
| `status` | TEXT | draft/verified/approved/certified/rejected |
| `generated_at` | TIMESTAMPTZ | nullable |
| `approved_by/at` | UUID/TIMESTAMPTZ | nullable |
| `artifact_manifest_uri` | TEXT | nullable |
| `artifact_hash` | TEXT | nullable |

### 15.3 `reports.report_claim`

```text
report_claim(
  report_claim_id UUID PK,
  report_run_id UUID FK,
  claim_order INTEGER NOT NULL,
  claim_type TEXT NOT NULL,
  statement TEXT NOT NULL,
  structured_value JSON NULL,
  material BOOLEAN NOT NULL,
  verification_status TEXT NOT NULL,
  verification_detail JSON NULL,
  created_at TIMESTAMPTZ NOT NULL
)
```

Claim types: source_fact, computed_metric, interpretation, analyst_note, legal_conclusion, caveat.

### 15.4 `reports.claim_evidence`

```text
claim_evidence(
  claim_evidence_id UUID PK,
  report_claim_id UUID FK,
  evidence_type TEXT NOT NULL,
  source_revision_id UUID NULL,
  query_execution_id UUID NULL,
  methodology_document_id UUID NULL,
  fact_assertion_id UUID NULL,
  relationship_evidence_id UUID NULL,
  evidence_locator JSON NULL,
  relevance_note TEXT NULL,
  UNIQUE(report_claim_id, evidence_type, source_revision_id, query_execution_id, methodology_document_id)
)
```

Every material source_fact/computed_metric claim requires at least one evidence row and `verification_status=verified` before certification.

### 15.5 `reports.report_artifact`

```text
report_artifact(
  report_artifact_id UUID PK,
  report_run_id UUID FK,
  format TEXT NOT NULL,
  object_uri TEXT NOT NULL,
  media_type TEXT NOT NULL,
  size_bytes BIGINT NOT NULL,
  sha256 TEXT NOT NULL,
  generated_at TIMESTAMPTZ NOT NULL,
  renderer_name/version TEXT NOT NULL
)
```

## 16. Cases, watchlists, and collaboration

### 16.1 `cases.case`

```text
case_record(
  case_id UUID PK,
  tenant_id UUID FK,
  case_number TEXT,
  title TEXT,
  purpose_code TEXT,
  status TEXT,
  risk_classification TEXT NULL,
  owner_user_id UUID,
  opened_at TIMESTAMPTZ,
  closed_at TIMESTAMPTZ NULL,
  retention_policy_id UUID,
  UNIQUE(tenant_id, case_number)
)
```

### 16.2 `cases.case_subject`

```text
case_subject(
  case_subject_id UUID PK,
  case_id UUID FK,
  entity_id UUID NULL,
  geography_id UUID NULL,
  asset_id UUID NULL,
  subject_role TEXT,
  added_by UUID,
  added_at TIMESTAMPTZ
)
```

### 16.3 `cases.case_note`

Append-only versions or full history.

```text
case_note(
  case_note_id UUID PK,
  case_id UUID FK,
  author_user_id UUID,
  note_type TEXT,
  content TEXT,
  supersedes_note_id UUID NULL,
  created_at TIMESTAMPTZ
)
```

### 16.4 `cases.watchlist` and `watchlist_item`

```text
watchlist(
  watchlist_id UUID PK,
  tenant_id UUID FK,
  name TEXT,
  monitoring_policy_id UUID,
  status TEXT,
  created_by UUID,
  created_at TIMESTAMPTZ
)

watchlist_item(
  watchlist_item_id UUID PK,
  watchlist_id UUID FK,
  entity_id UUID NULL,
  asset_id UUID NULL,
  geography_id UUID NULL,
  added_at TIMESTAMPTZ,
  UNIQUE(watchlist_id, entity_id, asset_id, geography_id)
)
```

### 16.5 `cases.watchlist_hit`

```text
watchlist_hit(
  watchlist_hit_id UUID PK,
  watchlist_item_id UUID FK,
  event_type TEXT,
  event_ref JSON,
  previous_value JSON NULL,
  current_value JSON NULL,
  severity TEXT,
  detected_at TIMESTAMPTZ,
  review_status TEXT,
  reviewed_by UUID NULL,
  reviewed_at TIMESTAMPTZ NULL
)
```

A hit is a change signal, not an adverse conclusion.

## 17. Identity and authorization model

### 17.1 `identity.tenant`

```text
tenant(
  tenant_id UUID PK,
  public_id TEXT UNIQUE,
  name TEXT,
  status TEXT,
  data_region TEXT,
  policy_profile_id UUID,
  created_at TIMESTAMPTZ
)
```

### 17.2 `identity.app_user`

```text
app_user(
  user_id UUID PK,
  external_identity_subject TEXT UNIQUE,
  email_normalized TEXT,
  display_name TEXT,
  status TEXT,
  created_at TIMESTAMPTZ,
  last_login_at TIMESTAMPTZ NULL
)
```

### 17.3 `identity.membership`, `role`, `permission`

Use normalized RBAC with optional attribute/purpose checks.

```text
membership(tenant_id, user_id, role_id, status, valid_from, valid_to)
role(role_id, code, name, tenant_scoped)
permission(permission_id, code, description)
role_permission(role_id, permission_id)
```

### 17.4 `identity.api_client`

```text
api_client(
  api_client_id UUID PK,
  tenant_id UUID FK,
  name TEXT,
  client_id TEXT UNIQUE,
  secret_hash TEXT,
  allowed_scopes JSON,
  rate_limit_policy_id UUID,
  status TEXT,
  created_at TIMESTAMPTZ,
  rotated_at TIMESTAMPTZ NULL
)
```

No raw API secret is stored after issuance.

## 18. Agent model

### 18.1 `agent.agent_run`

```text
agent_run(
  agent_run_id UUID PK,
  tenant_id UUID NULL,
  user_id UUID NULL,
  purpose_code TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  policy_version TEXT NOT NULL,
  started_at / completed_at TIMESTAMPTZ,
  status TEXT,
  input_token_count BIGINT NULL,
  output_token_count BIGINT NULL,
  cost_estimate NUMERIC NULL,
  final_output_hash TEXT NULL,
  report_run_id UUID NULL
)
```

Prompts containing restricted content are not stored verbatim unless a separately approved secure retention policy exists. Store hashes and redacted audit excerpts by default.

### 18.2 `agent.tool_call`

```text
tool_call(
  tool_call_id UUID PK,
  agent_run_id UUID FK,
  sequence INTEGER,
  tool_name TEXT,
  tool_version TEXT,
  input_redacted JSON,
  input_hash TEXT,
  output_ref TEXT NULL,
  output_hash TEXT NULL,
  evidence_refs JSON NULL,
  started_at / completed_at TIMESTAMPTZ,
  status TEXT,
  error_code TEXT NULL,
  row_count BIGINT NULL,
  bytes_returned BIGINT NULL
)
```

## 19. Policy, license, and privacy model

### 19.1 `policy.license`

```text
license(
  license_id UUID PK,
  canonical_name TEXT,
  canonical_url TEXT NULL,
  spdx_id TEXT NULL,
  redistribution_allowed BOOLEAN NULL,
  commercial_use_allowed BOOLEAN NULL,
  attribution_required BOOLEAN NULL,
  derivative_rules TEXT NULL,
  review_status TEXT,
  created_at TIMESTAMPTZ
)
```

### 19.2 `policy.license_assertion`

Preserves malformed or conflicting source values.

```text
license_assertion(
  license_assertion_id UUID PK,
  asset_id UUID FK,
  distribution_id UUID NULL,
  source_revision_id UUID,
  source_text TEXT NULL,
  source_url TEXT NULL,
  normalized_license_id UUID NULL,
  assertion_type TEXT,
  confidence NUMERIC(5,4),
  review_status TEXT
)
```

### 19.3 `policy.data_policy`

```text
data_policy(
  data_policy_id UUID PK,
  code TEXT UNIQUE,
  access_class TEXT,
  may_snapshot BOOLEAN,
  may_transform BOOLEAN,
  may_expose_api BOOLEAN,
  may_export BOOLEAN,
  may_send_external_model BOOLEAN,
  identifier_display_policy JSON,
  retention_policy_id UUID,
  approval_requirements JSON,
  version INTEGER,
  effective_from TIMESTAMPTZ,
  effective_to TIMESTAMPTZ NULL
)
```

### 19.4 `policy.field_classification`

```text
field_classification(
  field_classification_id UUID PK,
  column_revision_id UUID NULL,
  fact_type_id UUID NULL,
  classification TEXT NOT NULL,
  basis TEXT NOT NULL,
  rule_or_reviewer_ref TEXT,
  display_policy TEXT NOT NULL,
  export_policy TEXT NOT NULL,
  external_model_policy TEXT NOT NULL,
  created_at TIMESTAMPTZ
)
```

## 20. Audit model

### 20.1 `audit.audit_event`

Append-only, tamper-evident storage policy.

```text
audit_event(
  audit_event_id UUID PK,
  occurred_at TIMESTAMPTZ NOT NULL,
  tenant_id UUID NULL,
  actor_type TEXT NOT NULL,
  actor_id TEXT NULL,
  action TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id TEXT NOT NULL,
  purpose_code TEXT NULL,
  request_id TEXT NULL,
  source_ip_hash TEXT NULL,
  before_hash TEXT NULL,
  after_hash TEXT NULL,
  metadata_redacted JSON,
  previous_event_hash TEXT NULL,
  event_hash TEXT NOT NULL
)
```

Audit events include sensitive search, export, access classification change, schema approval, entity merge, anomaly decision, report approval/certification, secret rotation reference, and data-policy exception.

## 21. Search projection model

### 21.1 Canonical `silver.document_chunk`

DuckLake is the canonical structured source for searchable document chunks:

```text
document_chunk(
  chunk_id VARCHAR NOT NULL,
  object_type VARCHAR NOT NULL,
  object_id VARCHAR NOT NULL,
  tenant_id VARCHAR NULL,
  source_asset_id VARCHAR NOT NULL,
  source_revision_id VARCHAR NOT NULL,
  document_id VARCHAR NOT NULL,
  chunk_ordinal INTEGER NOT NULL,
  start_offset BIGINT NULL,
  end_offset BIGINT NULL,
  title VARCHAR NULL,
  text VARCHAR NOT NULL,
  alternate_titles VARCHAR[] NOT NULL,
  publisher_names VARCHAR[] NOT NULL,
  tags VARCHAR[] NOT NULL,
  geography_ids VARCHAR[] NOT NULL,
  source_system_codes VARCHAR[] NOT NULL,
  access_class VARCHAR NOT NULL,
  quality_flags VARCHAR[] NOT NULL,
  language VARCHAR NULL,
  evidence_ref_json JSON NOT NULL,
  text_hash VARCHAR NOT NULL,
  embedding_model VARCHAR NULL,
  projection_version VARCHAR NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
)
```

### 21.2 Lance snapshot

The Lance table uses the canonical chunk columns plus:

```text
embedding                 fixed-size float vector when enabled
fts/index metadata        generated by the owning P16 build
snapshot_id               immutable build identifier
```

Publication rules:

1. build a complete versioned snapshot;
2. persist schema/model/source-revision/row-count/checksum manifest;
3. validate lexical, vector, hybrid, access-filter, and evidence-resolution probes;
4. update the P04 current pointer atomically;
5. retain the prior good pointer for rollback.

Tenant/access predicates are applied before ranking/result release. Lance is never the only holder of source revision or evidence lineage.

## 22. DuckLake and Parquet row contracts

### 22.1 Bronze system columns

Every bronze row:

```text
_source_asset_id VARCHAR NOT NULL
_source_revision_id VARCHAR NOT NULL
_source_record_id VARCHAR NOT NULL
_source_updated_at TIMESTAMPTZ NULL
_ingested_at TIMESTAMPTZ NOT NULL
_pipeline_run_id VARCHAR NOT NULL
_source_row_hash VARCHAR NOT NULL
_source_file_path VARCHAR NULL
_source_row_number BIGINT NULL
_parse_warning_codes VARCHAR[]
```

### 22.2 Silver quality columns

```text
_record_status VARCHAR NOT NULL
_quality_status VARCHAR NOT NULL
_quality_anomaly_ids VARCHAR[]
_geography_resolution_status VARCHAR NULL
_entity_resolution_status VARCHAR NULL
_schema_mapping_id VARCHAR NOT NULL
_normalized_at TIMESTAMPTZ NOT NULL
```

### 22.3 Gold provenance columns

```text
_provenance_source_revision_ids VARCHAR[] NOT NULL
_provenance_query_artifact_id VARCHAR NULL
_provenance_result_hash VARCHAR NULL
_provenance_metric_version_id VARCHAR NULL
_valid_from TIMESTAMPTZ NULL
_valid_to TIMESTAMPTZ NULL
_approved_at TIMESTAMPTZ NULL
_approval_ref VARCHAR NULL
```

## 23. Example source manifest

```json
{
  "asset_id": "018f...",
  "external_id": "gdxc-w37w",
  "source_system": "DATOS_GOV_CO",
  "canonical_url": "https://www.datos.gov.co/d/gdxc-w37w",
  "retrieved_at": "2026-08-13T20:10:00Z",
  "source_updated_at": "2025-01-24T20:44:32Z",
  "http": {
    "status": 200,
    "etag": null,
    "last_modified": null,
    "content_type": "text/csv"
  },
  "content": {
    "sha256": "...",
    "size_bytes": 123456,
    "row_count_source": 8161,
    "row_count_parsed": 8161,
    "schema_hash": "..."
  },
  "policy": {
    "access_class": "OPEN_PUBLIC",
    "materialization_tier": 1,
    "license_assertion_id": "..."
  },
  "software": {
    "connector": "govcol-socrata",
    "connector_version": "0.1.0",
    "parser": "pyarrow-csv",
    "parser_version": "...",
    "git_commit": "...",
    "pipeline_run_id": "..."
  },
  "objects": {
    "raw_uri": "s3://<private-bucket>/raw/sha256/ab/cd/<hash>/source.csv",
    "manifest_uri": "s3://<private-bucket>/manifests/assets/<asset_id>/revisions/<revision_id>.json"
  }
}
```

Values are illustrative; runtime manifests use the live source.

## 24. Example preferred-assertion query

Conceptual SQL:

```sql
WITH ranked AS (
  SELECT
    asset_id,
    field_path,
    value_json,
    asset_assertion_id,
    assertion_type,
    confidence,
    ROW_NUMBER() OVER (
      PARTITION BY asset_id, field_path
      ORDER BY
        CASE assertion_type
          WHEN 'REVIEWED' THEN 1
          WHEN 'DERIVED' THEN 2
          WHEN 'SOURCE' THEN 3
          ELSE 4
        END,
        COALESCE(confidence, 0) DESC,
        created_at DESC
    ) AS preference_rank
  FROM registry.asset_assertion
  WHERE valid_to IS NULL OR valid_to > now()
)
SELECT *
FROM ranked
WHERE preference_rank = 1;
```

The API returns both `value_json` and `asset_assertion_id` so the selection remains auditable.

## 25. Retention and deletion semantics

- `source_revision`, raw objects, manifests, report artifacts, and audit events follow retention policy and are never casually hard-deleted.
- Source disappearance creates `MISSING_UPSTREAM`, not deletion.
- Corrections create new assertions/decisions.
- Entity merge is reversible through merge history; evidence remains attached to original entities.
- Data-subject or legal deletion requests are executed through a reviewed policy workflow that records scope, legal basis, affected projections, and tombstones where required.
- Derived tables are rebuildable and may be truncated/recreated by pipeline policy.
- Expired tenant content follows tenant retention policy while global public-source evidence follows platform/source policy.

## 26. Partitioning, sorting, compaction, and indexing guidance

### SQLite

- Create B-tree indexes for declared foreign-key lookups, tenant predicates, idempotency keys, active/current states, and time-ordered operational queues.
- Use partial indexes for open anomalies, active watchlists, unresolved candidates, current assertions, and incomplete requests when the query is demonstrated.
- Use SQLite FTS5 only for small structured catalog projections when it materially improves exact/local search; Lance remains the document/vector projection.
- Keep JSON payloads bounded; promote frequently filtered fields into typed columns.
- Run `ANALYZE` after release migrations/data loads when justified and verify query plans for critical paths.
- Do not use one SQLite file for multiple write owners.

### DuckLake, Parquet, and GeoParquet

- Choose partition columns from observed scan pruning patterns, generally source/date/domain partitions rather than high-cardinality row identifiers.
- Sort or cluster output batches by frequently joined/filtered IDs only when benchmarks show benefit.
- Target bounded Parquet files and row groups; compact pathological tiny files through a scheduled serialized asset.
- Keep core join keys scalar and typed. Use `LIST`/`STRUCT` for immutable nested evidence only when it reduces complexity without hiding keys.
- Treat logical PK/FK/unique/domain constraints as pipeline contract checks and release gates where the physical lake catalog does not enforce them.
- Preserve geometry CRS, encoding, bounding-box, source-revision, and row-hash metadata in GeoParquet outputs.
- Expose stable approved views to API/query consumers; never bind them directly to an unstable bronze table.

### Lance

- Partition/build snapshots by declared document corpus or access boundary only when measured size/query behavior requires it.
- Build indexes in a staging snapshot, validate, then publish by pointer.
- Record embedding model, dimensions, normalization, chunk contract, source revisions, and index parameters in the snapshot manifest.
- Rebuild or compact under P16/P21 ownership; API readers never mutate the index.

## 27. Data contracts and compatibility

Each curated table/view has:

```text
owner
description
primary/unique key
column types and descriptions
nullability
accepted domains
privacy classification
source dependencies
freshness expectation
quality checks
backward-compatibility policy
```

Breaking changes require a new contract version or a coordinated migration. The API never binds directly to an unstable bronze table.

## 28. Model release gates

The data model is ready for R1 when:

- every source resource can be represented even if unsupported or metadata-only;
- every materialized byte maps to a source revision and manifest;
- source, normalized, and reviewed values are distinguishable;
- DANE study packages, Socrata views, geospatial layers, and generic files fit without ad hoc columns in unrelated tables;
- geography is versioned and code-based;
- entity links and relationships retain evidence and review state;
- metrics and report claims pin revisions and query artifacts;
- access class and field classification control API/export/model egress;
- append-only decisions and audit events reconstruct important changes;
- acceptance fixtures validate constraints and provenance end to end.


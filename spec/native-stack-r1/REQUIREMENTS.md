# REQUIREMENTS.md

## Colombian Public Data Intelligence Platform — First Release

| Field | Value |
|---|---|
| Status | Proposed release baseline |
| Research cut-off | 2026-08-13, America/Bogota |
| Primary source scope | DANE, `datos.gov.co`/Socrata, DANE geospatial services, DANE-linked and federated resources |
| Release principle | Complete discovery and classification; selective, policy-controlled materialization |
| Intended readers | Product, data engineering, platform engineering, compliance/privacy, QA, design |
| Fixed implementation stack | Cloudflare, Nginx, FastAPI, Dagster, Polars/PyArrow, DuckDB/DuckLake, Parquet/GeoParquet, Lance, SQLite, SQLGlot, OpenAI Agents SDK, Jinja2/WeasyPrint, Hetzner, Tailscale, Docker Compose/systemd |

## 1. Executive decision

The first release will be an evidence-first Colombian public-data intelligence platform. It combines four product ideas without copying any one of them:

1. **Auditable due-diligence workflow:** evidence-backed profiles, case notes, monitoring, review status, and reproducible reports.
2. **Data extraction and OSINT infrastructure:** protocol-aware discovery, connectors, source change detection, and agent-assisted research.
3. **Official-statistics rigor:** DANE methodology, data dictionaries, statistical periods, territorial context, quality controls, and explicit caveats.
4. **Cross-source relationship intelligence:** entities, identifiers, relationships, facts, geographic links, and source evidence represented as a graph-shaped model.

The release is not a simple Socrata downloader and not a generic dashboard. It is a governed catalog, ingestion, evidence, analysis, and reporting system.

The LLM is not the ETL engine. Downloads, checksums, parsing, type conversion, joins, validation, calculations, access control, and publication are deterministic. An agent may search approved metadata, retrieve methodology, call read-only analytical tools, explain anomalies, and draft a report, but it may not invent facts, alter raw evidence, or publish autonomously.

## 2. Meaning of “get it all”

“All” is a measurable coverage objective, not a promise to copy every accessible byte every night.

The release must achieve:

- **100% discovery** of every resource reachable through the approved catalog and service surfaces at scan time.
- **100% classification** by protocol, publisher, access class, content type, geography, and ingestion status.
- **100% status assignment**: materialized, scheduled, on-demand, metadata-only, restricted, unsupported, broken, or under review.
- **Zero silent omissions**. Every failed or unsupported resource must produce a coverage record and an actionable reason.

Materialization is tiered:

| Tier | Meaning | First-release behavior |
|---|---|---|
| Tier 0 | Catalog-complete | Every discovered resource is registered, classified, monitored, and searchable. |
| Tier 1 | Fully managed | High-value and safe machine-readable resources are snapshotted, normalized, quality-checked, and refreshed. |
| Tier 2 | On demand | Very large, low-use, or historical resources are retained in the catalog and materialized when requested or prioritized. |
| Tier 3 | Metadata/document lane | Restricted, licensed, broken, unstructured, interactive-only, or unsupported resources remain discoverable with a resolution queue. |

A coverage claim must always include the source surface, scan timestamp, scanner version, discovered count, successfully classified count, inaccessible count, and unresolved count.

## 3. Planning-time source scan baseline

The following figures are planning baselines, not permanent constants. Acceptance tests compare the platform against the live source at each scan.

| Source surface | Observed baseline | First-release implication |
|---|---:|---|
| National portal inventory, Socrata view `i722-g5xp` | 8,760 resources and 54 metadata columns; portal page updated 2026-07-28 | Use this view as the primary national catalog spine, then inspect every referenced asset independently. |
| DANE Central Data Catalog / ANDA-NADA | 570 statistical operations | Enumerate every catalog entry, machine metadata representation, related material, distribution, and access condition. |
| DANE ArcGIS REST root | 77 folders and 5 services at root; ArcGIS 11.3 observed | Recursively enumerate folders, services, layers, tables, capabilities, object-ID fields, record limits, and spatial references. |
| DANE web and thematic pages | Multiple thematic pages, historical annexes, query systems, classifications, concepts, publications, and downloadable files | Add a DANE web discovery lane; do not assume ANDA and ArcGIS contain the entire DANE publication surface. |
| Mandatory open-data publication model | National portal now includes federated-by-URL resources from entity transparency sections | Resolve and classify external links; the portal is not the authoritative archive for every resource. |

### 3.1 Source families in scope

The scanner registry must support at least these families:

1. **Socrata catalog and native datasets**
   - Portal inventory and asset metadata.
   - SODA 3 query/export.
   - SODA 2 compatibility where required.
   - Derived views, maps, stories, files, external links, and parent/child relationships.

2. **DANE ANDA/NADA catalogs**
   - Study pages and catalog collections.
   - JSON metadata exports.
   - DDI/XML and Dublin Core representations.
   - Variables, value labels, questionnaires, methodology, dictionaries, citations, and data files.
   - Public, registered, licensed, controlled, restricted, and metadata-only access modes.

3. **DANE ArcGIS and geospatial services**
   - ArcGIS REST directories, `FeatureServer`, `MapServer`, layers, tables, feature queries, and service metadata.
   - OGC WFS/WMS where exposed.
   - GeoJSON, Shapefile, GeoPackage, and GeoParquet distributions.
   - Versioned territorial boundaries, DIVIPOLA, address/reference layers, and indicator layers.

4. **DANE main website and thematic publication pages**
   - HTML discovery of statistical product pages.
   - XLSX, CSV, ZIP, JSON, XML, PDF, and other linked attachments.
   - Historical series, technical notes, bulletins, annexes, calendars, and methodology.
   - Query systems such as Redatam and certificate/lookup applications are cataloged even when no stable machine extraction path exists.

5. **DANE classifications, concepts, and reference systems**
   - DIVIPOLA and territorial reference data.
   - Standard concepts and classifications.
   - Statistical-operation inventory and quality-certification references.

6. **Federated Colombian-government resources**
   - External Socrata, ArcGIS, CKAN, DCAT, OData, OGC, CSV, Excel, JSON, XML, Parquet, archives, HTML, PDFs, dashboards, and restricted links.

## 4. Product definition

### 4.1 Product promise

A user can search a Colombian organization, territory, dataset, topic, indicator, or source and receive a structured, evidence-backed view that clearly distinguishes:

- what the source literally published;
- what the platform normalized;
- what was inferred or matched;
- what a human reviewer approved;
- which source revision and calculation produced each material claim;
- what is missing, contradictory, stale, restricted, or uncertain.

### 4.2 Primary user groups

| Persona | Need | First-release outcome |
|---|---|---|
| Compliance / investigation analyst | Research organizations and public records without losing evidence or auditability | Entity and organization profiles, relationship evidence, case workspace, source links, exportable report |
| Public-policy / territorial analyst | Understand a department or municipality using official indicators and methodology | Versioned territorial profile, comparable indicators, geographic layers, methodological caveats |
| Data analyst | Find usable datasets and understand columns before querying | Catalog search, schema/profile view, data dictionary, quality warnings, SQL/API access to approved marts |
| Data steward / reviewer | Resolve bad titles, columns, licenses, publishers, dates, and geography | Anomaly queue, side-by-side source and normalized values, review decision, confidence and history |
| Platform administrator | Know whether “all” sources are covered and pipelines are healthy | Coverage dashboard, source health, scan history, unresolved assets, freshness and cost metrics |
| API consumer | Use stable, curated facts without reverse-engineering government portals | Versioned API, source revision identifiers, pagination, filters, rate limits, provenance payloads |

### 4.3 Core user journeys

#### Journey A — Dataset discovery and trust

1. User searches for “IPM 2025” or a topic.
2. Platform shows matching DANE catalog studies, Socrata assets, files, geospatial layers, and related versions.
3. The detail page displays original title, normalized title, period, publisher, access class, schema, distributions, methodology, freshness, and detected anomalies.
4. User can inspect the exact source revision and download permitted original evidence.
5. User can query an approved normalized table or request on-demand materialization.

#### Journey B — Territorial profile

1. User selects a department, municipality, populated center, or historical territorial unit.
2. Platform resolves the unit through a versioned DIVIPOLA/geography model rather than name-only matching.
3. It displays available indicators, source periods, boundaries, and comparability warnings.
4. Every chart/table links to metric definition, source revision, query hash, and methodology.
5. User exports a dated territorial evidence report.

#### Journey C — Organization/counterparty research

1. User searches a legal entity by name and, where lawful and available, public identifier.
2. Platform returns candidate entities with matching confidence; it does not silently merge ambiguous records.
3. User opens a profile containing source-attributed facts and relationships.
4. User adds the profile to a case, records a conclusion, and generates an auditable report.
5. Monitoring detects source or fact changes and opens a review task; it does not automatically declare legal or compliance status.

#### Journey D — Natural-language analysis

1. User asks a question about an approved dataset, territory, or entity.
2. Agent identifies relevant datasets and methodology.
3. Numeric claims come only from approved SQL/API tools; definitions come from retrieved source documentation.
4. Unsupported questions return a clear gap, not a fabricated answer.
5. Output contains evidence references and can be reproduced from pinned revisions.

## 5. Functional requirements

Priority definitions:

- **P0:** release blocker.
- **P1:** required for a credible first release but may be disabled for a specific tenant if operationally necessary.
- **P2:** designed now, implemented after the first release.

### 5.1 Catalog and coverage

| ID | Priority | Requirement |
|---|---|---|
| FR-CAT-001 | P0 | Maintain a source registry with stable internal IDs, source type, canonical URL, publisher, access policy, scan policy, and current status. |
| FR-CAT-002 | P0 | Snapshot the full national portal inventory `i722-g5xp` and preserve every inventory revision. |
| FR-CAT-003 | P0 | Enumerate every DANE Central Data Catalog entry visible at scan time and capture catalog ID, collection, title, period, producer, access mode, and available metadata formats. |
| FR-CAT-004 | P0 | Recursively enumerate every reachable DANE ArcGIS folder, service, layer, and table. |
| FR-CAT-005 | P0 | Crawl approved DANE website discovery surfaces and register downloadable resources and interactive systems. |
| FR-CAT-006 | P0 | Detect the protocol/content kind of every URL before selecting an adapter. |
| FR-CAT-007 | P0 | Store a coverage record for every discovered resource, including unsupported or failed resources. |
| FR-CAT-008 | P0 | Support parent/child and equivalence relations among inventory row, Socrata view, DANE study, external distribution, derived view, geospatial layer, and superseding version. |
| FR-CAT-009 | P0 | Expose a coverage dashboard by source family, publisher, status, access class, format, geography, and failure reason. |
| FR-CAT-010 | P1 | Detect assets that disappeared upstream and mark them missing without deleting their historical evidence. |
| FR-CAT-011 | P1 | Permit manual registration of an authoritative source not yet discoverable from a catalog. |
| FR-CAT-012 | P2 | Harvest other Colombian DCAT/CKAN catalogs automatically. |

### 5.2 Socrata ingestion

| ID | Priority | Requirement |
|---|---|---|
| FR-SOC-001 | P0 | Inspect `/api/views/{dataset_id}` metadata before any row extraction. |
| FR-SOC-002 | P0 | Prefer SODA 3 export for an initial complete snapshot when supported. |
| FR-SOC-003 | P0 | Use stable, bounded query paging and push down projection/filtering. |
| FR-SOC-004 | P0 | Use `:updated_at` plus `:id`, or a dataset-specific approved cursor, for incremental extraction when semantically safe. |
| FR-SOC-005 | P0 | Detect full dataset replacement and create a new source revision rather than interpreting every row as a business change. |
| FR-SOC-006 | P0 | Preserve source system fields and raw values; normalized columns are additive. |
| FR-SOC-007 | P0 | Classify non-tabular Socrata assets, including files, visualizations, stories, maps, measures, and external resources. |
| FR-SOC-008 | P0 | Track derived-view ancestry and avoid double-counting parent and derived assets as independent source facts. |
| FR-SOC-009 | P0 | Handle rate limits, `429`, transient `5xx`, timeouts, redirects, and maintenance HTML with retry budgets and circuit breaking. |
| FR-SOC-010 | P1 | Reconcile API row counts, export row counts, parsed row counts, and loaded row counts. |
| FR-SOC-011 | P1 | Allow dataset-specific extraction policies for unstable or incorrectly typed source columns. |

### 5.3 DANE ANDA/NADA

| ID | Priority | Requirement |
|---|---|---|
| FR-NADA-001 | P0 | Treat a study as a package: metadata, access conditions, citations, variables, code lists, methodology, questionnaires, and one or more data distributions. |
| FR-NADA-002 | P0 | Capture the original study page, JSON metadata, DDI/XML, PDF metadata, and related-material links when present. |
| FR-NADA-003 | P0 | Preserve both catalog-level and document-level titles and periods, even when they conflict. |
| FR-NADA-004 | P0 | Classify each study/distribution as public open, public anonymized, registration required, licensed, controlled processing, restricted, or metadata-only. |
| FR-NADA-005 | P0 | Never attempt to bypass access controls or materialize a restricted/licensed distribution without recorded authorization. |
| FR-NADA-006 | P0 | Store variable labels, value labels, missing-value definitions, universe, unit of analysis, sampling information, and collection period where available. |
| FR-NADA-007 | P0 | Preserve original archives and recursively inventory their contents before conversion. |
| FR-NADA-008 | P1 | Parse CSV/TXT, XLSX/XLS, SAV/ZSAV, DTA, SAS7BDAT/XPT, JSON/JSONL, ZIP/7Z, SHP/GPKG, and GeoJSON through typed parser dispatch. |
| FR-NADA-009 | P1 | Link successive years/versions of the same statistical operation without assuming schemas are comparable. |
| FR-NADA-010 | P1 | Maintain a methodology retrieval index separate from numeric fact tables. |

### 5.4 DANE web, documents, and query systems

| ID | Priority | Requirement |
|---|---|---|
| FR-DWEB-001 | P0 | Discover DANE thematic pages and their downloadable attachments from approved navigation/sitemap surfaces. |
| FR-DWEB-002 | P0 | Record page title, breadcrumb/topic, publication/update date, attachment URL, displayed filename, MIME type, and content hash. |
| FR-DWEB-003 | P0 | Store PDFs, bulletins, and methodology in a document lane; do not automatically certify tables extracted from PDFs. |
| FR-DWEB-004 | P0 | Catalog interactive systems, Redatam applications, certificates, and dashboards even when automated extraction is unsupported. |
| FR-DWEB-005 | P1 | Extract tables from structured HTML only when deterministic selectors and reconciliation tests exist. |
| FR-DWEB-006 | P1 | Detect replaced attachments served from the same URL using content hashes. |
| FR-DWEB-007 | P2 | Add validated extraction adapters for high-value interactive systems after terms and technical behavior are reviewed. |

### 5.5 Geospatial

| ID | Priority | Requirement |
|---|---|---|
| FR-GEO-001 | P0 | Recursively discover ArcGIS folders, `FeatureServer`/`MapServer` services, layers, tables, geometry type, object-ID field, record limit, capabilities, and spatial reference. |
| FR-GEO-002 | P0 | Extract features using `returnIdsOnly=true` followed by object-ID batches when supported. |
| FR-GEO-003 | P0 | Preserve source CRS and source geometry; produce a normalized EPSG:4326 representation for application use. |
| FR-GEO-004 | P0 | Validate geometry, repair only through an explicit recorded transformation, and retain rejected features. |
| FR-GEO-005 | P0 | Write normalized geospatial snapshots as GeoParquet and load approved geometry into DuckLake spatial tables. |
| FR-GEO-006 | P0 | Version DIVIPOLA and territorial boundaries with effective dates and crosswalks. |
| FR-GEO-007 | P0 | Never join solely on a geography name. Prefer versioned codes and explicit reviewed crosswalks. |
| FR-GEO-008 | P1 | Support WFS feature extraction and WMS service/catalog registration. |
| FR-GEO-009 | P1 | Detect service/layer ID reuse, deleted layers, changed CRS, and changed geometry type. |
| FR-GEO-010 | P1 | Expose map previews with source date, boundary version, and scale/generalization caveats. |

### 5.6 Metadata quality and anomaly handling

| ID | Priority | Requirement |
|---|---|---|
| FR-QLT-001 | P0 | Preserve source metadata exactly as received. Corrections never overwrite source assertions. |
| FR-QLT-002 | P0 | Store three distinct values where applicable: source assertion, machine-proposed normalization, and reviewed canonical value. |
| FR-QLT-003 | P0 | Detect and classify title/period conflicts, publisher/owner conflicts, malformed license fields, missing categories, suspect types, stale links, date conflicts, schema drift, and geography-code failures. |
| FR-QLT-004 | P0 | Assign severity, confidence, evidence, rule version, and review status to every anomaly. |
| FR-QLT-005 | P0 | Quarantine breaking schema changes from curated models until an approved mapping exists. |
| FR-QLT-006 | P0 | Preserve original column name, source API field name, normalized name, semantic role, declared type, observed type, and approved canonical type. |
| FR-QLT-007 | P0 | Provide a reviewer queue with side-by-side evidence and an append-only decision history. |
| FR-QLT-008 | P0 | Never use an LLM proposal as a canonical correction without deterministic validation or human approval. |
| FR-QLT-009 | P1 | Compute a dataset fitness profile by use case rather than one opaque “quality score.” |
| FR-QLT-010 | P1 | Detect potential duplicate assets using title, publisher, period, URL, schema, and content fingerprints without auto-merging. |

Minimum anomaly taxonomy:

```text
TITLE_PERIOD_CONFLICT
DOCUMENT_STUDY_TITLE_CONFLICT
PUBLISHER_OWNER_CONFLICT
MALFORMED_LICENSE
MISSING_CATEGORY
MISSING_DESCRIPTION
COLUMN_TYPE_SUSPECT
COLUMN_DESCRIPTION_EMPTY
FIELD_NAME_ENCODING_LOSS
DATE_CONFLICT
ROW_COUNT_UNKNOWN
ROW_COUNT_MISMATCH
SOURCE_LINK_STALE
DUPLICATE_ASSET_CANDIDATE
DERIVED_VIEW_ORPHAN
ACCESS_CLASS_UNKNOWN
CRS_MISSING
GEOMETRY_INVALID
GEOGRAPHY_CODE_INVALID
FULL_REPLACE_DETECTED
SCHEMA_DRIFT
MIME_EXTENSION_MISMATCH
HTML_RETURNED_AS_DATA
ARCHIVE_CONTENT_UNDISCLOSED
RESTRICTED_DATA_POLICY_CONFLICT
```

### 5.7 Search, profiles, and graph-shaped intelligence

| ID | Priority | Requirement |
|---|---|---|
| FR-INT-001 | P0 | Search datasets, columns, studies, documents, organizations, geographic units, indicators, and approved entities from one interface. |
| FR-INT-002 | P0 | Show source-attributed facts, not a blended value without evidence. |
| FR-INT-003 | P0 | Represent entities, identifiers, aliases, relationships, and facts with relationship-level evidence and time bounds. |
| FR-INT-004 | P0 | Keep entity-resolution candidates separate until an approved deterministic threshold or reviewer decision is met. |
| FR-INT-005 | P0 | Provide dataset and territorial profile pages with lineage, anomalies, and source revisions. |
| FR-INT-006 | P1 | Provide organization profiles for legal entities found in approved public datasets. |
| FR-INT-007 | P1 | Provide a relationship explorer limited to evidence-backed edges and explicit uncertainty. |
| FR-INT-008 | P1 | Allow saved searches, cases, notes, tags, and reviewer conclusions. |
| FR-INT-009 | P1 | Alert on source, metadata, schema, entity-fact, and metric changes. |
| FR-INT-010 | P2 | Add a dedicated sanctions/PEP/adverse-media product only after separate source licensing, legal basis, matching evaluation, and false-positive controls are approved. |

### 5.8 Metrics, reports, and evidence

| ID | Priority | Requirement |
|---|---|---|
| FR-REP-001 | P0 | Version every metric definition, SQL/query artifact, methodology reference, owner, and effective period. |
| FR-REP-002 | P0 | Pin every report to source revisions, metric versions, code commit, generated artifact hash, and approval status. |
| FR-REP-003 | P0 | Attach evidence to every material factual or numeric claim. |
| FR-REP-004 | P0 | Generate deterministic report-input JSON, evidence JSON, HTML, and PDF artifacts from approved report specifications. |
| FR-REP-005 | P0 | Distinguish source fact, computed metric, inference, analyst note, and legal/compliance conclusion. |
| FR-REP-006 | P0 | Display caveats when periods, boundaries, definitions, samples, or schemas are not comparable. |
| FR-REP-007 | P1 | Provide reusable territorial, dataset-quality, source-coverage, and organization-research templates. |
| FR-REP-008 | P1 | Require human approval before a report is marked `certified` or externally distributed in a regulated workflow. |

### 5.9 Agent-assisted analysis

| ID | Priority | Requirement |
|---|---|---|
| FR-AI-001 | P0 | Restrict the agent to typed, allowlisted, read-only tools. |
| FR-AI-002 | P0 | Require a tool result for every factual numeric claim. |
| FR-AI-003 | P0 | Retrieve DANE methodology or a source dictionary before interpreting non-obvious statistical variables. |
| FR-AI-004 | P0 | Return structured output with claims, evidence references, caveats, and unresolved questions. |
| FR-AI-005 | P0 | Block arbitrary shell, arbitrary HTTP, write SQL, raw secret access, raw restricted-data access, and direct publication. |
| FR-AI-006 | P0 | Enforce turn, query, row, byte, retrieval, and cost limits. |
| FR-AI-007 | P0 | Record model/provider, prompt version, tools, tool inputs/outputs after redaction, and final artifact hash. |
| FR-AI-008 | P0 | Keep row-level personal or statistically reserved data out of external model context by default. |
| FR-AI-009 | P1 | Verify generated report claims against pinned query results before rendering. |
| FR-AI-010 | P1 | Provide an explicit “insufficient evidence” result instead of guessing. |

Approved first-release tools:

```text
catalog_search(CatalogSearchRequest) -> ToolEnvelope[CatalogSearchResult]
catalog_get_asset(GetAssetRequest) -> ToolEnvelope[AssetDetail]
document_search(SearchRequest) -> ToolEnvelope[SearchResponse]
metric_run(MetricRequest) -> ToolEnvelope[MetricResult]
analytics_query(AnalyticalQueryRequest) -> ToolEnvelope[AnalyticalQueryResponse]
report_prepare_draft(ReportDraftRequest) -> ToolEnvelope[ReportDraftResult]
```

## 6. Data-access and materialization policy

### 6.1 Access classes

```text
OPEN_PUBLIC
PUBLIC_WITH_SOURCE_TERMS
PUBLIC_ANONYMIZED_MICRODATA
REGISTRATION_REQUIRED
LICENSED
CONTROLLED_PROCESSING
STATISTICAL_RESERVE
PERSONAL_DATA
SENSITIVE_OR_RESTRICTED
METADATA_ONLY
UNKNOWN_REVIEW_REQUIRED
```

`UNKNOWN_REVIEW_REQUIRED` never defaults to `OPEN_PUBLIC`.

### 6.2 Materialization decision

A resource may be fully materialized only when all are true:

- protocol and source identity are known;
- access class permits copying and processing;
- source terms/license are recorded or a review exception exists;
- the parser is approved for the content type;
- privacy and statistical-reserve gates pass;
- storage/refresh policy is assigned;
- expected cost and size are within the source policy;
- the raw snapshot can be attributed and hashed.

Otherwise, it remains cataloged and receives a resolution status.

### 6.3 Suggested first-release Tier 1 set

The exact set is generated from the live scan and reviewed, but it must include:

- national portal inventory `i722-g5xp`;
- all DANE ANDA/NADA study metadata and public related-material manifests;
- all DANE ArcGIS service/layer metadata;
- current and historical DIVIPOLA reference assets needed for joins;
- latest approved territorial boundary layers at department and municipality levels;
- high-value current DANE operations used in territorial and socioeconomic profiles, including current GEIH, ECV, IPM, EEVV, CNPV reference products, education, construction, and selected economic indicators where the access class permits;
- every DANE-attributed native Socrata table that meets the approved size/access policy;
- source documentation required to interpret every Tier 1 metric.

The release must not hard-code this list as the only DANE coverage. It is a materialization priority within a catalog-complete design.

## 7. Security, privacy, and responsible-use requirements

### 7.1 Credentials

- Credentials supplied during planning are not copied into any artifact, source file, command example, log, fixture, issue, image layer, or release bundle.
- Runtime secrets are provisioned outside Git as root-owned files or mounted container secrets. Non-secret configuration may use environment variables; secret environment values are permitted only when the runtime cannot consume a mounted file and must still be redacted.
- Images contain no environment-specific secret or credential.
- Every process receives only the credentials required for its declared role.
- Repository configuration contains variable names and placeholders only.
- Secret scanning runs locally and in CI against the working tree, history, images, fixtures, generated files, and release bundle.
- Credentials are rotated before production use and after any suspected disclosure.
- Object-storage credentials cannot be returned by API, agent, report, log, exception, Dagster metadata, or health endpoint.

Required configuration names include:

```text
SOCRATA_DOMAIN
SOCRATA_APP_TOKEN_FILE             # optional but preferred for authenticated/rate-limited access
SOCRATA_USERNAME_FILE              # optional; approved private assets only
SOCRATA_PASSWORD_FILE              # optional; approved private assets only

HETZNER_S3_ENDPOINT
HETZNER_S3_REGION
HETZNER_S3_BUCKET
HETZNER_S3_ACCESS_KEY_ID_FILE
HETZNER_S3_SECRET_ACCESS_KEY_FILE

OPENAI_API_KEY_FILE                # only when the agent feature is enabled
APP_TOKEN_PEPPER_FILE
INTERNAL_CALLBACK_SECRET_FILE

EDGE_MODE                           # direct | cloudflare
CLOUDFLARE_ORIGIN_CERT_FILE        # cloudflare mode only
CLOUDFLARE_ORIGIN_KEY_FILE         # cloudflare mode only
```

### 7.2 Identity and authorization

- Separate process identities, filesystem ownership, object-store scopes, and application principals for discovery, ingestion, transformation, API, reports, and agent tools.
- Ingestion can write raw objects but cannot alter historical objects.
- Agent/API identities cannot write or delete raw evidence.
- Analytical access is read-only and scoped to approved views.
- Tenant roles: `platform_admin`, `data_steward`, `analyst`, `reviewer`, `viewer`, `api_client`.
- Sensitive actions require reason capture and an audit event.

### 7.3 Personal data and statistical reserve

- Public availability does not automatically make unrestricted processing appropriate.
- Natural-person identifiers are masked, tokenized, or excluded by default.
- Bulk person lookup, identity-number enumeration, and sensitive-trait inference are not first-release capabilities.
- DANE statistical reserve and personal-data classification are separate gates.
- External LLMs receive aggregates, schemas, definitions, approved samples, and deterministic query results—not unrestricted row-level personal data.
- Cross-border model processing requires a documented provider/privacy decision before use with any potentially personal data.
- Reports state that public-data signals are not proof of wrongdoing or a final legal determination.

### 7.4 Legal baseline

The implementation must be reviewed against, at minimum:

- Law 1712 of 2014 and public-information/open-data obligations;
- Resolution 1519 of 2020, including Annex 4 open-data requirements and federation;
- Law 1581 of 2012 and applicable personal-data implementing rules;
- Law 2335 of 2023 on official statistics;
- statistical-reserve obligations and DANE access/citation conditions;
- source-specific licenses, terms, and contractual restrictions.

This specification is not a Colombian legal opinion. Legislative and regulatory status must be re-verified at go-live.

## 8. Non-functional requirements

### 8.1 Reliability and reproducibility

| ID | Priority | Requirement |
|---|---|---|
| NFR-REL-001 | P0 | Every run is idempotent for identical source bytes, contract version, and configuration. |
| NFR-REL-002 | P0 | Original bytes and manifests are immutable and content-addressed. |
| NFR-REL-003 | P0 | The same raw revision, code commit, contract version, and metric version reproduce the same deterministic output. |
| NFR-REL-004 | P0 | Scheduled critical scans target at least 99.5% successful executions per month, excluding documented upstream outages. |
| NFR-REL-005 | P0 | Upstream, process, object-store, or embedded-engine failure does not delete or corrupt the last known good revision. |
| NFR-REL-006 | P0 | Derived DuckLake tables, Parquet/GeoParquet projections, and Lance indexes can be rebuilt from immutable raw evidence, manifests, migrations, contracts, and version-controlled code. |
| NFR-REL-007 | P0 | Production enables off-host Litestream replication for every declared SQLite/Dagster store; any RPO/RTO claim is false unless a complete isolated restore receipt passes integrity and application sentinel checks. |
| NFR-REL-008 | P0 | SQLite integrity checks, migration replay from empty, DuckLake snapshot readability, and projection rebuild procedures pass before release. |
| NFR-REL-009 | P0 | Any backup/recovery claim requires off-VPS replication plus a successful isolated restore of every declared store and measured recovery evidence. |

### 8.2 Performance targets

Targets apply to the defined first-release load profile and must be measured, not assumed.

| Surface | Target |
|---|---:|
| Catalog search p95 | < 2 seconds |
| Dataset detail p95 | < 3 seconds |
| Territorial profile p95, cached/current | < 5 seconds |
| Entity profile p95, cached/current | < 5 seconds |
| Standard report generation p95 | < 60 seconds |
| API availability | 99.5% monthly target |
| Catalog metadata freshness | within 24 hours of scheduled scan for critical surfaces |
| Critical source failure alert | within 15 minutes of failed scheduled run |

### 8.3 Scalability

- Parallelize across independent Dagster assets while enforcing per-host request budgets and explicit CPU/writer concurrency pools.
- Stream or chunk large resources; no connector or parser may require full-resource in-memory materialization when a bounded path exists.
- Convert selected source formats once into Parquet/GeoParquet for repeated analysis.
- Compact files according to measured scan patterns and avoid pathological tiny-file creation.
- Keep high-volume analytical facts in DuckLake/Parquet, transactional state in the owning SQLite database, and document/vector projections in Lance.
- Scale vertically and tune partitions, row groups, caches, and bounded concurrency before adding more infrastructure.
- Any move beyond the single-VPS embedded-engine architecture requires measured evidence that the release targets cannot be met and a new architecture decision.

### 8.4 Observability

Required metrics include:

```text
catalog resources discovered/classified/unresolved
source requests, bytes, rows, retries, 429s and failures
snapshot and transform duration
schema and distribution changes
freshness lag
records rejected/quarantined
geometry failures
quality checks and anomalies by severity
report claims verified/unverified
agent tool calls, failures, cost and unsupported-claim rate
restricted-data egress attempts
cost per source refresh and report
```

### 8.5 Architecture and package-boundary requirements

| ID | Priority | Requirement |
|---|---|---|
| NFR-ARC-001 | P0 | The fixed component roles in `ARCHITECTURE.md` are enforced; no package substitutes another component's role. |
| NFR-ARC-002 | P0 | The repository is a `uv` workspace whose packages form an acyclic declared dependency graph. |
| NFR-ARC-003 | P0 | Every implementation package has exclusive owned paths, a stable public surface, offline verification, and a generated evidence artifact. |
| NFR-ARC-004 | P0 | Cross-package domain/API/Arrow payloads use P01 contracts; unofficial copied models are prohibited. |
| NFR-ARC-005 | P0 | Only the owning package opens object storage, SQLite, DuckDB/DuckLake, or Lance. |
| NFR-ARC-006 | P0 | `catalog.sqlite`, `app.sqlite`, the DuckLake catalog, Lance publication, and Dagster state each have one authoritative writer. |
| NFR-ARC-007 | P0 | FastAPI routes and Dagster asset functions compose package services but contain no connector, parser, transformation, query-policy, or report-rendering business logic. |
| NFR-ARC-008 | P0 | Shared files, generated contracts, the lockfile, API composition, Dagster definitions, and release integration have single designated owners. |
| NFR-ARC-009 | P0 | A contract change follows the proposal/version/migration process in `PACKAGE_CONTRACTS.md`; dependent packages do not silently fork the interface. |
| NFR-ARC-010 | P0 | Cloudflare activation changes only edge/origin configuration; the FastAPI contract and application behavior remain unchanged. |
| NFR-ARC-011 | P0 | Administrative access is private through Tailscale; databases, embedded engines, Docker, and Dagster administration are not public. |
| NFR-ARC-012 | P0 | Release artifacts state the active edge mode and backup mode without overstating resilience. |

## 9. User experience requirements

- Spanish-first UI with architecture ready for English localization.
- Every profile must show “source,” “as of,” “last retrieved,” and “quality/caveat” information above the fold.
- Search results distinguish datasets, studies, documents, geospatial layers, organizations, entities, indicators, and geographic units.
- Original source labels are visible; normalized labels never erase them.
- A user can navigate from a chart or fact to the metric definition, query, revision, and original source.
- Uncertainty and contradictions are visible, not hidden behind a score.
- Accessibility target: WCAG 2.2 AA for first-party web interfaces.
- Exported reports remain understandable without access to the application.

## 10. API requirements

- Versioned REST API under `/v1`.
- Cursor pagination for large result sets.
- Explicit `as_of`, `source_revision_id`, and `metric_version` fields.
- Stable error model with machine-readable codes.
- ETags for immutable/revisioned resources.
- Rate limiting and tenant quotas.
- OpenAPI specification generated from typed schemas.
- No direct exposure of bronze/raw tables.
- API responses include evidence links/IDs for material facts.

Minimum resource groups:

```text
/v1/catalog/assets
/v1/catalog/assets/{asset_id}
/v1/catalog/assets/{asset_id}/revisions
/v1/catalog/coverage
/v1/geographies
/v1/geographies/{geography_id}/profile
/v1/entities
/v1/entities/{entity_id}
/v1/entities/{entity_id}/relationships
/v1/metrics
/v1/reports
/v1/cases
/v1/anomalies
```

## 11. Explicit non-goals for the first release

- Mirroring every accessible historical byte on a daily schedule.
- Treating every portal asset as a row-addressable SODA table.
- Automatically extracting certified facts from arbitrary PDFs or dashboards.
- A final legal opinion, automatic adverse finding, or automatic counterparty rejection.
- Full AML/PEP/sanctions coverage without separately approved sources and evaluation.
- Unrestricted natural-person intelligence, identity-number search, or sensitive-trait profiling.
- Autonomous source discovery through arbitrary internet access by an LLM.
- Autonomous schema changes, raw-data deletion, metric publication, or report certification.
- A distributed compute, queue, database, search service, container-orchestration cluster, or large microservice estate without measured first-release need and a new architecture decision.
- Silent correction of government metadata.

## 12. Release-level success criteria

The first release is successful when:

1. The platform can prove catalog completeness against the live national inventory, DANE catalog, approved DANE web surfaces, and recursively reachable DANE ArcGIS root.
2. Every discovered item has a status; no resource silently disappears from coverage.
3. The Tier 1 set is reproducibly snapshotted and normalized with source-level evidence.
4. Known metadata pathologies are detected and displayed without overwriting source values.
5. A user can produce an evidence-backed dataset, territorial, and organization research report.
6. Every material report claim is tied to a pinned source revision and deterministic query/result.
7. The agent cannot make unsupported numeric claims or access write/destructive tools.
8. Restricted and unknown-classification data do not enter open zones or external model context.
9. Critical acceptance tests in `ACCEPTANCE_TESTS.md` pass with no unresolved severity-1 defects.
10. Credentials and other secrets are absent from repository history, build artifacts, generated documentation, and logs.

## 13. Assumptions and decisions requiring owner approval

These are not blockers for writing code, but they must be recorded as decisions before production launch:

- Product/brand name and public-facing domain.
- Hetzner VPS location/size, Object Storage location/bucket owner, monthly budget, and data-residency decision.
- Public domain, Vercel frontend origin, API origin, direct-mode certificate owner, and the date/owner for Cloudflare activation.
- Whether the first release is internal, customer beta, or public.
- Tenant model and initial roles.
- Which DANE/Datos Abiertos resources are first-release Tier 1 beyond the mandatory reference set.
- Retention periods for raw evidence, lake snapshots, Lance snapshots, reports, and local state; whether object immutability/retention controls are required.
- OpenAI model selection, data-processing/retention settings, allowed data classes, budget, and DPA/privacy decision.
- Human approval roles for certified reports.
- Public legal-entity identifiers that may be indexed and displayed.
- Whether organization/counterparty profiles are enabled in the first UI or exposed initially through analyst workspaces only.
- Off-host object-storage endpoint, region, bucket, credential files, retention decision, and a designated owner for the isolated restore/RPO-RTO evidence.

## 14. Research references

Primary and product-reference surfaces used to shape this release:

- DANE Central Data Catalog: `https://microdatos.dane.gov.co/index.php/catalog/central`
- DANE ArcGIS REST directory: `https://geoportal.dane.gov.co/mparcgis/rest/services`
- DANE main site and site map: `https://www.dane.gov.co/`
- DANE standardized concepts: `https://conceptos.dane.gov.co/`
- National portal inventory: `https://www.datos.gov.co/d/i722-g5xp`
- Socrata API documentation: `https://dev.socrata.com/`
- Resolution 1519 of 2020: `https://normograma.mintic.gov.co/mintic/compilacion/docs/resolucion_mintic_1519_2020.htm`
- Compliance product reference: `https://www.compliance.com.co/`
- DatosCol product reference: `https://datoscol.co/es`
- Algebra Labs / Algebra Data reference: `https://algebra.com.co/`
- `br-acc` graph/OSINT reference: `https://github.com/nicoceron/br-acc`

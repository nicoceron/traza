# DANE, consumer intelligence and company discovery: coverage review

Implementation follow-up: the review below preserves the **pre-implementation
baseline**, not the current release status. The September 8 R2 LAN release now
serves the shared 6cat company directory, 571 ANDA studies plus one official
publication, and 5,386 published survey estimates. The broader RUES directory
still requires full candidate acceptance. See
current implementation and live evidence (`SURVEY_AND_DIRECTORY_IMPLEMENTATION_2026_09_08.md`, removed; see git history)
and [how to use the workflows](USING_COMPANY_AND_SURVEY_INTELLIGENCE.md).

Reviewed 2026-09-08. This is an evidence-backed product-gap review, not a deployment,
full-data acquisition, or blanket semantic approval. No production code, cases,
source mappings or retained datasets were changed for this review.

## Conclusions

1. A shared corporate name/NIT discovery index is appropriate. Avoiding full
   financial/contract ingestion does not justify omitting a small identity index.
2. DANE has detailed culture, leisure, time-use, household consumption and digital
   behaviour surveys. Their existence is confirmed in actual questionnaires and
   variable dictionaries, not inferred from dataset names.
3. CPDI's deployed territory product is a bounded aggregate backbone, not a
   general DANE microdata analysis product. The gap is substantially between
   inventory/inspection and executable, statistically valid customer analysis.
4. Álgebra's public product page describes territory profiles, context analysis,
   market-potential estimation and natural-language structured answers. It does
   not publish an exhaustive survey/year/variable inventory, and remains a pilot
   invitation. We cannot verify its private implementation or claim it supports
   every survey listed here. Its stated scope is nevertheless closely aligned
   with the socioeconomic half of the requested CPDI product.

Source: [Álgebra Data](https://algebra.com.co/data/algebra_data.html).

### Comparison with Álgebra's public product claims

| Capability | Álgebra's public description | CPDI evidence in this review |
| --- | --- | --- |
| Territorial profiles | Automated local economic profiles | Working bounded department/municipality aggregate profiles; not every local survey domain |
| Socioeconomic context | DANE/official-source microdata analysis | Broad inventory plus narrow promoted aggregates; household/lifestyle estimation not productized |
| Market potential | Demographic/economic combinations for demand estimates | Descriptive context/changes and bounded sector recipes; no validated general consumer-demand estimator |
| Natural-language answers | Structured socioeconomic answers using AI | No demonstrated general question-to-survey-variable/cohort/weighted-estimate workflow |
| Company/compliance | Not the focus of the inspected product page | Separate partial company/SECOP/OFAC/UN capabilities; absence from that page does not establish that Álgebra lacks them |

Their public positioning already includes packaged software, not only bespoke
consulting. Our relevant comparison is finished question-to-answer capabilities,
not total catalog record counts. No private Álgebra account or customer delivery
was inspected, so advertised functionality is not independently verified parity.

## Scope and evidence standard

Reviewed the current application routes, source adapters, promoted aggregate
artifact, source-foundation contracts, historical DANE export manifests and
selected underlying inventory records. Separate read-only workers inspected the
survey inventories and executable product mappings. Fresh public-source checks
covered DANE's thematic directory, ANDA, selected dictionaries/questionnaires,
corporate-directory documentation and Álgebra's public offering.

This is not a fresh download or row-by-row examination of every DANE publication.
No percentage of "all DANE data complete" is defensible: surveys have editions,
modules, distributions and revisions; the catalog also hosts other producers.
Survey topic discovery and field existence are not semantic approval.

Fresh LAN checks found:

- `/health/ready`: ready, release
  `sha-d433f9e4c408e51839a6b0efae4fc91f40ffe410`.
- Antioquia `/v1/geographies/geo-divipola-05/profile`: 11 metric groups backed by
  10 source revisions.
- `/v1/ontology`: 121,711 accounted source objects, 22,120 current registry
  records, `first_layer_complete=false`, zero validated whole-resource reviews.
  These figures span the platform, not DANE alone. Zero whole-resource reviews
  does not invalidate the separately approved, bounded output projections.

Local code/evidence:

- [DANE read-model contract](../ops/kubernetes/DANE_MARKET_PROFILE.md)
- [Promoted provider and hashes](../releases/native_stack_r1/data/dane-market-profile-evidence.json)
- [Exact output mappings](../releases/native_stack_r1/data/ontology-mappings.json)
- [Source-foundation completion definition](SOURCE_FOUNDATION_CONTRACT.md)
- Current release evidence (`LIVE_ONLY_SOURCE_RELEASE_2026_09_08.md`, removed; see git history)
- [Earlier all-inventory assessment](USEFUL_DATASETS_2026_09_07.md)

## 1. Company names and NITs: retain a directory, fetch dossiers on demand

The main search currently reads previously promoted `gold.entity_current` rows.
The separate lookup adapter queries only Supersociedades publication `6cat-2gcs`.
Neither establishes a national company directory. The main search does not
automatically orchestrate bounded source acquisition for an unknown company.

The appropriate retained discovery row contains:

- identifier scheme, base identifier and separately represented check digit;
- published legal name, normalized searchable name, evidence-backed aliases;
- source identity/revision, observation date, entity kind and validity/status;
- optionally reviewed CIIU and DIVIPOLA codes;
- an explicit distinction between a source candidate and a canonical identity.

Do not retain contacts, representatives or natural-person identifiers merely to
make corporate search work. Multiple establishments, activities, filings and
years must not inflate the count of unique legal entities. A source identifier
is not automatically a canonical cross-source identity.

Size is not the main obstacle. Illustrative sizing, not a measured export:
1,000,000 rows at 250 bytes is 250 MB before indexes. Aliases, search indexes,
provenance and snapshots add overhead; reserve a few GB initially and measure the
real directory before making a capacity promise. It need not live entirely in
RAM. Store the directory and index on Pegasus with bounded API caching.

Existing SQLite plus a normal identifier index and FTS5 is a candidate fitting
the existing stack; choose token/prefix ranking and controlled fallback rather
than treating every substring as a good match. FTS5 is documented functionality,
not a replacement for identity resolution. Benchmark representative live names
and aliases before acceptance. [SQLite FTS5](https://www.sqlite.org/fts5.html).

Source coverage matters:

- DANE's DEE/REE is a broad candidate source. Its official methodology describes
  corporate-directory exports. The public viewer describes active legal entities
  for its reference year and excludes natural-person economic units. This is not
  a real-time, universal register of every active/historical business.
  [REE viewer](https://geoportal.dane.gov.co/geovisores/economia/directorio-estadistico-de-empresas/),
  [DEE methodology](https://bibliotecadoctecnica.dane.gov.co/static/documentos/DIG/DEE/DEE_Metodolog%C3%ADa.pdf).
- Supersociedades and SECOP can augment coverage, with explicit filing/provider
  scope and identifier validation. The 10,000-largest-companies publication
  cannot stand in for all Colombian companies.
- RUES public search and bulk access are different products. The documented
  beneficiary download requires eligibility and authentication; do not assume an
  unrestricted public national dump or bypass its access controls.
  [RUES beneficiary service](https://beneficios.rues.org.co/index.php).

Target workflow: retained directory search → choose/resolve candidate → fetch
bounded relevant source partitions → retain cited dossier/evidence → remove
scratch. A discovery result may be shown before a complete dossier exists,
without pretending its identity or compliance status is verified.

### Company-source verification in this review

| Resource | Evidence obtained | Remaining boundary |
| --- | --- | --- |
| DANE DEE/REE | Historical technical-library operation 8 has three documentation records; methodology names NIT/check-digit/legal-name/commercial-name fields | No current complete company export or company-row count verified |
| Supersoc `6cat-2gcs` | Worker public count returned 40,000 publication rows and schema exposed 14 fields | These are not 40,000 distinct companies; an independent main-agent repeat encountered an HTTP error |
| SECOP provider registry `qmzu-gj57` | Current count returned 1,000; main agent independently reproduced that count. Worker schema has 26 fields | Historical foundation held count 1,578,714 and 25 fields. Unexplained drift prevents claiming complete supplier coverage |
| NIIF cover-sheet facts `6hqw-m3dm` | NIT field in metadata; historical 9,622,096 fact rows | Not a name/NIT directory: company names would require reviewed concept/value interpretation; current count timed out |

The inspected materialization registry does not list these three Socrata
resources among its 213 fully materialized datasets. Samples and documentation
must not be presented as a retained national company directory.

DANE's visible [download destination](https://geoportal.dane.gov.co/servicios/descarga-y-metadatos/datos-geoestadisticos/?cod=7)
is a landing page, not a verified direct export. A bounded worker request to the
inventoried `laboratorio/serviciosjson/directoriodeempresas/conteociiu.php` route
returned 403. That is an access result for that route, not proof all DANE
directory access is blocked. No control was bypassed and no bulk data was fetched.

## 2. What DANE data the deployed product actually serves

The pinned aggregate artifact contains 13 projection definitions, 10 publication
inputs, 33 department-level references and 1,122 municipal references. These are
not 13 independently ingested surveys or proof of all-territory indicator coverage.
The gzip artifact occupies about 420 KiB on disk. It is a compact derived model,
not all DANE data. It has 31,562 output-row occurrences, including overlapping
IPC projections, per the verified mapping assessment.

| Family | Serving scope | Important missing scope |
| --- | --- | --- |
| Department GDP/activity | Annual GDP and 12 activity groups, 2005–2025, with provisional/preliminary flags | Wider national accounts, institutional sectors, supply-use/input-output analyses |
| Municipal economy | Current-price value added, 2011–2024, selected activity split | Not municipality GDP or household purchasing power |
| Population | Department totals and urban/rural projections; total series 2018–2050 | Productized age/sex/household cohorts and fine-area census analysis |
| Monetary poverty | Poverty, extreme poverty, Gini and income, 2021–2025, 23 departments plus Bogotá | Nine territories without that publication; multidimensional poverty and household segmentation |
| CENU | Department economic-unit counts and density | Establishment discovery and broader characterization modules |
| GEIH | National monthly participation/employment/unemployment through July 2026 | City/department/occupation/income/education segmentation and survey estimation |
| IPC | National series/snapshot/divisions and published city comparisons | A city estimate is not a department estimate; not all consumption microdata |
| SIPSA | 12 retained product signals from matched-market November–December 2025 comparisons; UI may show a smaller subset | Arbitrary current product/market/date queries, full inputs/supply components |

Projection arithmetic: six department + two municipality + five national = 13.
Antioquia receives six department + five national = 11. National comparators do
not become Antioquia estimates just because Antioquia is selected.

The five on-demand decision recipes are EVA crop aggregates, tourism registration
cohorts and three SECOP aggregate views. They reuse GDP/population/poverty context;
they are not five additional DANE survey workflows. RNT registrations are not
tourist visits or hotel occupancy; EVA is not the DANE agricultural census.

The SIEP adapter explicitly marks SDMX catalog-only until an owned observation
parser is registered. Its 230 inventoried flows do not imply 230 executable
series. Generic metric contracts with `source_pending` are not live products.
See [format/parser boundary](../packages/cpdi-source-web/src/cpdi_source_web/official.py)
and [production metric registry](../packages/cpdi-metrics/src/cpdi_metrics/production.py).

## 3. The missing consumer/lifestyle product

The following are verified source families and product gaps, not claims about
Álgebra's private data holdings. "Not productized" means no corresponding
released survey-analysis workflow was found, not that the source is useless or
was never inventoried.

| Family | Real analytical content and candidate use | CPDI customer capability gap |
| --- | --- | --- |
| ECC, cultural consumption | Cinema, games, music, events, creative practice, access barriers; audience and leisure-market analysis | Survey module joins, weighted cohorts, period-aware cultural dashboards |
| ENUT, time use | Paid/unpaid work, care, leisure, social activity, hobbies/sport; time availability and care-service demand | Time-use estimates, regional domain controls, wave comparability |
| ENPH, household budgets | Spending categories and purchase channels; basket/category purchasing-power estimates | Weighted expenditure estimates, unit/recall-period conversions and vintage handling |
| ENLEC, reading | Reading/writing/library habits; publishing, libraries, education products | Audience estimates and household/person module integration |
| ENTIC Hogares | Digital access and use; channel selection and digital-service adoption | Digital cohorts, denominator/skip logic, wave-specific variables |
| ECV, quality of life | Housing/services, assets, education, health and childcare; household needs | Household segmentation, indicators and survey-design-aware estimates |
| GEIH microdata | Work, income, education and occupation; labor supply and market segmentation | Beyond the national aggregate rates currently served |
| EM, multipurpose | Bogotá/Cundinamarca household/person conditions | Locality/municipality domain-aware regional analysis, not national extrapolation |
| EGIT and accommodation statistics | Trips, purpose, spend, transport and overnight stays; tourism demand | Demand/occupancy products separate from the existing RNT supply registry |
| EMICRON | Small-business structure, sales, costs, employment, ICT and finance | Microbusiness segmentation, not merely CENU unit counts |
| ECSC | Victimization, safety perception and legal needs | Territorial aggregate risk context, not accusations against named people |
| ECP, social pulse, ELCO/ELPS | Civic/subjective conditions and longitudinal welfare | Wave-specific aggregate products and panel/period semantics |

Verified DANE references:

- [ECC actual audiovisual variables](https://microdatos.dane.gov.co/index.php/catalog/691/data-dictionary/F50?file_name=Audiovisuales):
  `P5421` records video-game participation; `P5421S1` its frequency.
- [ECC actual creative-practice variables](https://microdatos.dane.gov.co/index.php/catalog/691/data-dictionary/F51?file_name=Espacios+culturales+y+formaci%C3%B3n+pr%C3%A1ctica):
  music, dance, photography, writing, crafts and related activities.
- [ENUT 2024–2025 study and design](https://microdatos.dane.gov.co/index.php/catalog/910):
  includes hobbies and sport; regional coverage and comparability restrictions
  must be respected.
- [ENPH publication](https://www.dane.gov.co/index.php/estadisticas-por-tema/pobreza-y-condiciones-de-vida/encuesta-nacional-de-presupuestos-de-los-hogares-enph):
  current page serves 2016–2017 results; these are not current-year spending facts.
- [ENLEC](https://www.dane.gov.co/index.php/estadisticas-por-tema/cultura/encuesta-nacional-de-lectura-enlec),
  [ENTIC Hogares](https://www.dane.gov.co/index.php/estadisticas-por-tema/tecnologia-e-innovacion/tecnologias-de-la-informacion-y-las-comunicaciones-tic/encuesta-de-tecnologias-de-la-informacion-y-las-comunicaciones-en-hogares-entic-hogares),
  [ECV](https://www.dane.gov.co/index.php/estadisticas-por-tema/pobreza-y-condiciones-de-vida/calidad-de-vida-ecv),
  [Multipurpose](https://www.dane.gov.co/index.php/estadisticas-por-tema/pobreza-y-condiciones-de-vida/encuesta-multiproposito).
- [EGIT](https://www.dane.gov.co/index.php/estadisticas-por-tema/servicios/turismo/encuesta-de-gasto-interno-en-turismo-egit),
  [EMICRON](https://www.dane.gov.co/index.php/estadisticas-por-tema/mercado-laboral/micronegocios),
  [ECSC](https://www.dane.gov.co/index.php/estadisticas-por-tema/seguridad-y-defensa/encuesta-de-convivencia-y-seguridad-ciudadana-ecsc).

ECC's public dictionary contains ten modules. Its display of zero "cases" is
metadata, not proof that the downloadable data contains zero observations.
The study's title, collection dates and question reference periods must be
resolved explicitly; the website itself shows differing year labels. Do not
silently convert a 2020-labelled historical survey into current preferences.

Main-agent independent historical record checks confirmed ECC study 691 is
present with ten data files and successful retained acquisition status; ENUT
study 910 is present with one archive and successful status. ECC's sampled SAV
member includes headers and column labels. ENUT's historical acquisition records
a 92,529,123-byte ZIP and CSV members. These are historical acquisition receipts,
not a claim that complete raw survey data remains stored or that the current
product can analyze it. The original export keeps small previews.

## 4. Broader DANE frontier beyond consumer surveys

Review of the full thematic directory also identifies these families outside
the released markets projections. Catalog presence varies by publication/wave;
there is no claim that every item below is wholly absent from retained metadata.

| Family group | Main unfinished analytical capability |
| --- | --- |
| Census 2018/2005, population/household projections, MGN/Redatam | Fine-area demographic denominators, housing and spatial catchments |
| Vital statistics, migration and disability | Service-needs, demographic change and accessibility context |
| Multidimensional poverty/NBI and housing deficit | Deprivation dimensions and geographically appropriate coverage |
| Annual/monthly commerce, industry and services | Sector size, trends, business performance and locality availability |
| Construction, housing and civil works | Permits, project activity, prices, finance and construction-cost analysis |
| Imports/exports and free zones | Product/origin/destination trade with classifications, quantities and value units |
| National/satellite accounts, ISE, productivity | Wider macroeconomic, care, culture, tourism and environmental accounting |
| Education, training and school surveys | Educational supply, participation and labor/skills context |
| Agriculture, livestock and agricultural censuses | Land use, agricultural structure and output beyond selected wholesale prices |
| Environment, circular economy and industrial/hotel modules | Resource use and environmental accounts, not unsupported firm-level attribution |
| Business ICT/innovation | Sector-level digital transformation and innovation indicators |
| Government/institutional surveys | Public-sector capacity, trust and service conditions |
| Transport/cost indices | Mobility and logistics context |
| Differential/territorial experimental statistics | Published supported domains, uncertainty and method-specific comparisons |

These groups are organized from the [official thematic directory](https://www.dane.gov.co/index.php/estadisticas-por-tema)
and reconciled against the executable product scope, not counted as an arbitrary
number of newly discovered datasets. Retired series and duplicate viewer links
are not new independent datasets.

## 5. Why inventory did not become usable intelligence

- Historical acquisition emphasized metadata and first-three-row previews.
  Such samples can reveal fields; they cannot estimate population prevalence.
- The deployed analytical layer promotes a small selection of aggregate outputs.
  Most ANDA archive members are not connected to a released survey recipe.
- A generic parser does not understand instrument codes, response categories,
  skip patterns, denominators, weights or survey geography.
- The main product has no general user-selected survey cohort/tabulation flow.
  A catalog entry is not an executable answer to a consumer-market question.
- Refresh and edition reconciliation are separate gaps. Today ANDA's landing
  page advertises 571 entries; the retained export covers 570 historical IDs.
  A count difference alone does not identify additions/removals or prove exactly
  one missing study. [Current ANDA catalog](https://microdatos.dane.gov.co/index.php/catalog).

### Completed historical family reconciliation

The final retained ANDA export has 570 study records and 3,438 file records.
Original/repaired/final exports are revisions, not additive inventories.
Main independently streamed the final export and corroborated the family-level
study/file counts below. Grouping uses title/ID claims for inventory routing,
not semantic approval. Some families contain related territorial/module editions.

| Family | Retained study entries | Retained file records | Released microdata-analysis workflow |
| --- | ---: | ---: | --- |
| ECC | 8 | 53 | None |
| ENUT | 4 | 29 | None |
| ENPH | 1 | 16 | None |
| ENLEC | 1 | 6 | None |
| ENTIC-labelled study | 1 | 1 | None |
| ECV including related studies | 23 | 341 | None; 20 entries/336 files are the core series |
| GEIH including companions/territorial editions | 110 | 1,039 | None; official national-annex rates are a separate working product |
| Multipurpose | 4 | 58 | None |
| EGIT | 8 | 48 | None |
| EMICRON | 6 | 75 | None |
| ECSC | 11 | 134 | None |
| ECP | 9 | 49 | None |
| ELCO/ELPS | 3 | 16 | None |

For ECC 691 and ENUT 910, the worker inspected ten named modules each, in three
formats, with three sampled rows per format/member. Both therefore have 90
sample-row occurrences, not 90 independent respondents. ECC contains 676 column
occurrences across CSV modules (641 distinct literal keys); ENUT contains 862
(830 distinct keys). The live ECC dictionary independently agrees with its
ten module column counts. These fields were not invisible to the original crawl.

The thematic-download inventory also contains ECC's 18 successful workbook
records/199 named sheets and ENUT's four records (three successful, one failed)/84
named sheets. ENPH has three/62; EGIT one/24; ECP twelve/295; multipurpose five/209.
These are named-sheet inventories and bounded previews, not complete worksheet
extraction. ENTIC's six records/227 sheets mix household and enterprise products.

Concrete historical access gaps: ECC 2008/2009 and ECP 2007/2008 have no file
records; EGIT 2022/2023 (766/797) each have four failed file records and no members,
despite study-level `ok=true`; ECV 2021–2024 retain partial failures; one ENUT
departmental thematic annex failed. These are historical errors, not a claim that
the same URLs all remain blocked today.

### Actual importer defect and current catalog addition

The source-foundation ledger contains all 570 historical study identities, but
their `title_untrusted` fields are blank, none is flagged as part of the current
registry, and none has `existing_projection_ids`. Title extraction in
`source_foundation_supplemental.py` reads top-level title fields, while these
ANDA titles live at `metadata.study_desc.title_statement.title`. The main agent
inspected that code path and the underlying ledger. This is a concrete source
discoverability defect, not just a statistical approval backlog. The broader
current-registry flag reflects inventory categorization; it does not mean the
historical resource was never obtained.

The worker completed a bounded current listing reconciliation: six pages plus
a first-page recheck, 571 unique IDs, 570 shared with the historical export,
one addition and zero removals at that snapshot. The addition is study **914,
EMICRON 2025**, identifier `DANE-DIMPE-EMICRON-2025`.
[Official metadata](https://microdatos.dane.gov.co/index.php/metadata/export/914/json).
Main independently fetched its current metadata and confirmed that identifier
and title. It was not imported or semantically approved by this review.
Thus the newly missing catalog entry is not the explanation for missing hobbies.

ANDA also hosts non-DANE producers (for example CAMACOL and ICETEX). Its entry
count must not be presented as the count of surveys produced by DANE.

## 6. Correct shared-data design and completion gates

Retain small discovery indexes, survey dictionaries, methodology, classified
variables, supported domains, source revisions and reusable aggregate results.
Fetch only needed public modules/columns/waves for a query. Compressed archive
delivery may require downloading an archive first; do not promise remote column
pushdown when the source cannot provide it. Cache popular modules or aggregates
to avoid repeated downloads. Retain reproducible evidence; remove disposable
workspaces, temporary joins and spill, not the only evidence of a conclusion.

The survey ontology must bind: survey → wave → module → observation unit →
variable/category → measure/unit/reference period → population universe →
geographic estimation domain → weighting/design → published result/evidence.

For a family to become usable, require:

1. Exact edition/distribution inventory, access outcome and source revision.
2. Instrument/codebook mappings and within-wave module keys with cardinality tests.
3. Explicit missing/refused/not-applicable values, recall periods and units.
4. Survey weights and design-aware variance/confidence procedures when supported;
   otherwise publish official tables or explicitly restrict estimation.
5. Supported geographic/age/other domains, small-cell controls and uncertainty.
6. Reconciliation against official published totals for the same scope/edition.
7. Product query, cached repeat, source-error behavior, evidence export and scratch
   cleanup tested on real observations, with no substituted data.

Public anonymized surveys describe populations, not identifiable people's hobbies.
Never connect respondents to company/compliance dossiers. `DIRECTORIO` and similar
sample IDs are scoped to survey/wave/module, not universal person identifiers.
Different surveys can supply aligned aggregate context where universes and
periods permit it; they cannot be casually joined person-to-person. Regional
rates are not exact municipal estimates, and GDP growth is not product demand.

## 7. Prioritized product delivery

1. **Corporate discovery:** shared name/NIT index and unified lookup, including
   verified brand aliases, source coverage and bounded dossier retrieval.
2. **Household purchasing power:** ECV + ENPH + richer GEIH and demographic
   denominators. Deliver weighted, vintage-labelled customer segments.
3. **Lifestyle and digital audiences:** ECC + ENUT + ENTIC + ENLEC. Deliver
   interest/participation/access estimates, not individually profiled consumers.
4. **Territorial business opportunity:** census geography + EM where covered +
   EMICRON/REE + existing GDP/CENU. Distinguish observed facts from estimated
   opportunity and from geographic extrapolation.
5. **Sector products:** EGIT/EMA tourism, industry/commerce/services, construction,
   trade and agricultural/environmental families according to actual demand.

Example questions these additions should answer after validation:

- Which supported population segments participate in games, music or crafts?
- Where is household purchasing power compatible with a product category?
- Is low cultural participation associated with published cost/time/access barriers?
- Which territories combine digital access, labor availability and business activity?
- Is tourism demand rising alongside registered supply, with comparable periods?

These are delivery objectives, not features implemented by this review. No
forecasting model or larger server substitutes for the missing survey semantics.

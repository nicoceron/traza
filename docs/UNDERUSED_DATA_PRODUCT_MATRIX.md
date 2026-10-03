# Underused data: bounded product opportunities

## Audit basis and actual readiness

This is a local, read-only audit followed by an explicitly authorized additive
brief implementation after checkpoint `8de08c0`. No cluster/source requests,
ingestion, ontology mutations or serving rollout were performed. Ranking reflects
implementation readiness and useful questions, not a measured demand score.

The audit scope above describes the matrix's preparation. The subsequent C2
deployment and real-source acceptance are recorded in
current delivery (`PRODUCT_DELIVERY_2026_09_09.md`, removed; see git history); only the explicitly implemented
digital brief is a newly composed product here. Other proposed panels below
remain proposals even where their underlying source estimates are readable.

The historical `col-data-engine/outputs/use-case-opportunity-audit-20260905/`
report contains **108 individual proposals in 27 families plus 20 combined
products**. Its delivery statuses explicitly say proposed, not certified. This
matrix narrows those hypotheses to actual executable projections instead of
enumerating 121,714 source records or approving resources by title.

Current code has five bounded Socrata recipes over three datasets, three guided
briefs and thirteen retained DANE projections. Guided context consumes only GDP,
population and poverty. A fresh local construction of `SurveyReads` validated
**571 ANDA studies + one separate official publication, with 5,386 published
estimates**. A fresh `DaneMarketProfileProvider` construction also passed.
Neither constructor fetches sources. These are local retained-data checks, not a
fresh claim about all deployed capabilities.

Survey counts: ECC 1,274; ENUT 3,678; ENLEC 378; ENPH 13; ENTIC 9; ECV 6;
EGIT 12 (six ANDA 864 + six separately bound 2026-Q1 publication); EMICRON 7;
Multipurpose 9. They are published cells, not unique questions or respondent
counts. Discovery's 99,329 metadata definitions and 1,203,505 field occurrences
are not usable population estimates. ANDA includes non-DANE producer claims.

## Ranked ten-family matrix

`Retained` means existing validated local reads; `bounded source` means an
existing allowlisted source recipe, subject to normal availability/cache caps.
Every proposed composition below is new unless explicitly called existing.
Products: M = Territory/Market, C = Company 360, K = Compliance.

| Rank / useful family | Available source and executable today | Exact fields, units, grain and evidence | Smallest useful addition / boundary |
| --- | --- | --- | --- |
| 1. Digital access and AI activities — M | Retained ECV 905: three internet cells, 2025; ENTIC 909: nine AI-activity cells, 2024 | `value` percent; ECV population households, `Cuadro 7!BV16:BV18`; ENTIC population people 5+ already using AI via internet, `Mod.4-10`, J/P/V × 16/19/22. Each cell has its own national/cabecera/rural domain, source hash and uncertainty. | **Implemented below:** two separate evidence panels. No general AI-adoption rate, user count, demand estimate or cross-year comparison. Old hypotheses households-03 / innovation-02 narrowed to actual published contexts. |
| 2. Territorial economic structure — M | Retained DANE GDP, GDP activities, poverty, population and municipal value added | `activity_code`, `activity_name`, `annual_real_growth_percent` (%), `current_price_cop_billions` (nominal COP billions), `chained_volume_cop_billions`, `department_gdp_share_percent`; department/year/activity. Municipal `current_price_cop_billions` is value added, not municipal GDP. Source-specific mapping fields and publication revisions retained. | Add an activity-structure panel to the existing two-department brief, exact DIVIPOLA/year only. GDP 2005–2025; municipal value added 2011–2024. Preserve provisional status, missing poverty departments and absent periods. No affordability or demand score. macro-01/02, X02. |
| 3. Household spending — M | Retained ENPH 566, thirteen cells, 2016–2017 | `value` in `thousand_COP_per_acquiring_household_month`; national × CCIF division, `Cuadro 13_División!F17:F29`; denominator is households acquiring that division's goods/services. | Historical expenditure evidence card for one selected division plus total. Category denominators differ: no sum-to-basket, spending shares, current-market-size or unapproved inflation adjustment. households-02. |
| 4. Cultural and reading audiences — M | Retained ECC 691 (2020, 1,274 cells), ENLEC 550 (2017, 378) | `value`, `unit` percent or books/person; `question`, `population`, `cohort`, `denominator`, `reference_period`, geography, worksheet/cell and published intervals. ECC national urban and source-specific age/conditional cohorts; ENLEC readers versus all persons differ. | One explicit topic/cohort question with up to twenty cited cells. No hobby-to-purchase inference or named-person targeting; no urban-to-national extrapolation. culture-02. |
| 5. Unpaid care and time use — M | Retained ENUT 910, 3,678 cells, 2024–2025 | `value`, percent participation or `minutes_per_participant_day`; activity × population 10+ × published sex/age/domain; source cell and denominator retained. Comparable excluding-Amazonía/Orinoquía and expanded national annexes are distinct. | One care-activity panel preserving participation versus conditional participant duration. No all-population time average, childcare demand forecast or mixed-annex trend. inclusion-02 / households-04. |
| 6. Microbusiness and labor context — M/C | Retained EMICRON 914 (seven 2025 cells), CENU 2024, national GEIH series | EMICRON `value` units estimated microbusinesses, estimated persons occupied, percent or nominal annual thousand COP; 24-city/AM domain. `A1.10_24C!B15:B17`, `G.1_24C!B28`, `I.1_24C!C15/H15/J15`. CENU `business_unit_count`, `business_units_per_1000_people`, `population_denominator_period`; department/product-period. GEIH `participation_rate_percent`, `employment_rate_percent`, `unemployment_rate_percent`; national/month. | Separate microbusiness structure and labor context panels, with fractional estimates preserved. Not employer counts, firm survival or a join to named RUES prospects. CENU period comes from product identity, not an endpoint date field. X01 narrowed. |
| 7. Agricultural supply and price context — M | Existing bounded `crop-supply`, source `uejq-wxrr`; retained SIPSA pulse | `crop_code,crop,physical_state,cycle,production_tonnes,harvested_hectares,yield_t_ha`; department/year/crop/state/cycle, t/ha and tonnes. SIPSA `product,previous_period,latest_period,median_market_change_percent,comparable_markets`: twelve selected Nov→Dec 2025 signals, not all 254 comparable products. | Add separately labelled historical SIPSA context, no crop-name crosswalk or absolute COP/kg quote. EVA transient crops use effective harvest from 2022, planting before; zero area gives null yield. No freight, profitability or suitability inference. agriculture-01/02, prices-01, X06 narrowed. |
| 8. Tourism registration and visitor expenditure — M | Existing bounded RNT `thwd-ivmp`; retained EGIT 864/2024-Q1 plus separate 2026-Q1 publication | `category,registration_status,registrations` (distinct `codigo_rnt` within group), department/registration-year cohort. EGIT `value` percent visitors 10+ or COP/person/day among travellers, 24 cities/AM as one domain; exact BJ/BW cells in visitor/spending sheets. | Registration-cohort brief with an independent EGIT context panel. No historical active-stock claim, occupancy, department tourism demand, mixed-year ratio or invented 2025 result. tourism-01/03, X10 narrowed. |
| 9. Public purchasing — M/C/K | Existing bounded `public-contracts`, `procurement-methods`, `procurement-sectors`, source `jbjy-vk9h` | `contracts` distinct `id_contrato`, `value_cop` nominal `valor_del_contrato` only when duplicate-safe; `tipo_de_contrato`, `modalidad_de_contratacion`, `sector`; buyer department × signed year × selected category. | Expose the currently uncomposed contract-type recipe alongside existing method/sector briefs, retaining max four reads. Buyer sector is not purchased product or supplier CIIU; no supplier concentration, penalties or process join. procurement-01 narrowed, not answered product-specifically. |
| 10. Organization identity and list-review evidence — C/K | Accepted RUES + 6cat directory; existing organization-only OFAC/UN adapters | RUES `source_row_id,nit,digito_verificacion,razon_social,codigo_camara,matricula` plus reviewed legal/category/status fields; source registration row, categorical identity fields, no financial measure. OFAC `listing_id,name,programs`; UN source listing/name/qualified aliases and list date; candidate match, not confirmed identity. | Evidence-preserving handoff from selected source candidate to separate list review; keep all source candidates and independent list errors/dates. Saved acceptance reports 1,440,111 source candidates, **not unique companies**. No merge, financial-health score, ownership/PEP/judicial coverage or clearance. compliance-04; company-01 remains blocked. |

Survey rows above all preserve `indicator_id`, `study_id`, `period`, `geography`,
`population`, `unit`, `value`, `source_url`, `source_sha256`, `source_locator`,
`confidence_interval` and limitations. Labels are source claims. Grain is one
published cell with its universe/domain/vintage, not a household/person record.
No guessed DIVIPOLA code or cross-survey person/company linkage is allowed.

## Delivered slice and stable integration interface

New `ops/runtime/survey_briefs.py` exports:

```python
service = SurveyBriefReads(existing_survey_reads)
result = service.build(query="internet", family="", limit=20)
```

Constructor input is the existing initialized, hash-validated `SurveyReads`;
do not substitute a metadata-only dictionary or unvalidated row source. No new
loader, dependency, source fetch, cache, SQL, fixture or ignored artifact is
required. At most two calls to `indicators(study_id, offset=0, limit=100, query="")`
consume at most 100 rows each; the present source releases have six and nine rows.
The output has at most twelve selected observations, with presentation limit 1–20.
Evidence/source revisions must remain consistent during the call. Publication
hash, exact indicator/cell, population, unit, period and domain mismatches raise
`SURVEY_BRIEF_EVIDENCE_MISMATCH`; a newer annex is not automatically approved.

The main-owned route can be `GET /v1/survey-briefs?query=&family=&limit=20`.
There is no dynamic study URL collision. Exact family filters are `ECV` and
`ENTIC Hogares`; empty selects both. Query is bounded discovery text for the
single registered brief, not arbitrary question execution. Digital/internet/AI
terms discover it; unrelated query/family returns `no_matching_brief` with no
observations. A matching word never turns an arbitrary demand question into an
answer: the fixed `question`, section questions and unanswered questions are
always returned. Do not render the user's discovery query as an answered claim.

Stable JSON shape:

```text
version: "survey-briefs/1"
brief_id: "digital-access-ai-use/1"
title, question, query, family: string
query_role: "discovery_only"
status: published_context | partial_context | not_materialized | no_matching_brief
items: original indicator objects, full source evidence/uncertainty/limitations
total: available selected rows before presentation limit (not population size)
truncated: boolean
limit: integer
sections: [{section_id, question, study_id, family, period, population, unit,
            expected_count, available_count, missing_indicator_ids, indicator_ids}]
comparisons: []
limitations, unanswered_questions: string[]
registry_revision: string
source_revisions: existing indicator-source revision map
result_hash: canonical_json_hash(entire response excluding result_hash)
```

Section `indicator_ids` reference only returned rows; `available_count` includes
selected rows hidden by the presentation limit. Missing IDs mean absent source
evidence, never a zero. `published_context` describes these selected cells only;
truncation is independent, and does not mean full-study completion. No source
uncertainty is invented; original ECV null intervals remain null. Comparisons are
deliberately empty: even equal percent units do not make ECV households and
ENTIC AI users comparable. Within-section domain observations remain separate,
without significance tests, averaging or summing overlapping AI activities.

Official source anchors are the retained household loader/report:

- ECV: `https://www.dane.gov.co/files/operaciones/ECV/anex-ECV-Series-2025.xlsx`,
  SHA256 `cc5b59fe5cb6998d14c9391ae2c38760c9c67b6450789a9eda22a07b27ea221d`,
  `Cuadro 7!BV16:BV18`; year/percent/header/domain support is returned per row.
- ENTIC: `https://www.dane.gov.co/files/operaciones/ENTIC/anex-ENTICHogares-2024.xlsx`,
  SHA256 `6283b263022f53beeeac489c4b8aa9246fefe24653521929b0ab35439d4441e7`,
  `Mod.4-10` J/P/V × 16/19/22; `D12` defines the conditional AI-user universe.

## Search and disjoint next work

General useful search should route to three explicitly different result types:
executable questions (closed recipes/briefs), source-cited published estimates,
and metadata discovery. Actual local survey searches returned videojuegos 24,
internet 126, cuidado 30, gasto 157 studies/publications; these counts do not
mean all matching studies have estimates. Do not allow a keyword match or a
catalog title to create a projection or SQL query.

The saved release probe
`artifacts/releases/source-mapping-20260908/decision-reads-r2.json` reports
`document_search`, `agent`, `metric_execution`, `report_drafts` degraded. This is
dated evidence, not a fresh live status check. The presence of corpus/catalog
records is not proof that document contents are indexed or searchable. General
corpus search needs its own promoted-index and serving acceptance; do not promise
it from the 121k foundation denominator.

Disjoint implementation after review:

1. This scope: the new survey brief service/tests and this matrix only.
2. Main: API models/protocol/entrypoint and bounded BFF/UI integration, preserving
   full row citations, truncation, fixed answered question and partial states.
3. Separate market-context owner: DANE activity/CENU/municipal profiles and their
   exact-grain context composition, without changing survey readers.
4. Separate recipe owner: contract-type brief or separate SIPSA/EGIT context,
   without changing survey service/registry/source semantics.

Do not parallelize edits to shared planners or central ontology. No arbitrary
SQL, new bulk ingestion or central foundation rebuild is needed for this slice.

Finance ratios remain blocked on currency/scale/taxonomy/filing selection;
test-marked SIEP series remain blocked for production statistics. SECOP process
and supplier joins are not proven by equal identifiers or a small match sample.
REPS/health capacity, education, energy, transport and spatial opportunities in
the old report need their own exact semantics/access proof before implementation.

## Reproduction and evidence pointers

Run focused acceptance with a worker-unique temporary root:

```sh
.venv/bin/python -m pytest ops/tests/test_survey_briefs.py \
  --basetemp artifacts/tmp-survey-briefs-unique-run
.venv/bin/ruff check ops/runtime/survey_briefs.py ops/tests/test_survey_briefs.py
.venv/bin/ruff format --check ops/runtime/survey_briefs.py ops/tests/test_survey_briefs.py
```

Tests use the actual shipped source replays for acceptance. Separate deliberately
altered in-memory rows exercise rejection/partial/null/zero contracts, never
production claims. No API/frontend or live release acceptance is implied.

Primary local references:

- [Source foundation contract](SOURCE_FOUNDATION_CONTRACT.md)
- [Current scoped semantics](SOURCE_SEMANTICS_2026_09_08.md)
- [Current product-use scope](USING_COMPANY_AND_SURVEY_INTELLIGENCE.md)
- [Decision recipes](DECISION_READS.md) and [briefs](GUIDED_DECISION_BRIEFS.md)
- [Household source evidence](../releases/native_stack_r1/data/household-indicators/REPORT.md)
- [Cultural source evidence](../releases/native_stack_r1/data/survey-indicators/README.md)
- [Projection mappings](../releases/native_stack_r1/data/ontology-mappings.json)
- [Survey runtime](../ops/runtime/survey_reads.py)
- [DANE runtime](../packages/cpdi-geography/src/cpdi_geography/dane_profile.py)
- [Current three-metric brief context](../packages/cpdi-metrics/src/cpdi_metrics/decision_context.py)
- Saved directory acceptance: `artifacts/releases/rues-seek-worker-r4-20260908/snapshot-r4/`
  `main-same-root-final-result.json` and `main-official-brand-crosscheck.json`.

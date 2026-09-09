# Verified published survey indicators — local handoff

Version: `survey-indicators/1`. This is a **partial, aggregate-only** extraction
of official DANE annexes, not complete survey-variable or all-DANE coverage.

## Runtime contract

`manifest.json` declares `files[filename] = {sha256, records}`. The runtime payload
is `indicators.jsonl.gz`: one observation object per line, no enclosing object.
It contains 5,330 published source-cell observations: ECC 691 = 1,274;
ENUT 910 = 3,678; ENLEC 550 = 378. Repeated published totals across different tables
remain distinct source observations; these counts are **not unique questions**.
Do not sum rates, totals repeated across tables, or overlapping response categories.

Every row carries `indicator_id`, numeric-string `study_id`, `family`, `topic`,
`label`, `question`, `period`, `reference_period` (nullable),
`geography: {level, code, label}`, `geographic_scope`, `cohort`, `population`,
`denominator`, `unit`, numeric finite `value`, `published_value`, `source_url`,
`source_sha256`, `source_locator: {sheet, cell, supporting_cells, notes}`,
`confidence_interval`, `coefficient_of_variation_percent`,
`method: official_published_estimate`, and `caveats`.

Geography codes are null: no administrative codes were inferred from regional
names. Confidence intervals preserve either published bounds (ENUT, 95%) or
published IC± half-widths (ECC/ENLEC, level null where not verified). No confidence
limits, survey weights, or estimates are calculated from respondent samples.

Units are `percent` (0–100), `books_per_person`, or
`minutes_per_participant_day`. ENUT hh:mm is converted exactly to minutes;
`published_value` retains hh:mm. Duration denominators are participants in the
specified activity, **not the whole population**. Their counts remain null when
not explicitly published. Published population counts used for denominator checks
retain the source unit `thousand_persons`, without scaling or reweighting.

## Essential interpretation boundaries

- ECC 2020 covers municipal seats (cabeceras), not rural Colombia. Sex, age and
  six-region domains remain source-specific. Recall windows vary (12 months,
  six months, month, week); a missing window stays null.
- ENUT September 2024–August 2025 has two separately published geographic scopes:
  `comparable_previous_waves_2024_2025` and `eight_regions_2024_2025`.
  **Display this scope** alongside national values. Men's paid-work participation
  is 55.9% in the comparable annex and 56.1% in the expanded annex; these are not
  conflicting estimates for an identical domain. Historical 2020–21/2016–17
  blocks are excluded, not relabelled as the current wave.
- ENLEC 2017 mean books among book readers rounds to 5.1; the separately published
  all-person mean is 2.7. Reading/writing exclusions are retained in `population`
  and caveats. Never substitute one denominator for another.
- No municipal interpolation, respondent linkage, company linkage, or blanket
  semantic approval follows from these results.

## Coverage and known gaps

All 18 official ECC 2020 topic annexes contribute actual estimates: events,
reading, cinema, Colombian films, television/radio/music, videos/games, cultural
spaces, training/practice, internet, and activities with children under five.
Selected national, sex, age, regional and conditional-frequency tables are
materialized. Creative-practice breakdowns are conditional on people who reported
some cultural practice, not all residents.

Both full-period ENUT annexes contribute paid/unpaid work, own-use production,
related activities, food preparation, clothing, household maintenance/purchases,
care, support, volunteering, global work load and personal activities. Detailed
activities are national by sex; umbrella measures additionally retain the
published domain/region/age slices. Labor-status, ethnicity, migration and
attitudinal tables are outside this reviewed extraction.

All four ENLEC annexes contribute national/urban/rural reading, writing, library
attendance and under-five activities. City-column layouts and remaining tables
are not materialized. `manifest.coverage` enumerates every materialized and
unmaterialized table with its reason. Other survey families are owned by the
separate household-indicators/discovery integrations, not claimed here.

The official ENUT departmental link returned HTTP 404 on 2026-09-08. Its error
body is not parsed as a workbook or retained as a production payload. No
departmental estimates are invented. The public ENLEC workbooks succeeded through
P07 despite the web-search renderer reporting access errors for some links.

## Provenance and verification

- `acquisition.json`: P07-managed public HTTPS observations and whole-source
  SHA-256 hashes. Only www.dane.gov.co is allowed; no signed origin was needed.
- `evidence.json.gz`: selected aggregate source cells, headers and footnotes,
  bound to source URL/hash and worksheet. No raw workbook or microdata payload.
- `headline-controls.json`: ten independent published website headline checks
  against actual annex cells, with page hashes and short matching excerpts.
- `study-bindings.json`: exact ANDA idno/title bindings for 550 (ENLEC 2017),
  691 (ECC 2020) and 910 (ENUT 2024-2025), pinned to the compressed study-registry
  SHA-256. Each binding retains the 1-based registry ordinal, original provenance
  and exact metadata URL, in the same format as household-indicators. This binds
  identity/wave only, not blanket approval of registry metadata. In particular,
  ECC's registry idno/title says 2020 but its collection-date claim says 2019;
  that discrepancy does not override the verified published annex periods.
- `verification-tests.log`: focused tests against this generation.

There is currently no standalone cultural-row JSON Schema. The row contract is
documented above and enforced by `cpdi_source_web.survey_indicators.validate_row`;
the API's typed response model is maintained by the main integration.

Offline binding-only replay (does not rewrite indicator/evidence payloads):

```sh
.venv/bin/python releases/native_stack_r1/build_survey_indicators.py --bind-studies
```

The extractor independently checks published numerator/denominator ratios within
source rounding precision; it never replaces a published value with that ratio.
The XLSX cell extraction was independently compared using the bundled read-only
openpyxl reader: all 4,056 retained XLSX observations across six workbooks matched.
Legacy XLS uses the existing build-time fastexcel dependency with `skip_rows=0`
and no header removal, preserving absolute cell addresses. Neither dependency is
required by the runtime `survey_indicators` module.

Rebuild using an explicit temporary directory outside Git:

```sh
.venv/bin/python releases/native_stack_r1/build_survey_indicators.py \
  --scratch /tmp/your-survey-scratch --retrieve --build
SURVEY_RAW_SCRATCH=/tmp/your-survey-scratch .venv/bin/pytest -q \
  packages/cpdi-source-web/tests/test_survey_indicators.py
```

Retrieval is explicit, serial and bounded (1 request/sec, two transport attempts,
24 MiB per response, 64 MiB total, at most 30 workbooks, 65-second per-fetch cap).
Ordinary runtime reads never contact DANE. The builder validates the complete
new generation before writing any release payload, and writes its manifest last.
Raw published workbooks stay outside Git and may be removed after independent
spot-checks; rerunning the tests without the scratch directory remains offline.

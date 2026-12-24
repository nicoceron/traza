# territory

`crates/territory`, port 3912, migrations `p05_0052`–`0053`, `messages/territory.tsv`,
`e2e/tests/territory.spec.ts`. Requirements R033–R040, R067, R068.

People come here to decide where: **is there a market for this here, compared with there, and what
if my assumptions hold?**

## Operations (28)

`buyers.answerability`. `geographies.` search profile. `surveys.` brief search get indicators.
`decisions.` list read. `consumer_briefs.` save preview. `published_consumer.` save catalog
preview. `profile_briefs.` save catalog preview. `territory_briefs.` save preview. `scenarios.`
save evaluate revise compare_retained edit_preview. `metrics.` list run. `anomalies.` list review.

## Pages

- `/markets`: start with a question and a place, never with an alphabetical first department. A
  place page tells in one screen who lives there, what the economy is made of, work, connectivity,
  spending, with the period and source of each figure. Comparing two to four places uses a shared
  scale and says when two figures cannot be compared. Saving makes evidence for a case.
- Consumer evidence: published survey estimates by cohort with interval, population and period. A
  survey that only has metadata is a lead, not an answer.
- "¿Se puede responder?" (`buyers.answerability`): says which part of a market question public data
  answers and which it does not.
- `/scenarios` (keep its query parameters): inputs with their source, editable assumptions, the
  formula in words, the result and how much it moves with each assumption; compare saved ones.
- Old query parameters of `/markets` in `apps/web/src/router.tsx` keep working.

Charts use `ui::chart::Chart`. The department map is a server-drawn SVG from
`releases/native_stack_r1/data/geography/`; every map has the same data as a table.

## Old files

`cpdi_geography/`: backbone, dane_profile, divipola_names, repository, resolver, crosswalk,
profile_capture. `ops/runtime/`: decision_reads, survey_reads, survey_briefs, published_consumer,
promote_dane_profile. `contracts/`: profile_briefs, market_answerability, scenarios,
scenario_comparison, consumer_briefs, published_consumer, published_indicators, territory_briefs,
decision_reads, metrics, quality. `source_web/`: household_indicators, survey_indicators.
`source_nada/`. `source_socrata/`: decision_reads, agricultural_semantics. `metrics/`: registry,
service, domains, curation, decision_context, production. `app_state/scenario_work`.
`reports/`: scenarios, consumer_briefs, profile_briefs, published_consumer, territory_briefs
(their report view belongs to `reports`, which asks you for the drawing through `Hook::show`).
`parsers/sdmx`.

The files already in the repository under `releases/native_stack_r1/data/` (DANE backbone,
household and survey indicators, DIVIPOLA, department polygons, semantics) are published
reference data that the old application ships. Ship them embedded and compressed in this crate
(`crates/territory/data/`), only the parts that are used, loaded once at first use. They are not
"downloading data". Statistics that the old application read live come from the lake.

## Others need from you

`places::{find, get, name}` (DIVIPOLA lookups by code and by name, no network), `profile(...)`,
`Hooks::market` (what statistics say about a market, for a new case) and `Hooks::show`, a `Finder`
of departments and municipalities.

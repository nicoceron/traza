# Useful datasets and connections — evidence-backed assessment

This is a product-development map, not a claim that every source is ready.
The current inventory has **22,120 registry records**, reconciled to **121,711
source objects** (including pages, services, distributions and archive members).
The offline assessment found **zero missing current-registry identities** in
either direction. These denominators are not interchangeable with distinct
datasets or approved business mappings.

The assessment streamed all retained source-ledger and profile evidence, not
every remote row. It also traversed 46,073 historical sampled table/module
occurrences with 1,637,751 field profiles. Repeated files, editions and metadata
tables remain separately counted. It used no network, retained no new raw
values, created no semantic approvals, and removed its temporary SQLite index.
Measured peak RSS was about 178 MiB on this Mac.

## What is already usable within a defined scope

- The versioned DANE backbone: departmental GDP and sector activity, population,
  economic-unit counts, poverty/Gini, municipal value added, city/national IPC,
  GEIH labor indicators and a matched-market SIPSA comparison. **10 publications,
  13 output projections**, not 23 datasets. The new ontology bridge validates
  all 62 output fields and 31,562 projection-row occurrences (some IPC views
  overlap). These are derived public aggregates, not raw-workbook approvals.
- Four scoped Socrata source contracts: SECOP contract aggregates (`jbjy-vk9h`),
  company identity/context (`6cat-2gcs`), RNT registration cohorts (`thwd-ivmp`),
  and EVA crop aggregates (`uejq-wxrr`). Those contracts exclude unrelated or
  unresolved fields; in particular, 6cat financial units remain unapproved.
- OFAC and UN organization-screening source extensions. They produce source
  evidence and review candidates, not automatic clearance or a legal verdict.

This describes implementation/evidence scope. Deployment of a newly generated
contract must be established by a separate release receipt.

## Useful additions with concrete supporting sources

Each row identifies its exact evidence group in the machine-readable assessment.
All required literal field keys in those groups were found in retained profiles
or declarations. Field existence alone does not establish business meaning,
national coverage, current freshness, or a safe cross-source join.

| Group | Sources or scoped modules | Useful product capability | Unresolved condition |
| --- | --- | --- | --- |
| U01 Procurement | `jbjy-vk9h`, `p6dx-8zbt`, `qmzu-gj57`, `36vw-pbq2` | Buyer/category demand, supplier participation, process-to-contract history | Test process references and supplier identifier namespaces; SECOP I and II IDs differ |
| U02 Public finance | `22ah-ddsj`, `4f7r-epif`, `28y9-jj6s` | Budget pipeline, commitments versus payments, royalty-funded activity | Currency/scale, account charts, BPIN references and cumulative periods |
| U03 Company filings | `pfdp-zks5`, `prwj-nzxa`, `6cat-2gcs` | Financial trends and filing consistency | Filing/instance, taxonomy, consolidated versus separate accounts, restatements and units |
| U04 Lending/FX | `w9zh-vetq`, `qzsc-9esp`, `32sa-8pi3` | Financing conditions and exchange-rate context | Rate weighting/annualization; overlapping editions; TRM validity intervals |
| U05 Education | `nudc-7mev`, `ji8i-4anb`, `upr9-nkiz` | Territorial education access and higher-education program supply | Indicator denominators, program status and code versions; programs are not graduate counts |
| U06 Skills/labor | `28vu-5tx7`; ANDA 900 occupied/non-occupied modules | Training cohorts and labor-market segmentation | Survey design, weights, occupation crosswalks and disclosure control |
| U07 Health supply/prices | `c36g-9fc2`, `3he6-m866` | Provider-site lookup and comparable medicine-price evidence | Registration is not staffed capacity; medicine presentation/channel/unit must match |
| U08 Health coverage | `23gb-dhmd`, `26um-zdwn` | Local insurance coverage and recorded morbidity | Reporting universe and geography; counts are not automatically prevalence or unique patients |
| U09 Energy/logistics | `339g-zjac`, `3ebi-d83g`, `4is2-3nif`, `fdvb-hsrf` | Fuel dispatch, local electricity service, tariff and production context | Explicit units, coverage and period; tariff components do not equal bills |
| U10 Large utility tables | `gw2d-7n7y`, `endg-udcv` | Consumption/connection investigation | Exact-count and sparse-field recovery are tracked separately; presence is not semantics |
| U11 Environment | `g4t8-zkc3`, `kekd-7v7h`, `28sd-dsje`, `2jrp-f4m5` | Air, station-weather and emissions-factor context | Units, sampling frequency, missingness and factor methodology; no company attribution from proximity |
| U12 Tourism | `thwd-ivmp`, `2fsd-7enq`; ANDA 864 tourism module | Registered supply and domestic-tourism analysis | Registrations/attractions are not occupancy; survey weights and regional scope |
| U13 Trade | `5fct-ib9u`, `gaic-b8aw`; Comtrade preview | Product/territory export patterns | Units and revision overlap; exports do not prove unmet demand or identify buyers |
| U14 Agriculture/connectivity | `uejq-wxrr`, `n48w-gutb` | Crop-origin context and digital access | Crop state/cycle, geography/year; subscriptions are not unique households |
| U15 SIEP | Exact flow/DSD records for DEUE, GEIH and EMICRON | Business demography, survival and labor indicators | Per-flow meaning, units/codelists, series bounds and compatible statistical universes |
| U16 Business structure | ANDA 875 EMICRON location module; CENU characterization descriptor | Economic-unit structure and supported territorial aggregates | Internal module keys/weights; CENU descriptor here is catalog-only |
| U17 Industrial environment | ANDA 913 `ANONIMIZADO_CAP4_24.sav` | Weighted industry/water-use analysis | Questionnaire units, region/activity codes, expansion factors and intensity denominators |
| U18 Geography | Exact ICDE DIVIPOLA, equipment and economic-unit service/layer records | Geographic crosswalks and establishment context | Version, full layer identity, CRS, axis order and geometry validation |
| U19 Spatial access gaps | Exact solar-brightness, ZIDRES and grouped-economic-unit records | Candidate location constraints and resource context | Catalog/map availability does not prove retrievable features or engineering suitability |
| U20 Thematic workbook gaps | DANE thematic records 1007, 1002, 1063 (EMA/ELIC/exports candidates) | Accommodation, construction and trade context | Exact workbook revision, sheet/cell schema, units and coverage still need binding |

The exact long ANDA member and ICDE layer identities, evidence-file hashes,
line/JSON pointers, field keys, missingness and limitations are in
[grouped-opportunities.json](../artifacts/useful-datasets-20260907-r2/grouped-opportunities.json).
Titles there are publisher claims, not the basis for approval. No sibling
archive member, similarly named school, or same-schema table inherits approval.

## Combined workflows to implement in order

1. **Company 360:** reviewed NIT identity → bounded procurement and filing
   partitions → independent screening evidence → cited dossier and review queue.
   Resolve filing units and process/supplier joins before new financial claims.
2. **Territory Opportunity:** shared DANE backbone → education, health, business,
   energy and procurement context using compatible geography and time contracts.
   Population/industry growth is context, not proof of a particular product's demand.
3. **Sector workflows:** tourism supply/demand, crop markets, industrial resource
   use and export trends, with explicit sector codes, survey universes and units.
4. **Monitoring:** versioned shared refreshes plus entity-specific deltas; retain
   evidence/report history, remove scratch partitions and joins after processing.

These are combinations to validate, not newly delivered features. The prior
108 individual and 20 combined hypotheses remain hypotheses; their exact
source references were reassessed in
[hypothesis-reassessment.json](../artifacts/useful-datasets-20260907-r2/hypothesis-reassessment.json).

## Coverage and limitations

At this assessment snapshot, 31,048 known source objects have retained profiles
but still need mapping, while 90,618 are catalog-only **in this evidence layer**.
For current registry records the corresponding counts are 8,369 and 13,706.
Historical evidence elsewhere may exist; neither category means useless or
never inspected. Four registry objects have existing scoped executable
projections. DANE and sanctions extensions are counted separately.

The full first layer is **not complete**: source revision/access, meaning, units,
grain, statistical universe, terms and safe joins still need source-specific
evidence. No unavailable source was dropped or relabeled ready. Newly recovered
requests may supersede this assessment's older terminal-error references; see
the append-only terminal recovery ledger and the later release report.

Reproduce with the existing environment:

```sh
uv run python artifacts/useful-datasets-20260907-r2/build_report.py
```

[Scan coverage](../artifacts/useful-datasets-20260907-r2/scan-coverage.json),
[validation and resource use](../artifacts/useful-datasets-20260907-r2/validation.json),
[input hashes](../artifacts/useful-datasets-20260907-r2/input-evidence.json),
[DANE projection contracts](../artifacts/dane-ontology-20260907-r2/dane-projection-contracts.json).

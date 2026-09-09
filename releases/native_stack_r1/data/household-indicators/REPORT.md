# Household/market published indicators — scoped release handoff

Status: **ready for main integration; published-aggregate coverage remains partial**.
No API, shared importer, ontology, agriculture evidence, git history or deployment changed.

## Frozen runtime interface

- Directory: `releases/native_stack_r1/data/household-indicators/`.
- `manifest.json`: `version: "survey-indicators/1"`; `files` maps filenames to
  `{sha256, records}`. All declared artifacts are hash-verifiable locally.
- `indicators.jsonl.gz`: **56 rows**, six families: 50 bound to the six existing
  ANDA studies, plus six explicitly typed official-publication observations.
  Gzip SHA-256: `7d686b9744e9d5e71f833a51af8812e412d173d68c7d35a88c7b8d046c4a9e33`.
- `publications.json`: `version: "survey-publications/1"`, `items: [one record]`;
  SHA-256: `f299e690359c3e27d50dc290e12ffb55c503883fb24d61dbb1384f91d994da57`.
  EGIT 2026-Q1 has ID `publication-98cf2f8ab1e3a58eb34e2aaf`, computed as
  `"publication-" + sha256(json.dumps([source_url, period], separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()[:24]`.
  This is a local official-publication identity, never an invented ANDA catalog ID.
- Rows contain the agreed indicator, study, label, family, period, population,
  geographic level/code/label, numeric value, unit, source URL/hash, exact
  worksheet/cell/context, confidence interval and explicit limitations.
- No duplicate full indicator JSON is retained. `cell-evidence.json` contains
  only selected actual published cells and their contextual headers/footnotes.
- Public runtime import:
  `from cpdi_source_web.household_indicators import load_household_indicators`.
  `load_household_indicators(path)` returns a dictionary with `rows` (56),
  `publications` (a list of one metadata record), `version`, `sources`, `gaps`,
  `limitations` and `status`. It pins the original cell-receipt SHA, checks manifest
  hashes/counts, replays full indicator/publication semantics, rejects nonfinite
  values and validates all six ANDA bindings against the current sibling
  `survey-discovery/studies.jsonl.gz` hash and exact selected registry records.
  The P25 builder imports this public implementation; runtime needs no builder,
  repository-root discovery, workbook library or network access.

## Exact source scope and independent spot-check locations

All six original public annexes were removed after MAIN authorized cleanup following
its independent spot-check. The cleanup command verified all six exact SHA-256
pins before deleting any input, then removed the empty `.scratch/` directory.
No respondent microdata was downloaded. The table below records the former scratch
filenames and the exact reviewed source locations; it does not imply files remain.

| Scratch file | Runtime study / period | Live rows | Actual worksheet / value cells |
|---|---|---:|---|
| enph.xls | 566 / 2016-2017 | 13 | `Cuadro 13_División!F17:F29` |
| entic.xlsx | 909 / 2024 | 9 | `Mod.4-10`, columns J/P/V, rows 16/19/22 |
| ecv.xlsx | 905 / 2025 | 6 | `Cuadro 7!BV16:BV18`, `Cuadro 9!BD15:BD17` |
| egit.xlsx | 864 / 2024-Q1 | 6 | `1. Visitante interno!BJ11/BJ17/BJ23`, `8. Gasto promedio día turismo!BJ10/BJ11/BJ15` |
| egit.xlsx | official publication / 2026-Q1 | 6 | `1. Visitante interno!BW11/BW17/BW23`, `8. Gasto promedio día turismo!BW10/BW11/BW15` |
| emicron.xlsx | 914 / 2025 | 7 | `A1.10_24C!B15:B17`, `G.1_24C!B28`, `I.1_24C!C15/H15/J15` |
| multipurpose.xlsx | 743 / 2021 | 9 | `Cuadro 204A!I16`, `Cuadro 205D!J15:J22` |

Source URL, exact SHA-256, byte count and observation time are retained per source
in `acquisition.json` and `cell-evidence.json`. `study-bindings.json` pins the
retained ANDA registry SHA, selected record ordinals, exact study identifiers,
titles and metadata URLs. In particular, 909 is ENTIC **2024**, 905 is ECV **2025**,
and newly added 914 is EMICRON **2025**.

## Meaning boundaries

- **ENPH:** historical nominal monthly expenditure, in **thousands of pesos** per
  household acquiring the category, not a current all-household demand estimate.
  F15 gives the denominator/scale; A7 gives monthly basis and 2016-2017 vintage.
  The export identifies Colombian pesos (COP), without currency conversion.
- **ENTIC:** activities conditional on people aged 5+ who used AI through internet,
  not percentages of all people or all internet users. D12 defines that universe;
  A128 specifies 95% confidence for the published margins. C.1!A117/A119 explicitly
  attribute the basic household ICT table to **ECV**, so it was not counted as
  ENTIC-derived coverage. National, urban and rural domains remain separate.
- **ECV:** 2025 household internet access is a percent, not the thousands-scaled
  count beside it. Housing deficit's denominator explicitly excludes households
  in traditional indigenous dwellings (Cuadro 9!AX12). Only national/urban/rural
  totals are selected, not all ECV content or all departments.
- **EGIT:** 24 cities/metropolitan areas, people aged 10+ for visitor shares and
  COP per traveller per day for spending. BJ8 explicitly labels 2024-Q1 and BW8
  labels 2026-Q1. Six actual 2026-Q1 cells are now included with
  `record_type: "official_publication"`, `anda_study_id: null`, `unbound_anda: true`.
  They are never mislabeled study 864. Publication metadata uses the exact retained
  A5 headers, with scoped approval only for the six selected published cells;
  `semantic_approved: false` preserves the lack of blanket publication/microdata
  semantic approval. The source explicitly reports no 2025 operation/results
  (visitor sheet A32), and changed reference period/collection mode in 2024 (A31).
  Unknown confidence levels remain null; published margins and CVs are retained.
- **EMICRON:** the selected annex is **24 cities/AM**, not national coverage or a
  formal-company directory. Published estimates of microbusinesses and occupied
  people retain their fractional precision, not invented integer census counts.
  Revenue and value added are annual nominal **thousands of pesos**, as printed
  in H14/J14 under year 2025. Device possession is conditional on microbusinesses.
  Published interval endpoints are retained; confidence level remains unverified.
- **Multipurpose:** historical 2021 Bogotá urban pet ownership and selected
  Cundinamarca municipality/area internet access. Cabecera and rural cells are
  not treated as municipality-wide estimates. No regional value is distributed
  to other places. All geographic codes remain null pending approved crosswalks.

No person, household, social-profile or company-identity joins are authorized.
No survey weights, three-row sample estimators, interpolated values or synthetic
fixtures are used. Precision measures absent from the selected cells remain null;
published CVs and notes are preserved, not equated with blanket usability.

## Source documentation reviewed before extraction

- [ENPH official release](https://www.dane.gov.co/index.php/estadisticas-por-tema/pobreza-y-condiciones-de-vida/encuesta-nacional-de-presupuestos-de-los-hogares-enph)
- [ENTIC Hogares official release](https://www.dane.gov.co/index.php/estadisticas-por-tema/tecnologia-e-innovacion/tecnologias-de-la-informacion-y-las-comunicaciones-tic/encuesta-de-tecnologias-de-la-informacion-y-las-comunicaciones-en-hogares-entic-hogares)
- [ECV 2025 official release](https://www.dane.gov.co/index.php/estadisticas-por-tema/salud/calidad-de-vida-ecv/encuesta-nacional-de-calidad-de-vida-ecv-2025)
- [EGIT official release](https://www.dane.gov.co/index.php/estadisticas-por-tema/servicios/turismo/encuesta-de-gasto-interno-en-turismo-egit)
- [EMICRON official release](https://www.dane.gov.co/index.php/estadisticas-por-tema/mercado-laboral/micronegocios)
- [Multipurpose official release](https://www.dane.gov.co/index.php/estadisticas-por-tema/pobreza-y-condiciones-de-vida/encuesta-multiproposito)

The DANE/company discovery review, shared survey implementation plan and full
spreadsheet skill were read. The skill's read-only extraction guidance led to
retaining exact cells/headers and published estimates rather than constructing a
new estimated workbook. openpyxl read-only and xlrd on-demand APIs were checked
against their official documentation before parsing.

## Verification and remaining work

- Six actual P07-managed requests, **one attempt per source**, one request/second,
  each under 8 MB, combined **10,916,520 bytes** (30 MB configured ceiling).
  All HTTP 200. No CAPTCHA, authentication, redirects or whole-catalog crawl.
- **56/56 selected value cells re-opened and checked against original workbooks**;
  source hashes pinned before parsing. **56 rows** now exported to gzip; the six
  new publication rows use already-retained actual cells, with zero new requests.
- `uv run pytest tests/e2e/test_household_indicators.py -q`: **27 passed**.
  Tests use only real retained receipts, including exact scale/denominator/year,
  unknown ANDA IDs/intervals, partial geography, bounded downloads and source hashes.
  Adversarial checks mutate only temporary copies of real receipts: rehashed
  value/unit/population/ID/hash corruption, nonfinite values, publication metadata,
  forged cell provenance, changed registry hashes and incorrect ANDA bindings all
  fail closed. No corruption input is a production statistic or retained artifact.
- Before the publication extension, actual `SurveyReads` initialization loaded counts
  **566:13, 909:9, 905:6, 864:6, 914:7, 743:9** from this companion artifact.
  MAIN/Gibbs own publication-aware API/frontend integration and its verification.
  The installed public module independently loads all 56 rows in isolated Python
  with no `openpyxl`, `xlrd` or `releases.native_stack_r1` imports. Ruff is clean.
- Web reader's unsupported-XLS/XLSX display responses were tool-format limitations,
  not source failures; the bounded managed downloads all succeeded. openpyxl's
  unsupported web-extension warning occurred during read-only parsing; no workbook
  was rewritten. No source failures occurred. Specific semantic gaps are above and
  in the builder's machine-readable `gaps`.
- MAIN reported independent bundled-openpyxl verification of ENTIC's D12 AI-user
  denominator, J16=90.4, K16=0.95 and A128's 95% confidence level; EMICRON's
  24-city domain, H14/J14 thousands-of-pesos units and H15/J15 values; and
  Multipurpose's Bogotá urban pet percentage I16=40.24434699. This is MAIN's
  reported independent check, separate from the builder's 56-cell re-open check.
- With explicit MAIN authorization, `--remove-verified-workbooks` completed:
  **6 original annexes / 10,916,520 bytes removed**, empty scratch directory
  removed, deletion receipt and manifest updated. No semantic rules changed.
  No deployment or UI acceptance is claimed here.

## Recovery

The deleted files are not retained locally by this sidecar. They are re-downloadable
from the original official public URLs below, also preserved with their original
hashes in `acquisition.json`. Future source revisions may differ; compare hashes
before treating a re-download as the same evidence. No recovery download was made.

- [ENPH 2016-2017 annex](https://www.dane.gov.co/files/investigaciones/boletines/enph/total-nacional-enph-2017.xls)
- [ENTIC Hogares 2024 annex](https://www.dane.gov.co/files/operaciones/ENTIC/anex-ENTICHogares-2024.xlsx)
- [ECV 2025 series annex](https://www.dane.gov.co/files/operaciones/ECV/anex-ECV-Series-2025.xlsx)
- [EGIT 2026-Q1 annex with historical quarters](https://www.dane.gov.co/files/operaciones/EGIT/anex-EGIT-Itrim2026.xlsx)
- [EMICRON 2025 24-city annex](https://www.dane.gov.co/files/operaciones/EMICRON/anex-EMICRON-24Ciudades-2025.xlsx)
- [Multipurpose 2021 household annex](https://www.dane.gov.co/files/investigaciones/multi/Anexo_hogares_EM_2021.xlsx)

# Reference data inside the program

Published by DANE and IGAC, copied from `releases/native_stack_r1/data/` of the old application
and packed with `zstd -19 --long=24`. Nothing here was downloaded for this crate. `src/data.rs`
opens each file once, when something first needs it.

| File | What it holds | Copied from | Published by |
| --- | --- | --- | --- |
| `dane-2026-09-04.json.gz` | GDP, production by activity, population projections, economic units, poverty, prices and work: 33 departments, 1,122 municipalities, Colombia. Exact bytes of the old release (SHA-256 `0586cd8f183240cd78d83574ce2e80a4ca88fd820cbf1f89310695d8d7faf23e`), because saved evidence names that digest | `dane-decision-backbone-2026-09-04.json.gz` | DANE. Each table keeps its address, date and digest under `sources` |
| `dane-meanings.json.zst` | Reviewed meaning, unit and scope of the 13 tables above | `ontology-mappings.json`, `source_extensions` | This project |
| `estimates.jsonl.zst` | 5,386 published survey estimates, one canonical JSON row per line, with interval, cohort, population and cell of origin | `survey-indicators/` and `household-indicators/`, `indicators.jsonl.gz` | DANE. Each row keeps its address and digest |
| `studies.json` | The nine surveys and one bulletin those estimates come from | `study-bindings.json` and `publications.json` of both folders | DANE |
| `divipola.tsv.zst` | Code and name of 33 departments, 1,122 municipalities and 8,161 populated centers, as observed on 30 December 2024 | `geography/divipola-observed-2024-12-30.json` | DANE, datasets `vcjz-niiq`, `gdxc-w37w` and `xaxy-8nri` of datos.gov.co |
| `departments.json.zst` | Outline rings of the 33 departments, longitude and latitude | `geography/colombia-departments-igac-2024.geojson.gz` | IGAC 2024 through geoBoundaries, CC BY 4.0. Maps drawn with it carry that credit |
| `industry.json.zst` | Reviewed correspondence between CIIU Rev. 4 A.C. (2022) and other classifications | `packages/cpdi-contracts/src/cpdi_contracts/reviewed/industry-crosswalk-v1.json` | This project |
| `answers.json` | What public data can and cannot answer about a market, for each kind of buyer | Written from `packages/cpdi-contracts/src/cpdi_contracts/market_answerability.py` | This project |

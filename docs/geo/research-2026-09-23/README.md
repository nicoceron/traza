# Geo exploration evidence — 23 September 2026

Research inputs for [Geo Analytics](../../GEO_ANALYTICS.md), moved from the
untracked `outputs/geo-service-exploration-20260923/` folder of the data-audit
checkout so the product repository keeps them.

- [REPORT.md](REPORT.md) — first inventory of DANE, Socrata and ICDE spatial sources.
- [REFERENCE_REVIEW.md](REFERENCE_REVIEW.md) — frame-by-frame review of the five
  reference WebGIS recordings the service is benchmarked against.
- [BROADER_OPPORTUNITIES.md](BROADER_OPPORTUNITIES.md) — sources beyond the
  materialized subset (Catastro, flood scenarios, stations, suitability, crashes).
- `*-probes*.json`, `summary.json`, `*-candidates.json`, `dane-service-inventory.json`
  — bounded live-probe receipts and metadata inventories. No feature values or
  personal attributes are retained.

The 6 MB `dane-layer-inventory.json`, `broader-external-candidates.json` and the
probe scripts remain in the original folder; they can be regenerated from
`dane-geoportal-services.jsonl.gz` and are not needed to run the product.

# P13 production quality registry

`build_production_quality_registry` is the single P21 composition entrypoint.
P21 supplies its already-configured, read-only snapshot loader and may supply
verified source count receipts:

```python
from cpdi_quality import build_production_quality_registry

quality_registry = build_production_quality_registry(
    lambda request: _quality_snapshot(lake, request),
    source_count_receipts=verified_count_receipts,
)
quality = QualityRunner(quality_registry, snapshot_resolver, clock.now_utc)
```

The factory emits rules for all registered P15 curated domains and the released
Socrata/P12 ingestion boundaries. It contains no network or persistence I/O.
Source-specific behavior is declarative policy data (`IngestionBoundarySpec`),
not an orchestration branch.

The Socrata boundary includes the supplemental `6cat-2gcs` row-envelope input
used by P09's review-gated company-profile normalization. Its source system and
dataset identity remain `socrata-www-datos-gov-co` and `6cat-2gcs`; the
Supersociedades web landing page is catalog-only and is not a materialized P13
quality boundary.

If a count receipt is absent, the matching source-count rule returns `error`.
It never treats an unavailable count, missing evidence, unresolved geography,
or ambiguous entity as a successful quality result. Count receipts should use
the following safe fields: `receipt_id`, `expected_count`, `evidence_id`,
`evidence_type`, `object_id`, `source_revision_id`, `label`, `access_class`,
and optional `target_ids`.

# P21 source-to-silver normalizer binding

P21 deliberately does not infer a silver table by copying parser output. When
no override is supplied, P21 composes the producer exports from
`cpdi_source_socrata.SOCRATA_SILVER_REGISTRY` and
`SOCRATA_SILVER_NORMALIZER`, `cpdi_source_web.SILVER_NORMALIZER_REGISTRY`,
and the GEIH `build_geih_2026_mapping` / `NadaGeihAggregateNormalizer` factory
pair. An explicit empty override remains fail-closed with
`SOURCE_NORMALIZER_UNAVAILABLE`.

The source package follow-up binding is one of these equivalent forms:

```python
RuntimeOverrides(
    normalizer_registry={
        source_system_id: normalizer,
    }
)
```

or a registry object with:

```python
resolve(
    *,
    source_system_id: str,
    source_asset_id: str,
    source_contract: TableContract,
    target_contract: TableContract,
) -> normalizer | None
```

The default composite resolves exact targets from Socrata external dataset
identity, P12 official profile identity, and the GEIH NADA study identity. It
registers qualified producer targets without cloning parser contracts:
`silver.secop_procurement_demand`,
`silver.supersociedades_company_financial_ratios`,
`silver.sipsa_price_availability_trends`, and
`silver.labor_geih_aggregates` are exact P06 commit targets. The normalizer is
an object with `normalize(batches, *, source_system_id,
source_asset_id, source_revision_id, source_contract, target_contract,
context)` returning `Sequence[ParsedBatch]`. Every returned batch must carry
the exact target silver contract and the same source revision lineage. P21
rejects empty output, foreign evidence, invalid contracts, and output whose
Arrow schema is unchanged from the parser input. The source package owns the
semantic transformation, typing, unit/domain conversion, geography binding,
and its evidence; P21 only validates the binding seam and commits the result.
P12 adapters add reviewed public P14 geography context and a conservative
pending P13 quality state before normalization; absent quality evidence never
becomes an implicit pass.

The optional binding may also be attached to a `_SourceBinding` as its generic
`normalizer` capability. No source ID is hard-coded into orchestration logic.

For `replace_partition` targets, P21 derives the complete composite key from
every normalized row and groups the stream without dropping rows. Multiple
partition groups are committed through P06's atomic `commit_many` boundary;
one failing group rolls back the whole revision. A zero-row replacement is
accepted only when orchestration supplies an exact governed
`partition_values` mapping and the target contract provides a complete Arrow
schema. Missing, null, extra, or inferred partition values fail closed.

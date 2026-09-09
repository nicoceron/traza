# Exact recovered SIEP series semantics — 2026-09-08

Two revision-pinned source contracts and 19 field mappings are exported. Neither
series is eligible for production statistics. This is not whole-flow acceptance.
No ontology, API, registry, runtime, canonical entity or central source-foundation
data was changed. No commit, push or deployment was performed.

## Findings

| Exact flow / series | Proven interpretation | Live acceptance |
| --- | --- | --- |
| `DANE:M_DEUE_EA_GEO:1.0` / `_T.A.M_DEUE_UE_EA` | `DSD_SIEP_REF_AREA:1.0`; annual count of source-declared economically active enterprises; `NUMBER` count, multiplier 1; source total within declared national coverage; 2022–2024 | Three numeric rows pass. Message declares `Test=true`; production promotion blocked. |
| `DANE:M_DEUE_EA_TS_CIIU:1.0` / `_Z.A._Z._Z.B.M_DEUE_UE_TS_EA._Z.Y1` | `DSD_SIEP_TASASUPERV:1.0`; source-declared survival rate; unit `PT` means percent; section B is mining and quarrying; `Y1` means `t+1`; 2021–2023 | All three values exceed 100. Strict percent validation rejects the slice; message also declares `Test=true`. |

The actual SDMX dictionaries, exact flow descriptions and content receipts are
used together. Labels alone do not approve statistical universes or join rules.
The 2020–2025 request window is not the set of observed periods.

`_T` is the source total. `_Z` is the explicit dictionary nonapplicability member,
with `No aplica/Vacio` in the size dictionary. They are distinct, neither is a
DIVIPOLA identifier, and neither is a missing numerical observation, zero or
wildcard. National coverage is stated by the exact flow descriptions; it is not
inferred from `_Z`. No canonical geography code or geography vintage is invented.
The survival flow explicitly declares CIIU **section** disaggregation; the exact
`CL_CIIU(1.1)` member supplies B's meaning. Codelist version 1.1 does not establish
a CIIU classification vintage or cross-version correspondence.

The local `SDMX:CL_OBS_STATUS(2.2)` dictionary gives A a source-specific label
concerning the default value and coefficient of variation. The contract preserves
that declaration and never substitutes a generic SDMX label or infers finality.
Null, missing, unknown, suppressed and changed status values are rejected.

## Statistical documentation and unresolved requirements

The [DANE June 2022 methodology](https://www.dane.gov.co/files/investigaciones/notas-estadisticas/jun_2022_nota_estadistica_demografia_empresarial.pdf),
pages 13–24, describes the formal-enterprise framework and survival calculation.
Birth-cohort survivors are compared with **all births in the original base year**,
with continued activity and continuity requirements. The current active-enterprise
stock is not the denominator. In percentage units the documented relationship is
`100 × surviving cohort members / original cohort births`; it is not recomputed
here because this slice supplies neither count and the time anchor is unresolved.

The [exact GEO description](https://siep.dane.gov.co/nsi-jax-ws/rest/dataflow/DANE/M_DEUE_EA_GEO/1.0)
and [exact survival description](https://siep.dane.gov.co/nsi-jax-ws/rest/dataflow/DANE/M_DEUE_EA_TS_CIIU/1.0)
identify national coverage, annual observations and DANE business demography using
REBE/RELAB. The retained methodology concerns 2018–2020. It does not prove the
unchanged inclusion/exclusion rules or economic-versus-employer universe for the
recovered 2021–2024 observations.

The precise remaining requirements are exported as machine-readable gaps:

- `source_message_marked_test`: DANE must clarify or replace the test-marked
  response with suitable revision evidence. The [official message schema](https://xml.sdmx.org/2.1/SDMXMessage.xsd)
  defines this flag as test-purpose disposition; explicit true is preserved.
- `universe_revision_bridge`: identify the methodology and population rules
  applicable to these exact REBE/RELAB series and observation years.
- `source_percentage_domain_conflict` (survival): reconcile the published `PT`
  unit with three out-of-range values. No scale correction, clamping, denominator
  substitution or unit relabeling has been invented.
- `survival_period_anchor`: establish whether `TIME_PERIOD` denotes birth year t
  or follow-up year t+1. `Y1=t+1` does not resolve this by itself.
- `activity_cohort_reference`: identify whether activity section is assigned at
  cohort birth or follow-up and identify the applicable CIIU revision.

`action=Information` is legitimate query-response metadata under the
[official common schema](https://xml.sdmx.org/2.1/SDMXCommon.xsd). It grants no
permission to append, replace or delete central data. Test flags, statistical
errors and methodology gaps are separate from HTTP success and structural access.

## Integration interface

```python
from releases.native_stack_r1.source_semantics_siep import export_mappings, load_contracts

mappings = export_mappings()  # JSON-serializable; offline and read-only
bundle = load_contracts()
```

Each mapping has the requested `mapping_id`, `source_identity`, `grain`,
`fields[{source,target,rule,unit?,measure_identity?}]`, and `warnings` shape.
Field roles, SDMX positions, dictionary-member evidence, series, observed periods,
and exact pins are included. Main owns independent review and registration.
Targets are `SourceIndicatorObservation` source claims, not canonical entities.

- `validate_field_values(flow, fields)` checks exact declared field rules only.
- `validate_fact(flow, {context, fields})` also verifies the complete pinned
  context and rejects the survival slice's known source-domain conflict.
- `project_fact` preserves source claims, explicit test status and all gaps. The
  count projection is test-marked and not production eligible; survival projection
  fails. Context hashes alone do not authenticate a caller-invented value.
- `validate_production_fact` fails for both current contracts. No caller can
  remove the true test flag, replace it with false/0, or drop warnings to pass.
- `inspect_observation_xml` validates actual bounded bytes: explicit flow and DSD
  binding, message disposition, one exact series, field/attribute layout, observed
  period set, dictionary codes, duplicate keys and numerical domains. Its output
  contains only aggregate verification and receipt metadata, never source values.
- `validate_join` permits only exact observation-key reconciliation of otherwise
  valid facts within one pinned series. It permits no cross-flow, denominator,
  municipality, CIIU-version or organization join, merge or overwrite.

The module's defaults use this **retained release directory**, not ignored
`artifacts/`. Three small JSON evidence files live beside this report and have
hardcoded SHA-256 pins. Existing source-foundation flow, DSD, dictionary,
supplemental-field and terminal-recovery artifacts retain their original hashes.
Any drift fails closed and requires review. No central manifest is rewritten.

`python -m releases.native_stack_r1.source_semantics_siep` emits the mapping export
to stdout without writing files or contacting sources. A convenience export and
the optional P07 live-probe script are under the owned dated artifacts directory;
neither is required to import, build or use the contracts.

## Verification and retention

`live-validation.json` records the final two bounded public requests: one series
per flow, three observations per series, 100,000 bytes per response, one attempt,
one request per second, 45-second outer timeout. Bodies were held in private
temporary directories and removed on completion/failure. No observation values,
individual-value hashes, identifiers or raw PII are retained. The methodology PDF
and schema XML were likewise deleted after inspection; hashes and concise findings
are retained in `documentation.json`.

`test-flag-discovery.json` preserves the earlier failed promotion check rather
than erasing it. Final validation permits inspecting explicitly test-marked source
claims, while maintaining the production gate. The percent-domain rejection is
preserved unchanged. See the dated test receipt for commands and final results;
passing synthetic tests does not make either live series production eligible.
The final SIEP and related-source test run passed **87 tests**, including all 64
new SIEP tests. Commands and file hashes are retained in `verification.json`.

The final combined regression run returned **99 passed / 2 failed**. Both failures
are workspace-wide import-boundary checks reporting the concurrently added
`source_semantics_procurement.py` import of the unpublished
`cpdi_source_socrata.procurement_semantics` module. That unrelated file is outside
this task's ownership and was not changed. All 64 new SIEP tests passed. Ruff
checks and formatting passed for the owned Python files. The saved JSON export
was compared against the callable's current output and matched exactly.

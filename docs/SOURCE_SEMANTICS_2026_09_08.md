# Scoped source semantics and recovery-counter correction

This follow-up is **local code and retained evidence, not a deployed release**.
The existing LAN deployment is unchanged. The whole first layer remains
incomplete: these rules do not approve all known resources or enable new customer
workflows. See `SOURCE_FOUNDATION_CONTRACT.md` for the unchanged acceptance gates.

## What was implemented

- Corrected current-vs-historical recovery accounting. The original 4,127-target
  batch still has 3,140 value profiles and one pending read. Its later exact-field
  receipt brings the current result to **3,141 value profiles, 966 native zero
  non-null counts, 12 empty filtered queries and eight retired declarations**.
  No target is silently dropped, and presence-only counts never become profiles.
- Runtime reconciliation checks the pinned original target dispositions, exact
  owners, historical assignment, terminal request fingerprint/URL/query, bounded
  parsed counts and field bindings. A stale or inflated manifest counter fails.
  The browser distinguishes current results from unchanged historical evidence.
- Added 13 source-rule records for eight exact source identities, with 67 field
  mapping occurrences (66 distinct source/field pairs). Four rule records have
  validated source scopes, five remain blocked, two require review and two record
  rejected connections. These are **not 13 enabled product features**.
- Added explicit source concepts and source-level rules to the ontology and
  exact-owner resource view. Existing 19 product projections and whole-source
  approval counts are unchanged. SDMX components are bound through their pinned
  flow-to-DSD relationship, not relabelled as Socrata API fields.
- The Socrata adapter includes installable TRM normalization/date lookup and SECOP
  partition guards. Financial and SIEP offline validators retain their evidence
  in the release tree; they no longer depend on ignored research artifacts.

## Concrete findings and useful scopes

| Sources | Implemented rules | Remaining restriction |
| --- | --- | --- |
| `32sa-8pi3` — Superfinanciera TRM | Exact COP-per-USD decimal, scale 1; inclusive source dates; nonoverlapping intervals; missing-date rejection | Not a bank quote, not automatic conversion of financial cells with unverified currency/unit |
| `jbjy-vk9h` and `p6dx-8zbt` — SECOP II | Signature-cohort contract count and exact supplier-platform-code membership against grouped keys | Membership is not a contract-to-process edge, company identity, revenue or an adverse conclusion |
| `6cat-2gcs`, `pfdp-zks5`, `prwj-nzxa` — Supersociedades | Explicit unit-claim, reporting-context, period and exclusion rules for all 36 fields | Numeric comparisons remain blocked by exact-export units/parsing, taxonomy versions, filing selection and compatible population evidence |
| `DANE:M_DEUE_EA_GEO:1.0` and `DANE:M_DEUE_EA_TS_CIIU:1.0` — SIEP | Two exact series, 19 DSD components, dictionary units/categories, test-status and numerical-domain checks | Both source messages are test-marked; all three inspected survival values exceed 100 despite percent units |

The TRM live check validated **all 8,341 returned records** in a bounded query,
with 8,341 counts before and after and stable source metadata. Its body was
999,006 bytes; validity coverage was 1991-12-02 through 2026-09-08. All returned
intervals passed. Stable bracketing markers do not prove an atomic snapshot.
Raw rate rows were discarded; reproducibility receipts and mapping rules remain.
The currency direction is documented by
[Banco de la República](https://www.banrep.gov.co/sites/default/files/Tasas_otras_monedas.pdf).

For SECOP, the selected process-ID pairing matched **0/20** keys. A portfolio
alternative matched **20/20**, but the official dictionaries did not establish
the required cross-field namespace bridge. The supplier-code probe preserved
54 contract-source records as 40 matched plus 14 unmatched. A raw row join would
instead produce **14,814 rows**; the guard rejects that multiplication. These
are targeted partition results, not global uniqueness or coverage estimates.
Identifier roles come from the
[CCE contract dictionary](https://www.colombiacompra.gov.co/wp-content/uploads/2026/01/Diccionario_de_Datos_RegistrosAdministrativos-1.pdf)
and the exact process dictionary recorded in the exported evidence.

Finance distinguishes source-declared scale from approved cell units and filing
cutoff from the actual observation period. Individual, separate and consolidated
reporting contexts are not interchangeable; the
[official entry-point manual](https://www.supersociedades.gov.co/documents/80312/332506/ClasificacionPuntoDeEntrada.pdf/47e19b7b-35b2-f627-c5c1-f8bc6056bafd?t=1646793008178)
supports those distinctions, not a universal monetary conversion.

For SIEP, `_T` and `_Z` retain their dictionary roles, neither becomes DIVIPOLA.
Percentages are not clamped or rescaled to disguise the source conflict. The
[SDMX message schema](https://xml.sdmx.org/2.1/SDMXMessage.xsd) explicitly defines
the test disposition. Main-agent independent live checks reproduced the numeric
rejection; successful HTTP access is still reported separately.

## Errors and reproducibility

Independent review reproduced inflated/stale counter acceptance, relabelled or
foreign query receipts, and frontend disagreement between recovery blocks.
Regression tests cover these cases. Integration also exposed a missing explicit
owner in the builder, a private package import and stale isolated-test assumptions.
Failed first-pass receipts remain under `artifacts/semantic-resolution-20260908/`;
they are not overwritten or relabelled as successful runs.

Other source-access errors remain preserved: a bounded finance document request
exceeded its 2 MB ceiling; the main web reader could not render SDMX XML or an
11.8 MB DANE PDF. The XML definition was independently checked by bounded GET;
the separately retained source-methodology receipt does not remove its statistical
revision limitations. No extra account, paid server, full-source ingestion,
canonical entity merge, data deletion or new deployment was performed.

Rebuild with the documented module entry points, in order:

```sh
uv run python -m releases.native_stack_r1.build_source_semantics
uv run python -m releases.native_stack_r1.build_source_foundation \
  --data releases/native_stack_r1/data \
  --output releases/native_stack_r1/data/source-foundation
```

The source-rule builder validates pinned inputs, stages both mapping/manifest
files and restores the old mapping on a publication error. Runtime readers reject
mixed hashes. A later deployment must use the coordinated immutable-snapshot
procedure, not copy files into live containers.

## Final local verification

- Full Python suite: **2,652 passed, one skipped, one deselected**
  (`integration/full-tests-r4.xml`). Live/credentialed/release-evidence markers
  remain opt-in; these counts are not production acceptance.
- Frontend: **24 Node tests + 97 Vitest tests passed**, with TypeScript passing.
  Includes parsing every retained source-rule record used by the actual reader.
- Separate operations suite: **171 passed, one skipped**, independently rerun
  after the product suite (`integration/ops-tests-final.xml`).
- Independent counter suite: **19/19 rejection and reconciliation tests pass**;
  the broader focused counter/terminal/builder/runtime suite passes 132 tests.
- Main's actual runtime constructor and exact-owner resource paging pass for
  all eight source identities (`integration/actual-runtime-final.json`).
- All 282 historical gap/recovery receipt files retained their prior hashes
  during the final builder run.
- Lint, formatting and diff-whitespace checks pass. No deployment is implied.

The first full pass's failures, the interrupted parallel-temp run and the custom
temporary-location assertion failure remain in their original logs. The final
run used a unique directory **inside** the repository's required `artifacts/tmp`
root, with no safety test disabled. Pytest documents why concurrent runs need
[separate base temporary directories](https://docs.pytest.org/en/stable/how-to/tmp_path.html).
The earlier mocked operations-config failure's exact cause remains unproven;
the fixture now isolates its fake executable/state and checks failure as well as
success without weakening the production promotion script.

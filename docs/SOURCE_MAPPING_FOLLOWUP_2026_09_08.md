# Source-mapping follow-up — 2026-09-08

## Outcome and boundary

The bounded terminal recovery now succeeds for four exact Socrata totals, a
previously unobserved field profile and two SIEP single-series queries. The
complete first layer is **still not semantically approved**. No unknown source,
field meaning, unit or join was marked ready to improve a percentage.

The corrected code/data is now deployed as the coordinated LAN content snapshot
`sha-9f55d9bb66e5f7cde8e6abd6cd6ae06c440936ff`. See the
September 8 acceptance and remaining limitations (`LAN_RELEASE_2026_09_08.md`, removed; see git history).
The previous release remains independently recorded and available for rollback.

## Real errors corrected

1. P07 transport failures now retain a closed HTTPX error category, attempt count
   and bounded duration. Raw exception messages, URLs, request headers and body
   fragments are excluded. Existing retry ceilings and partial-spool cleanup
   remain. Classification follows the [HTTPX exception hierarchy](https://www.python-httpx.org/exceptions/).
2. SIEP terminal recovery passed the cache envelope rather than its `codelists`
   mapping. That silently disabled dictionary-membership checks. The corrected
   runner supplies all 14 verified dictionaries / 4,104 codes; an integration
   regression checks the actual loader-to-runner boundary.
3. A count-only field receipt historically used `non_null_values_observed=true`
   to mean positive presence. That is not a value profile. Future count-only
   receipts use `non_null_presence_proven`, while value-observation stays false.
   The source-ledger binding requires the actual parsed field-profile receipt;
   it never promotes the old misleading flag. Historical receipts are unchanged.
4. Successful count/profile targets are reused with their original run and time
   references. A subsequent retry does not redownload the successful targets or
   replace their original observation date with the new run date.
5. DANE ontology registration compares canonical JSON hashes, rejecting numeric
   zero substituted for false. Staged registration restores the old mapping if
   manifest publication fails; interrupted local publication remains fail-closed.
6. The resource index hard-coded the previous graph's node count. New legitimate
   evidence added a node, despite passing independent graph verification. The
   index now compares exact observed counts to the current hash-bound independent
   receipt, retaining duplicate, dangling-edge and resource-ownership checks.
   Regression tests reject count and revision mismatches; no mismatch is ignored.
7. The index treated every `verified_data` source as Socrata. A separate terminal
   receipt projection now independently reconciles the recovered SIEP slices and
   native counts against their exact root records. Unknown successful-access
   claims still fail closed without a receipt. The UI exposes recovered native
   totals with their observation date, without implying ingestion or approval.
8. Full-suite boundary enforcement caught two private-module imports in the new
   offline builders. DANE now uses its existing public provider export. P07
   explicitly exports the closed `TRANSPORT_ERROR_CATEGORIES` vocabulary used
   by safe receipt serialization. The failed candidate snapshot is superseded;
   these changes do not disable any import-boundary checks.

## Exact recovery receipts

| Resource | Native total | Evidence freshness |
| --- | ---: | --- |
| `8kpz-m6cc` | 36,634,541 | Reused September 7 receipt; no new count request |
| `emau-zp5d` | 124,663,831 | September 8 count response |
| `endg-udcv` | 95,516,396 | September 8 count response |
| `gw2d-7n7y` | 93,989,182 | September 8 count response |

Queries use the source-native [Socrata count function](https://dev.socrata.com/docs/functions/count).
These are counts at their query times, not an atomic cross-dataset snapshot or
claims of semantic readiness. Those hundreds of millions of rows were **not
downloaded**. Some alternatives timed out while reading; the new receipts record
`read_timeout` rather than an uninformative error envelope.

`gw2d-7n7y.fch_publ_tarifa_apl` now has three non-null string observations from
the exact field. Only aggregate type/presence facts and request/body hashes were
retained; raw values and scratch bodies were removed. The earlier positive
non-null count of 3,165,441 remains separate, with its original run reference.
A string profile does not certify a date format, unit or tariff meaning.

### SIEP: successful slices, not the original keys

Following the [SDMX 2.1 query specification](https://sdmx.org/wp-content/uploads/SDMX_2-1-1-SECTION_07_WebServicesGuidelines_2013-04.pdf),
`lastNObservations=3` is per series. The broad `all` request therefore produced a
128-row capped profile rather than a complete bounded response. The recovery now
uses that bounded discovery to request one actual dictionary-valid series in the
same exact flow, frequency and measure; it verifies the returned key and period.

- `DANE:M_DEUE_EA_GEO:1.0`: `_T.A.M_DEUE_UE_EA`, three rows.
- `DANE:M_DEUE_EA_TS_CIIU:1.0`:
  `_Z.A._Z._Z.B.M_DEUE_UE_TS_EA._Z.Y1`, three rows.

Both used 2020–2025 with the last three observations, returned HTTP 200,
passed the exact requested-slice check, and had no observed dictionary-code
mismatches. The old `00...` selections still return 404 and are preserved;
`original_requested_key_recovered=false` is explicit. A working alternate slice
does not mean every SIEP series, statistical universe or unit is approved.

The append-only [terminal evidence](../releases/native_stack_r1/data/source-foundation/terminal-recovery/recovery-evidence.json)
contains four runs, including original failures, recovery and reuse receipts.
The latest `terminal-recovery-20260908-r3` verifier has no remaining assigned
failures. This status is strictly about those targets, not universal coverage.

## DANE and useful datasets

The ontology now has 13 explicit DANE aggregate projections from 10 pinned
publications, with 62 field mappings. Validation covers 31,562 projection-row
occurrences; duplicated presentation of some IPC data is not extra source data.
Measure identity, unit, implicit geography, exact data path, statistical versus
serving scope, period-specific nulls, provisional status and provider caveats
are retained. City IPC is not mislabeled departmental; matched SIPSA markets
are not described as a national estimator. No entire workbook is approved.

The [useful-datasets report](USEFUL_DATASETS_2026_09_07.md) provides 20 opportunity
groups, 64 exact source objects and 308 required field references checked
against retained evidence. It distinguishes usable scoped projections from
unvalidated combinations and catalog-only opportunities.

## Infrastructure and unresolved work

Pegasus Ethernet was rechecked through `ssh pegasus`: **100 Mb/s, full duplex**.
All five current deployments remained ready. No network settings, paid service,
backup configuration or public tunnel was changed.

Whole-source semantics, broader source access, financial scale/units, reviewed
business joins and customer-production acceptance remain separate work. The
libpng vendor-advisory conflict remains unresolved and unsuppressed. No raw data,
images or new commits were pushed as part of this follow-up.

## Verification and build-machine incident

Final corrected workspace: **2,371 Python tests passed**, one skipped and one
deselected under the normal live/paid/release-evidence exclusions. Separate
operations tests: **170 passed / one skipped**. DANE direct and independent
regressions: **97 passed**. Frontend TypeScript and **115 tests** passed.
The failed boundary run and the subsequent disk-interrupted run remain in the
artifact ledger; neither is represented as a passing full suite.

The running services use Pegasus (API, data and Dagster) and Thinker (web).
Image builds and development tests still run on the Mac. Its SSD filled while
building, interrupting tests and leaving Docker Desktop unable to start. A
documented normal restart timed out; the documented force-stop/start restored
the existing installation without a factory reset. The user authorized unused
build-cache cleanup. That command reclaimed **0 additional bytes**; immediately
before/after image, container and volume identity sets matched. The Mac then
reported approximately 46 GiB free; this is an observation, not a claim that the
0-byte cleanup produced that space.

Only two unused rejected-candidate image exports were removed (about 1.6 GiB);
their image/build identities remain. Its frozen context was moved to Pegasus
and SHA-256 verified before removing the local duplicate. Current source data,
volumes, deployed images and rollback release were not deleted. The release
builder now requires **25 GiB free on the Mac** before starting another image,
retains failed-attempt logs, and reuses already completed verified exports.

At one live measurement CPDI's five pods used about 736 MiB combined; whole-node
working memory was about 1.4 GiB each on Pegasus and Thinker. These are observed
working sets, not peak-memory guarantees or sizing limits.

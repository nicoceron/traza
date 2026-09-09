# Security and error review — 2026-09-07

Historical sidecar below. The subsequent source-mapping follow-up fixes the
transport diagnostics, dictionary wiring and presence-versus-value flag;
recovers the three remaining totals, a three-value field profile, and two
same-flow bounded SIEP slices; and verifies Pegasus Ethernet at 100 Mb/s/full
duplex. The original failed receipts and this review are retained. These fixes
do not resolve the vendor libpng advisory conflict or confer production approval.
See [the follow-up evidence](SOURCE_MAPPING_FOLLOWUP_2026_09_08.md).

Review outcome: **partial security disposition; no supported libpng fix found in
the checked public UBI 9 repositories. Removing libpng would break the installed
PDF dependency chain.** The finding remains unsuppressed. One open diagnostic
code defect was independently reproduced; historical rollout defects are
distinguished below from unresolved source access and mapping work.

Reviewed on September 7 in America/Bogota; live package/advisory and image checks
occurred September 8 around 00:26–00:29 UTC. This is a read-only sidecar to the
[source-foundation contract](SOURCE_FOUNDATION_CONTRACT.md), not a deployment,
dataset-mapping acceptance, renewed LAN acceptance, or production approval.
Writes are limited to this document and new
[`artifacts/security-review-20260907-r2/`](../artifacts/security-review-20260907-r2/).
Dockerfiles, packages, the dirty tree's existing edits, source evidence, and old
release artifacts were not modified by this review.

## Release and evidence scope

The last accepted LAN snapshot is
`sha-3dac03565e6397fa65ca51749a53991e23bb5109`, with full context SHA-256
`3dac03565e6397fa65ca51749a53991e23bb510955c7ea09e5e61c59c27edb2b`.
The prior runtime receipt was recorded at `2026-09-07T23:06:33.824543+00:00`:
five deployments, zero recorded restarts, and matching runtime configuration
digests. That is historical deployment evidence, not a fresh cluster observation.

| Image | Configuration digest in the retained Trivy and runtime receipts |
| --- | --- |
| API | `sha256:ce3d4ad6d68a3b1de0e1816315d5efd8ab121f8455181ccdddeabc35d0f034e2` |
| Dagster | `sha256:c2280dfe5482612d19b1cbae1b5ed4f2949c1feda83cc09a2849394bcbff7b25` |

Current local Docker inspection matched the recorded OCI index digests
`ad3912cf95e4dcdf98abd898182ac54b7a83d1292248401572b2a084594b9bd2` (API)
and `d8cea99b40f8f9be0b17d5978e1b6d0a92b4bf3948d36cf0a8f03f6813820c76`
(Dagster). Index and configuration hashes identify different objects; their
inequality is not an error. The preserved
[`oci-runtime-identity-v4.json`](../artifacts/releases/product-20260907/oci-runtime-identity-v4.json)
records the intermediate platform manifests.

Nineteen reviewed code/package/test files were compared with their frozen file
hashes. Seventeen match; the two differences are the already documented
post-freeze private-case verifier and its tests. Their current hashes match the
separate correction receipt. Fresh checks here do not rewrite that old snapshot
or extend its original test/scan coverage. See
[`local-evidence.json`](../artifacts/security-review-20260907-r2/local-evidence.json).

## CVE-2026-22020: package and advisory findings

The retained September 7 Trivy reports identify Red Hat 9.8 in both images.
Each reports one HIGH finding, `CVE-2026-22020`, against
`libpng 2:1.6.37-15.el9_8.2.x86_64`, with `Status=affected`,
`SeveritySource=redhat`, and no fixed version. No CRITICAL or fixable HIGH is
reported; the web report has no HIGH/CRITICAL finding. These statements describe
the existing reports, not a newly refreshed scanner database or a claim that
lower-severity and unknown vulnerabilities do not exist.

The live [Red Hat security-data API](https://access.redhat.com/hydra/rest/securitydata/cve/CVE-2026-22020.json)
returned HTTP 200 and still contains both:

- the text “This CVE was rejected by the owning CNA.”;
- RHEL 9 `libpng` marked `Affected`, with no `affected_release` or explanatory
  statement. Its severity remains `Important`.

The [public UBI 9 BaseOS repository](https://cdn-ubi.redhat.com/content/public/ubi/dist/ubi9/9/x86_64/baseos/os/repodata/repomd.xml)
currently offers exactly `2:1.6.37-15.el9_8.2` for x86_64. The
[AppStream repository](https://cdn-ubi.redhat.com/content/public/ubi/dist/ubi9/9/x86_64/appstream/os/repodata/repomd.xml)
supplies the matching Pango/font packages and offers no replacement libpng in
the inspected primary metadata. Both metadata payloads matched their repository
SHA-256 references. HTTPS and checksum consistency were checked; repository
signature verification and RPM download/install were not performed.

Canonical-status cross-checks are explicitly incomplete: the CVE Program API
returned HTTP 404 `CVE_RECORD_DNE`, its public GitHub record URL returned 404,
and NVD returned HTTP 403. Those failures do not prove rejection or safety.
The [current Oracle April advisory](https://www.oracle.com/security-alerts/cpuapr2026.html)
did not contain this identifier. The
[Debian tracker](https://security-tracker.debian.org/tracker/CVE-2026-22020)
describes an Oracle Java libpng update and scopes its non-affected assessment to
Debian's use of system libpng. Neither observation establishes that the UBI RPM
is fixed. Request times, response hashes, byte limits and failures are retained
in [`official.json`](../artifacts/security-review-20260907-r2/official.json) and
[`canonical-followup.json`](../artifacts/security-review-20260907-r2/canonical-followup.json).

The appropriate disposition is **unresolved vendor metadata conflict, without
a validated UBI package remediation**. Trivy's
[vendor advisory selection](https://trivy.dev/docs/latest/scanner/vulnerability/#data-source-selection)
explains why Red Hat's affected state appears in the report. Red Hat's
[backporting policy](https://access.redhat.com/security/updates/backporting)
also means an upstream version comparison alone cannot establish the safety of
this RPM. A newer upstream libpng version, a Debian fix, or an unproven source
patch is not an evidenced replacement for this exact installed package.

## Why removing libpng loses functionality

The dependency evidence agrees across three independent observations:

| Evidence | Observed dependency |
| --- | --- |
| Installed Python distribution metadata in both images | `cpdi-api` and `cpdi-orchestration` require `cpdi-reports`; reports require WeasyPrint 69.0. |
| Retained RPM package graph plus current UBI metadata | Pango requires FreeType, Fontconfig, HarfBuzz and Cairo. FreeType and Cairo directly require libpng; Fontconfig and HarfBuzz also reach FreeType. |
| Offline dynamic linker and process mapping checks in each image | `ldd` resolves FreeType/Pango's dependency on `libpng16.so.16`. Importing WeasyPrint changes libpng from absent to present in `/proc/self/maps`, before rendering or supplying any image. |

Both images contain the same libpng binary SHA-256,
`d7dcb093d9dd331a29d7ab32f41f4fa056c10c4789344ac6e2168f8f9dc674cc`.
Both WeasyPrint imports passed. The micro runtime has no `rpm` CLI; that initial
query failed explicitly. Package dependencies therefore come from the preserved
Trivy RPM inventory and checked official repository metadata, corroborated by
the installed linker results. No replacement package manager was installed.

The code in
[`renderer.py`](../packages/cpdi-reports/src/cpdi_reports/renderer.py)
imports WeasyPrint inside the PDF worker and uses it to render HTML and write
the PDF. The report artifact contract requires PDF output. WeasyPrint's own
[69.0 installation documentation](https://doc.courtbouillon.org/weasyprint/v69.0/first_steps.html#installation)
requires Pango; this is not an inferred dependency from an unused image feature.
See [`api-inspection.json`](../artifacts/security-review-20260907-r2/api-inspection.json)
and [`dagster-inspection.json`](../artifacts/security-review-20260907-r2/dagster-inspection.json).

Consequently, deleting libpng would leave required shared libraries unresolved.
Removing Pango/FreeType or the report package would remove delivered runtime
report capability. Removing Cairo alone would leave the FreeType dependency on
libpng. `gdk-pixbuf2` is not installed in either recorded package inventory, so
removing that package would not solve this finding. Rebuilding FreeType without
PNG support changes font/image behavior and the supported dependency set;
functionality parity has not been established. No such build is recommended as
a verified fix.

Existing report controls reduce input exposure: sandboxed/escaped templates,
denied external URL fetches, a bounded subprocess, and CPU/memory/time limits.
The worker provides a private temporary font-cache directory. The inspection
containers deliberately had no writable cache and each emitted three Fontconfig
cache warnings; imports still passed. Those warnings describe this inspection
setup, not a reproduced production PDF failure. Loaded-library presence does
not demonstrate exploitability, and these controls do not prove this CVE absent.

A safe future remediation needs a vendor-supported RPM/backport with a specific
fixed advisory state, followed by report rendering, font/layout, enabled-service
imports and unsuppressed scans in both exact replacement images. The currently
published package would produce no version change if upgraded. If the vendor
instead resolves a mistaken affected-state entry, retain that authoritative
disposition separately; a feed correction is not a binary patch. This review
does not implement either path, remove RPM records, add VEX/ignore rules, or
claim that changing scanner flags fixes software.

## Actionable code errors and remaining investigations

**Open P2 diagnostic defect — transport failure category is lost in receipts.**
In [`http.py`](../packages/cpdi-ingest/src/cpdi_ingest/http.py), the terminal
transport-exception path raises `FETCH_RETRIES_EXHAUSTED` without structured
details. The cause survives only as an in-memory Python exception.
`source_foundation_terminal_recovery._safe_error` serializes the public error
details and currently permits only numeric status/attempt/retry/limit fields.
It does not retain the transport category.

The offline reproducer injected `ConnectTimeout`, `ReadTimeout` and `ReadError`
using the existing HTTP-test helpers. All three exhausted two attempts and
produced the identical safe code and empty details; every spool was empty after
failure. See [`transport-diagnostic.json`](../artifacts/security-review-20260907-r2/transport-diagnostic.json).
This is an observability defect, not proof that the retry algorithm is broken.
It prevents the retained failures from distinguishing connection problems,
slow response reads and dropped transfers.

The concrete implementation follow-up is to emit a closed safe category enum,
attempt count and bounded timing in the HTTP failure envelope, then allow and
validate those fields in the terminal receipt serializer. Do not serialize raw
exception messages, URLs with signed parameters, request headers, response
bodies or values. Add regression coverage showing distinct categories survive
receipt round trips, with unchanged retry limits and scratch cleanup. Packages
and serializers remain unchanged in this sidecar.

| Historical defect | Current evidence and disposition |
| --- | --- |
| Candidate startup: missing `defusedxml` in the production dependency closure | `cpdi-source-web` now directly declares `defusedxml` and `pyarrow`; both frozen runtime Dockerfiles import the enabled read services. The inspected images have `defusedxml 0.7.1`. Dependency regression checks passed here. Resolved for the inspected release; the failed candidate remains historical. |
| Readiness ran expensive SQLite integrity checks on each request | Current runtime wraps the checks with a 30-second refresh and hard 60-second maximum age, returning explicit pending/stale/failure states. Historical before receipt has one timeout among ten probes; after receipt has zero failures among 33 probes, maximum 0.354 seconds. Fresh focused regressions passed; no new LAN load test was performed. |
| Mounted promotion helper could not import `/app` | The current generator sets `PYTHONPATH=/app`; its emitted-manifest regression passed. The failed v3 manifest and corrected retry remain separate. |
| Private-case verifier's placeholder replacement corrupted a Python error-code string | Current operator uses prefix parameter bindings and compiles the program before invoking it. Its 12 tests are included in this review's passing checks. This is the separately recorded post-freeze operator correction, not a new image change. |
| UN parser rejected a legitimate XSD date with timezone | The version-3 parser preserves the bounded literal. Prior receipts progress from 274 organizations plus `UN_ENTITY_SCHEMA_PARTIAL` to 275 and no errors; the timezone regression passed. Raw source text remains a source token, not certified calendar/identity evidence. |

The integrity correction preserves the full
[SQLite integrity check](https://www.sqlite.org/pragma.html#pragma_integrity_check).
The UN correction follows the
[XSD date lexical representation](https://www.w3.org/TR/xmlschema11-2/#date).
Earlier promotion-helper lineage/type/nullability omissions were also documented
and addressed through separately pinned operator evidence. The current helper
contains those validations; this sidecar did not execute a promotion or renew
its database acceptance. Digest-kind comparisons were corrected by the explicit
OCI identity chain, not by ignoring mismatches.

## Source, infrastructure and coverage blockers

| Open item | Classification and next useful action |
| --- | --- |
| Exact Socrata totals for `emau-zp5d`, `endg-udcv`, `gw2d-7n7y` | External-request failures remain unresolved. Their retained retries end in `FETCH_RETRIES_EXHAUSTED`, without an HTTP status or transport category. A definitive provider outage, denial, DNS problem, or query-cost cause is **not proven**. Improve the safe diagnostics above before targeted retries; retain the old failures and unknown totals. |
| `gw2d-7n7y.fch_publ_tarifa_apl` value profile | Its non-null count is 3,165,441, but the two targeted row attempts failed. Presence evidence does not close the missing value-profile gate. |
| SIEP `DANE:M_DEUE_EA_GEO:1.0` and `DANE:M_DEUE_EA_TS_CIIU:1.0` | Mixed source/parser/query investigation, not simply an outage. Metadata returned HTTP 200 but failed with `SDMX_DATAFLOW_STRUCTURE_REFERENCE_MISSING`; slash-form data queries returned 404; comma-form queries returned 200 and identified 128 rows each, stopping at `cap_not_access_success`. Compare the specific metadata structure with the parser's reference requirement and design a documented narrower series/key query that completes within the existing bounds. Do not infer complete retrieval from HTTP 200 or a capped profile. |
| Whole-source semantics and useful-dataset selection | Remaining mapping/review work, not a closed security issue or a generic external blocker. The known-object denominator is 121,711, not that many usable datasets. Units, scale, grain, field uses, revision, source terms and joins must pass their separate gates. This sidecar neither inventories new datasets nor promotes mappings; `first_layer_complete=false` remains. |
| Pegasus 10 Mbps Ethernet | Prior evidence shows the negotiated rate stayed 10 Mbps after the authorized renegotiation; no configured cap was found. Physical cable/port isolation remains an operator task. No specific hardware cause was established and no network changes or fresh network diagnosis were made here. |
| Recursive archive credential scan | The old scan stopped at 1,830 seconds and remains incomplete. The separate 32-match code review cannot establish a clean whole archive. Plan a bounded, independently receipted archive scan if that release gate is to be closed. No credential bodies were inspected or exported here. |
| SSO/invitations, broader screening, backups/governance and production load acceptance | Existing product/owner-deferred gates. Bounded LAN acceptance and this review do not close them. |

The terminal recovery manifest's `status=complete` means the assigned pass
finished. Its same receipt has `exact_recovery_complete=false`, three failed
total-count targets and two incomplete SIEP queries. These states are not
contradictory. Any later targeted official-source retry must keep byte/row/time
caps and honor [HTTP Retry-After](https://www.rfc-editor.org/rfc/rfc9110.html#section-10.2.3);
increasing a cap or dropping an unresolved resource does not establish success.

## Verification and limits

Fresh local verification: **83 tests passed** across bounded health refresh,
production source dependencies, promotion-manifest generation, private-case
operator safety, UN normalization and managed HTTP behavior. Tests used the
existing environment, disabled bytecode/cache writes, excluded live/paid-provider
tests, and placed synthetic temporary files only in the new artifact directory.
The three additional mocked transport probes made zero live requests and left
zero spool entries. No application code fixes were applied.

API and Dagster were each inspected in a disposable container with read-only
filesystems, no network, no host mounts, no image pulls, dropped capabilities
and no application startup. Two preliminary API shell probes used the same
restrictions. All four containers auto-removed on exit. Package/advisory requests
were unauthenticated, byte/time bounded, without retries; no Retry-After header
was returned. Web-document fetch limitations, the failed RPM CLI query, canonical
CVE 404s and NVD 403 are retained as limitations rather than a PASS.

Commands, evidence filenames and hashes are in the new
[`artifact README`](../artifacts/security-review-20260907-r2/README.md).
No full suite, refreshed Trivy scan, PDF rendering acceptance, live cluster
acceptance, raw dataset request, build, deployment, git mutation, credential
export, paid resource or network configuration change was performed.

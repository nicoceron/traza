# Search, decision products and retained-data delivery

Work started September 8 in Bogotá; verification receipts use September 9 UTC.

## Checkpoint and product scope

The previously accumulated implementation was committed and pushed as
`8de08c003b5d4f79c8a01e4582273dd134e96331` on
`codex/coverage-gap-resolution`. It contains code, tests, contracts, documentation
and small evidence-bound aggregate releases, not the raw corpus or generated
SQLite indexes. The checkpoint's staged payload was 252 files / 5,094,111 bytes.
No file exceeded 1 MiB. Three staged secret-scanner findings were independently
inspected: all were public image-reference commit hashes in historical deployment
manifests, not credentials. Separate recursive scans of the three selected small
aggregate releases reported no findings.

The reference products combine name matching, source-specific screening,
monitoring, statistical analysis, public-source retrieval and reports. Their
published feature lists are comparisons, not evidence of access to their data
or permission to reproduce their commercial coverage:
[Compliance](https://www.compliance.com.co/),
[Álgebra](https://algebra.com.co/), [DatosCol](https://datoscol.co/es).

## Additive implementation after the checkpoint

- **General company retrieval:** existing SQLite FTS5 indexes; exact NIT and
  normalized-name matches first, then token-aware ranking. Evaluation pools are
  bounded. One-edit spelling suggestions are separate, evidence-bearing results,
  not identity confirmations, probabilities or canonical merges. No brand alias
  list and no directory rebuild/full redownload.
- **Source failures:** a failed directory source does not erase successful
  source results or become an empty result. The response and UI show partial
  coverage; total failure remains an error. Counts describe successful sources.
- **Selection:** the UI no longer opens the first promoted organization
  automatically. Users choose the subject; selecting a spelling suggestion
  performs a new exact-text search, not an automatic identity decision.
- **Decision output:** `GET /v1/survey-briefs` and an explicit market-page action
  serve twelve reviewed ECV/ENTIC published cells in separate question sections.
  Original period, population, unit, uncertainty, annex/cell and source hashes
  accompany each value. An exported JSON brief is not a server-saved case.
- **Portable retained metadata:** the 379-file, 1,156,160,253-byte external
  closure has a small reviewed path/hash manifest. Verify/hydrate commands
  accept only an approved local source, never overwrite existing files, and
  refuse missing or altered inputs. These are generated metadata/indexes,
  not 1.16 GB of company records. See [provisioning](CODE_AND_RETAINED_DATA.md).

The directory is an identity-retrieval layer. Screening providers and their
matching policies remain separate. Successful directory retrieval does not
prove sanctions clearance, beneficial ownership or current legal standing.
The ten-family [underused-data matrix](UNDERUSED_DATA_PRODUCT_MATRIX.md)
distinguishes executable published aggregates from further interpretation work.

## Architecture and API availability

Shared company-name/NIT indexes, frequently reused official aggregate releases
and source-specific screening publications are retained once on Pegasus.
Bounded recipes retrieve relevant source partitions when necessary, reuse
versioned results and remove scratch data. Source evidence is retained for
reproducibility. A government API working today is not a latency guarantee,
an immutable snapshot or permission to make unsupported joins.

The live node check during this work found approximately 5.6 GiB available RAM
and 257 GiB free disk on Pegasus. The user has authorized its available CPU,
RAM and SSD; no new purchase or backup/governance work is introduced here.

## Remaining work, not silently waived

- Universal source semantics are **not complete**. The current foundation
  manifest accounts for 121,714 source objects, not that many datasets.
  Its whole-resource approval counter remains zero: scoped reviewed projections
  do not establish every field, revision, universe or join of an entire source.
  This does not mean the scoped DANE/SECOP/company/screening products are unusable.
- Broader screening (PEP, judicial/disciplinary/fiscal records, adverse media,
  beneficial ownership) needs source access, terms, matching and evidence review;
  it is not delivered by adding fuzzy company-directory search.
- A directory hit does not supply a complete Company 360 dossier. The live
  TRUORA selection resolved its RUES observation, but the separate bounded
  company-observation query returned zero rows and displayed that source gap.
  It was not replaced by invented financials or a claim of no business activity.
- Generic document search, model agent, generic metric execution and report
  drafts are gated separately. Existing disabled gates must not simply be flipped.
  Durable private reports need actual case permissions, supported templates,
  verified evidence, sensor execution and persisted download/restart acceptance.
- Historical ENPH/cultural cells are useful context, not current demand. Broader
  financial ratios and unsafe SECOP process/supplier joins remain blocked by
  source-specific semantics; test-marked SIEP values are not product statistics.
- Customer onboarding/roles, batch monitoring, customer journey acceptance and
  production operations are distinct from an internal LAN release. Deferred
  backups, public-domain setup and governance are not marked passed.

## Verification status

The initial implementation checkpoint and product implementation
`3cb0534f5f9449616bf29dcfbf86b3618822b6af` are pushed. Build-only mitigation
`63489a2a345ac81e599c6933002af750a943a71d` is also pushed; it does not change
the lock, TLS, source-request policy or serving request deadlines.
The coordinated C2 images are now deployed and passed the bounded live checks
below; a passing local suite alone would not establish that. Frontend build,
115 Vitest tests, 26 Node tests and TypeScript
passed in the local retained-data workspace. Focused API tests use real
retained published aggregates; deliberately corrupted in-memory payloads are
isolated rejection tests and never enter product storage.

The final product Python run passed **2,880 tests, nine skipped and one
deselected**; the separate operations run passed **359, two skipped and one
deselected**. The real retained six-category company index was configured for
these runs. Separate RUES acquisition and operator/browser-dependent checks are
not replaced by synthetic data. The final 519 KB staged-code secret scan had
no findings. The build-only follow-up passed the release-preparer regression.

An independent code-only archive of `3cb0534` correctly refused an empty
retained-data root, then hydrated all 379 approved files from the trusted local
source, with no overwritten files or network requests. Source and destination
hash validation passed independently; source file identities were unchanged.
This establishes metadata provisioning, not full clean-clone runtime acceptance.

Before deployment, the new company-search code was independently exercised
against the live RUES and six-category SQLite indexes without modifying the
installed code or indexes. Ten bounded calls completed in 3.77 seconds with
about 97 MiB peak process RSS; two concurrent broad queries completed in
0.78 seconds. These are a small candidate-code probe, not load-test guarantees.
The combined 1,440,111 candidates represent source registrations, not deduplicated
companies. The one-edit suggestion probe found one suggestion from retained
sources; it did not recover the selected RUES candidate and is not exhaustive.

### Image build and predecessor evidence

The first candidate (`sha-23a697cc2937121ca3e439d3fb96ded60e0c22e6`)
was not deployed. Dagster dependency downloads failed twice: locked `httptools`
and then `pytz`, both with the original 30-second read timeout. Logs and the
incomplete candidate remain intact. No failed image was substituted or relabelled.

The corrected frozen context is
`158052c9596702d3097385a8d8c8ac0146f757b179394b935b42b1f17225f16e`
(476,617,937 bytes), based on `63489a2`, with release
`sha-158052c9596702d3097385a8d8c8ac0146f757b1`. This content-snapshot
identity includes retained metadata and is **not a Git commit**. All three
deployed images were built from that same context. After about eleven minutes,
one C2 Dagster build was explicitly cancelled following several minutes without
progress. One retry of the unchanged frozen context succeeded. Both logs remain;
this is not evidence that the cache caused the successful retry.

Read-only predecessor inspection confirmed the immediate live release
`sha-5d6996200e35a63cd44f637d278c944c3f93ef08` is a compatible promoted
successor of the original data authority
`sha-d94311a28b4b41e02bbce4231f1170c7a2b4360f`. Both manifests and
all referenced evidence hashes validated; analytical and geographic payloads
are identical after excluding the successor's additional promotion receipt.
The successor's manifest SHA-256 is
`b824739190e8aee42cb20e71a0280001e6afb4b10b984c537cf004dca8bebe64`.
All seven materialization counts, snapshot references, 21 source revisions and
quality statuses match the retained acceptance. The original data authority
is preserved; using the immediate predecessor does not rewrite its provenance.
Fresh promotion acceptance in the new Dagster runtime subsequently passed five
approved queries and two DANE profiles, with no source fetch or source job.

### Live release, resource correction and real-data acceptance

The promotion Job completed before the coordinated ConfigMap/image rollout.
The current activation manifest SHA-256 is
`33083473bcab85d92439312cd10821c05049b72eba0b01ef965f36c0856966b2`.
The API, three Dagster services and web all became Ready on the exact C2 images;
the predecessor images and evidence remain available. The runtime configuration
digests, independently derived through each OCI index/manifest chain, are:

- API: `2aedd7f8258287e88fc585c55d7698e7e42e84fbcec448a830859f4a5e2f5ad8`.
- Dagster: `759f14fc72d37213a857f7b958341bb80a3f3d16d4d9980c51276fafe6aa1f7e`.
- Web: `b575578bca016e9e620a196b7d71d93359c9e059ba7d6ad6e00c0383a56a297f`.

Initial live acceptance correctly failed: broad `CONSTRUCCIONES` searches
returned partial coverage with `DIRECTORY_READ_DEADLINE`. Installed code hashes
matched the release. The API cgroup was near its 1 GiB ceiling (about 996 MiB),
with limit events and I/O pressure; CPU-only causation was not established.
The API's memory request was changed from 256 to 512 MiB and limit from 1 to
2 GiB. Its 750m CPU limit, query budgets, search logic and images were unchanged.
This uses authorized Pegasus capacity; it does not remove resource controls.

After the memory-only rollout, actual public-BFF queries for ECOPETROL,
BANCOLOMBIA, CONSTRUCCIONES, RAPPI, TRUORA and NEQUI all returned both directory
sources loaded and `partial=false`, in 0.619–1.093 seconds for that series.
An independent API-first broad query passed in 1.397 seconds, then exactly two
concurrent broad queries passed in 1.921 seconds total. No memory-limit/OOM events
or pod restarts occurred during that independent check; installed source hashes
and directory file identities were unchanged. Restart/cache effects were not
isolated: these receipts support the memory-envelope mitigation, not a general
latency SLA, cold-cache benchmark or production load guarantee. Aggregate service
and job limits are overcommitted relative to Pegasus RAM; ceilings are not
reservations or proof of simultaneous peak-load safety.

A final independent post-memory check at 03:09:51 UTC verified all five
deployment/ReplicaSet/pod ownership chains, Ready status and zero restarts,
the exact image configuration digests, unchanged non-API resources/placement
and the same activation-manifest hash in the API and all three Dagster pods.

Additional live acceptance passed:

- Public BFF: 572 survey records, hobby-topic discovery, twelve cited ECV/ENTIC
  brief cells, presentation truncation and an unrelated question returning no
  matching brief instead of fabricated results. Foundation accounting remained
  121,714 objects with `first_layer_complete=false`.
- In-pod survey verification: all 572 records paged without duplicate IDs and
  all 5,386 published cells reconciled across ten estimate-bearing records.
- All five bounded decision recipes: actual source evidence, shared-cache reuse,
  aligned DANE context and zero remaining scratch data under their storage caps.
- Company workflow: genuine DISTRACOM evidence/cache reuse and independent
  organization-only OFAC/UN checks. Private-case persistence was explicitly
  **not checked** because no existing genuine customer case was supplied; no
  synthetic case was inserted to manufacture acceptance.
- Kubernetes verification: healthy services, correct node placement, retained
  300 GiB PVC and public UI/API reads. The PVC size is an allocation, not a claim
  that 300 GiB of contracts were downloaded.
- Chrome: real source candidates displayed with source coverage and explicit
  selection; the market brief rendered its separate household and conditional
  AI-user universes, original cells and source links. Its downloaded JSON matched
  the typed API contract and complete retained-source brief exactly. This is a
  local evidence export, not a server-persisted customer report.

The exported default brief result hash is
`ec2842ea4459790460622ca2b6efd24e39b0aa619368ce70013cf0f0b9331fb0`;
the verified 31,442-byte download SHA-256 is
`8a9dd7e059145421815c1b55163e6396e1cfd425eab577c3b3e9091a1478b68f`.
The browser download-event observer timed out, but the file was independently
found and validated; the export was not repeated. Bounded Kubernetes watch
timeouts during import/startup were likewise preserved and reconciled against
subsequent completed Jobs/Ready pods, not mistaken for failed deployments.

Fresh C2 Trivy reports contain no critical or fixable high finding. API/Dagster
each still report one unfixed high `CVE-2026-22020`; web reports none. The existing
bounded LAN disposition remains in force, not production security approval.
No hosted CI runs were found for this branch; local and live receipts do not
claim hosted-CI acceptance.

### Build-only follow-up

The successful C2 builds exposed an ineffective configured cache mount: the
pinned UBI base uses `HOME=/opt/app-root/src`, whereas the mount is
`/root/.cache/uv`. Future build stages now explicitly set `UV_CACHE_DIR` to that
mount. An isolated probe with the exact pinned base and uv 0.8.14 verified the
default mismatch and corrected path with network disabled for the RUN step.
Its first version-token assertion was corrected without changing product code;
the failed probe receipt remains. This proves path alignment, not cache-hit
performance or every network stall's cause. The fix was made **after** C2 was
built: no serving code, dependency lock or final runtime environment changed.
The memory/cache follow-up passed 49 focused operations tests and Ruff checks.
Its staged secret scan flagged exactly one generic-key match: the API image
configuration digest printed above. Independent review matched that value to
the verified OCI archive and live pod; it is an artifact identity, not a
credential. The finding and review are retained without global suppression.

Evidence files remain under ignored
`artifacts/releases/product-search-brief-20260909/` and
`artifacts/retained-artifacts-20260909/`. Raw datasets, directory indexes,
build contexts, images and credentials are not pushed to Git.

The first brief-route test expected method rejection but received the existing
media-type guard (415) for a body-less POST. It now sends a valid JSON body and
verifies the intended 405; no production guard was weakened. Large ECharts and
MapLibre bundle warnings remain visible; this change does not claim to fix them.

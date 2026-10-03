# Coordinated local content-snapshot release

The reusable build, scan, OCI verification, backup, rollout and acceptance tools
are versioned under [`ops/kubernetes/snapshot_release`](../ops/kubernetes/snapshot_release/README.md).
They take explicit absolute snapshot paths and retain each release's outputs
separately. Historical identities and counts below remain the records of their
original releases, not a current cluster-state assertion.

The latest live baseline verified on October 2 is the R6 snapshot
`sha-cce39fa1925dbe90b34f6637df71403c2465974d`. See the
active completion record (`COMPLETION_2026_10_02.md`, removed; see git history) for its cutover,
source refresh, browser/load findings and remaining gates. Its prior release
is recorded in its immutable rollout plan. Re-read the live ConfigMap and image identities
before planning a release; a document is not a deployment lock.

Historical September 9 bounded LAN snapshot:
`sha-158052c9596702d3097385a8d8c8ac0146f757b1`.
Its memory-only API follow-up set a 512 MiB request / 2 GiB limit without changing
its image, CPU limit or query deadlines. See the
September 9 delivery (`PRODUCT_DELIVERY_2026_09_09.md`, removed; see git history) for that release's identities
and acceptance. Its immediate predecessor
`sha-5d6996200e35a63cd44f637d278c944c3f93ef08` is retained for rollback.
Its RUES directory generation was separately validated and promoted without
changing that earlier runtime image. The previously listed
`sha-d433f9e4c408e51839a6b0efae4fc91f40ffe410` is historical.
See real-source release, live acceptance and remaining gates (`LIVE_ONLY_SOURCE_RELEASE_2026_09_08.md`, removed; see git history).
The earlier September 8 release (`LAN_RELEASE_2026_09_08.md`, removed; see git history) is historical.
The September 7 release (`LAN_RELEASE_2026_09_07.md`, removed; see git history) remains historical and
retained as historical evidence. Older readers ignore the new case-quarantine
ledger: do not roll back to them while claiming synthetic cases stay quarantined.
Scan and test counts later in this document describe
their explicitly historical candidates, not the current release.
The original candidate recorded later in this document is historical: it failed
startup, was rolled back, and is **not** the current deployment.

For an intentionally dirty checkout, the pilot release is not mislabeled as the
current Git commit. `ops/kubernetes/package-content-snapshot.py` freezes the
explicit Docker inputs, excludes credentials/environment files, raw Parquet/XLSX
and local build output, hashes every selected file, and checks that none changed
during packaging. The release is `sha-` plus the first 40 characters of the full
context archive SHA-256. The full digest and file hashes remain in the receipt.

Build API, Dagster and web from the **same** immutable archive using Docker's
[documented tarball build context](https://docs.docker.com/build/concepts/context/#local-tarballs).
Set the image label `io.cpdi.source.context-sha256` to the full archive digest,
`io.cpdi.source.kind=content_snapshot`, and the web build argument
`CPDI_RELEASE_ID` to the snapshot release ID. Build for `linux/amd64` for the
existing laptops. Record Docker inspect output, scan reports and compressed
image archives for each service; do not push these artifacts or raw data to Git.

`ops/kubernetes/prepare-snapshot-release.py` checks archive identity, exact tags,
platform and context labels, then renders unique Jobs from the existing reviewed
pilot templates. It does not execute Kubernetes mutations. Transfer and compare
full SHA-256 hashes before applying either import Job.

The preparer requires `--old-release` and `--old-manifest`, obtained from the
live `cpdi-runtime` ConfigMap and checked against live health before use.
The manifest must be the exact retained release-evidence path for that release.
There is no hardcoded old-release fallback. Recheck that baseline before the
promotion/rollout; rendering a plan does not reserve the cluster against other
operators. Verify the external metadata closure using
[the reviewed contract](CODE_AND_RETAINED_DATA.md) before packaging the image.

The Python build stages use the documented uv settings `UV_HTTP_TIMEOUT=120`
and `UV_CONCURRENT_DOWNLOADS=8`. Two bounded builds at the original defaults
failed on different locked wheels (`httptools`, then `pytz`) with network read
timeouts; their logs remain under `artifacts/releases/product-search-brief-20260909/`.
An independent Docker-network download validated the exact locked httptools
wheel hash, so no global networking change or cache deletion was justified.
Lower build-download concurrency and a longer read timeout are a bounded
mitigation, not a proven diagnosis of the underlying intermittent network issue.
The lock, TLS and archive verification remain enabled. These build-stage settings
do not increase API/source request deadlines in the serving image.
See [uv environment documentation](https://docs.astral.sh/uv/reference/environment/).

The subsequent build-only cache correction explicitly sets
`UV_CACHE_DIR=/root/.cache/uv` to match those cache mounts. Independent inspection
of the pinned UBI base found `HOME=/opt/app-root/src`; changing `USER` alone did
not align uv's default cache with `/root/.cache/uv`. This explains the ineffective
configured cache mount, not every observed network stall. The C2 runtime images
were already built successfully before this follow-up; it applies to future
builds, with no serving code, dependency lock or runtime environment change.
See [uv cache-directory selection](https://docs.astral.sh/uv/concepts/cache/#cache-directory)
and [Docker caching](https://docs.astral.sh/uv/guides/integration/docker/#caching).

The data import Job receives only the exact transfer directory, the existing
containerd client/socket, and this release's exact provenance directory. It
imports API/Dagster on Pegasus and installs read-only, non-secret provenance
inputs without replacing an existing file. The web import Job targets Thinker.
Both are bounded and expire; neither receives a service-account token. This
reuses the existing image-import mechanism and does not weaken the restricted
CPDI namespace or SSH sudo policy.

The preparer emits a non-executable promotion template. The guarded rollout
operator requires recorded maintenance closure, drained runs, all runtime writers
stopped, and a verified prior-image app-state backup before creating the promotion
Job. Promotion initializes application state, so it must follow the backup.
Its default app-only mode refuses catalog or DuckLake SQL migration changes.
The optional [paired app/catalog mode](../ops/kubernetes/snapshot_release/PAIRED_RECOVERY.md)
permits additive catalog migrations with a common quiesced backup interval,
immutable pair receipt and journaled recovery of both SQLite stores. It still
refuses DuckLake migration/runtime changes and checks actual native/extension
bytes and unchanged lake metadata. Neither mode backs up lake data or immutable
directory generation files; retain those files and verify their hashes separately.
Initialization opens stores for writing even with existing migrations, so these
bounded recovery checks must precede promotion and traffic reopening.
The promotion Job itself remains in the restricted CPDI namespace. It uses the
new Dagster image, the existing retained PVC and secret mounts, the unchanged
resource envelope and a ten-minute deadline. The provenance files are available
through the retained PVC; no hostPath is added to that namespace. Follow
[retained evidence promotion](EXISTING_EVIDENCE_PROMOTION.md) before changing live
activation configuration. Failure is not permission to relabel old evidence.

After successful guarded promotion, patch the coordinated API/Dagster/web images
and exact activation path while replicas remain zero. Start four runtimes behind
closed traffic, verify pretraffic acceptance, then reopen and verify ingress. The
Dagster daemon starts only at accepted reopening. Keep old images and evidence
for rollback while traffic remains closed. Once the reopen intent is recorded,
restoring the old backup is prohibited because new writes may exist. Follow the
complete [maintenance cutover sequence](../ops/kubernetes/snapshot_release/README.md).
Verify pod image IDs against configuration hashes derived through the pinned
[OCI index and platform-manifest chain](https://github.com/opencontainers/image-spec/blob/main/manifest.md), node placement,
resource limits, health, source-index paging, DANE/Company queries, independent
screening checks and shared-cache reuse using real source observations. Never
create synthetic cases, notes, companies or source results in the product for
release acceptance. Optional case persistence checks read an explicitly selected
existing genuine case before and after a restart; if none is available, record
that acceptance gap instead of inserting a test record. Live browser acceptance
is separate from isolated unit tests. No off-host recovery has been proved; LAN-only and non-production boundaries
remain.

## Historical first candidate — not deployed now

- Release: `sha-280255e66c419fe4fced4f99619f9865d9b1bed0`.
- Full context SHA-256:
  `280255e66c419fe4fced4f99619f9865d9b1bed071f7f22f5ad0d98c2864abfe`.
- Base Git commit: `20fa986d0882934a24723b6ae42c80e04445ec4d`; the snapshot contains
  additional recorded changes and is **not** that commit.
- Full Python suite: 2,306 passed, one skipped, one deselected. Separate operations
  tests: 14 passed. Frontend: 24 Node and 87 Vitest tests passed; TypeScript passed.
- Published source components and actual API reader accepted 121,711 known
  objects and a 25-row indexed page. Global semantic readiness remains false.
- Build/deployment evidence belongs under
  `artifacts/releases/product-20260907/`; local tests alone do not prove rollout.

### Scan interpretation

The web runtime has zero reported critical/high findings. API and Dagster each
report the same high `CVE-2026-22020` in Red Hat `libpng` without a fixed version.
The [Red Hat security-data record](https://access.redhat.com/hydra/rest/securitydata/cve/CVE-2026-22020.json)
also says the CNA rejected the CVE, while its package-state entries still say
affected. The contradictory publisher/scanner state is retained, not suppressed
or declared fixed. No critical or fixable high finding was reported. This does
not grant production security approval.

The frozen code scan reports 32 generic-key matches: independent line inspection
classifies 28 as public contract/fixture hashes, three as synthetic idempotency
keys and one as the explicit fake-key redaction test. There are no unreviewed
code findings. The redacted scanner report and the review counts are retained;
this is not a universal claim that a regex scan can prove credential absence.

The separate recursive archive scan was stopped after more than thirty minutes
without completion. `gitleaks-archive-status.json` records the incomplete result;
the completed code review is not represented as a whole-archive PASS.

### Independent deployment-tool review

Review after freezing the images identified missing scoped-lineage and actual
schema-type/nullability assertions in the operator promotion helper. The image
context and its original helper are preserved unchanged. The corrected operator
helper is separately copied to a SHA-256-named deployment-tool directory, with a
separate identity receipt. The promotion Job verifies that full helper hash
before execution inside the exact new Dagster image. It does **not** claim the
corrected operational helper was in the original image context.

Case restart acceptance now requires the expected runtime image content hash,
in-pod release health, a before receipt, changed pod UID and container ID, and
unchanged persisted case ID/version. An ordinary repeat read is not restart proof.

Docker's current containerd-backed inspect result identifies the OCI index in
`Id`, whereas K3s reports the platform configuration digest in pod `imageID`.
`oci-runtime-identity.json` preserves the verified index → linux/amd64 manifest
→ configuration chain and the exact frozen-context label. Directly comparing
these different digest kinds is invalid; the original index digest is not
replaced, and no hash mismatch is ignored.

### Ethernet and transfer

Pegasus Ethernet was inspected at 10 Mbps/full duplex with autonegotiation on.
Generated interface configuration has no speed cap. One documented ethtool
renegotiation did not restore a higher rate. The verified Wi-Fi alias was used
only to finish the resumable image transfer, as the owner authorized; all five
remote SHA-256 hashes match. No IP, DNS, firewall, routing or K3s configuration
was changed. Physical cable/port isolation is still needed; no particular
hardware fault is asserted.

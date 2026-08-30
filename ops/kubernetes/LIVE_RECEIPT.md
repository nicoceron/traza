# CPDI home K3s live deployment receipt

Captured: 2026-08-30T07:39:23Z

## Acceptance result

The pinned CPDI pilot release is live on the two-node home K3s cluster. All four
application pods are Ready on Pegasus, the API is reachable through Traefik on
Thinker, the retained PV is Bound, an authenticated catalog query succeeds, and
a bounded live Datos Abiertos Colombia metadata scan completed successfully.

This receipt contains no credentials, API tokens, raw source rows or raw PII.

## Cluster and placement

- Server: K3s/Kubernetes `v1.36.4+k3s1`, `linux/amd64`.
- `thinker`: control plane and Traefik; 4 allocatable CPUs, 11,532,624 KiB
  allocatable memory, LAN IPv4 `192.168.80.178`.
- `pegasus`: data-plane worker; Intel i5-2430M, 4 allocatable CPUs, 7,505,628
  KiB allocatable memory, LAN IPv4 `192.168.80.130`.
- Every CPDI pod was observed on `pegasus`.
- PVC `cpdi-data`: Bound to `cpdi-pegasus-data`, 300 GiB, RWO.
- PV `cpdi-pegasus-data`: `Retain`, local path `/srv/cpdi`, immutable hostname
  affinity to `pegasus`.

## Release provenance

- Source commit and immutable image tag:
  `c2f6dc8e236e0fef6150bc05343aea61982ce1b3`.
- GitHub Actions publish run: `33298195683`, successful.
- API artifact `9728100101`:
  - archive payload SHA-256
    `4664feb17603deccccb2af6707a3fd6f61e199e2d75d9d75b963acfffc6a4e48`;
  - image config digest
    `sha256:9b1fb1feda667de306bfb7bdcc30bd2665d4a297b763b1cc8be9544f6cfd558b`;
  - imported OCI manifest digest
    `sha256:c6f30fbdd568e9fed352466fa2b1a1a18a51c03498e34141552a42ab9a80b9f8`.
- Dagster artifact `9728101938`:
  - archive payload SHA-256
    `41aa1c27b170b8df6bef32cc2c64a04474fba43d8daee076b3547fe487b4ed12`;
  - image config digest
    `sha256:40e1c2774abbd9e9ed7f128e1dd83d64b6d0cf983685910052ea7ddfefa61295`;
  - imported OCI manifest digest
    `sha256:6d3116be949b24db1138bf67ea031565b219f0cd313542cd7889512bddd538c7`.
- Workflow checksums, image inspection receipts and both compressed images
  passed SHA-256 verification before import.
- Images were imported locally into Pegasus K3s; no GHCR credential was stored
  in the cluster.

## Live checks

- `ops/kubernetes/verify.sh`: `CPDI_KUBERNETES_VERIFY_PASS`.
- LAN readiness through Traefik and host `cpdi.local`: HTTP 200,
  `ready=true`, exact pinned release ID.
- `app.sqlite` and `catalog.sqlite`: `PRAGMA quick_check` returned `ok`.
- Dagster definitions import: `DAGSTER_DEFINITIONS_IMPORT_PASS`.
- Legacy CPU guard: `LANCE_CPU_UNSUPPORTED`; the process remained healthy.
- Forced API PID 1 termination: the container restarted exactly once, became
  Ready, retained the release ID and did not emit `SECRET_DIRECTORY_INVALID`.
- After the controlled rollout, all four current pods were Ready with zero
  restarts.
- Namespace-local `api` Service DNS resolved from the Dagster pod and full
  orchestration composition returned `ORCHESTRATION_RUNTIME_COMPOSITION_PASS`.
- All five schedules were listed as stopped:
  `daily_source_scan_schedule`, `priority_asset_refresh_schedule`,
  `nightly_quality_schedule`, `daily_search_refresh_schedule` and
  `weekly_maintenance_schedule`.
- Kubernetes pilot acceptance: 9 tests passed; Ruff lint and format checks,
  shell syntax, manifest server dry-run and diff checks passed.
- Full repository suite: 1,779 passed and one release-evidence freshness test
  failed. The checked-in release-only package receipts name commit
  `1316ffe099ceb126b9051a3bfcc6be57135de040`, while the branch is newer. No
  functional or second test failure occurred; new release receipts were not
  fabricated for this deployment-only change.

## Source-to-API journey

- First run `b59022f4-ae76-4b44-839b-27e1e51b8382` failed before any source
  request with `RUNTIME_CONFIGURATION_INVALID`. Root cause:
  `CALLBACK_BASE_URL_NOT_PRIVATE` for an unrecognized Kubernetes FQDN.
- The internal Service was renamed to the already allowlisted, namespace-local
  name `api`; DNS and complete runtime composition were verified before retry.
- Successful Dagster run:
  `8b0ec3d4-7c7f-4966-b2e9-044bdc25d774`.
- Source: `socrata-www-datos-gov-co`.
- Scope: metadata discovery only, bounded to 1,000 resources; no dataset rows
  or bulk exports were requested.
- Coverage API result: 1,000 discovered, 1,000 classified, zero inaccessible,
  zero unresolved, no warnings.
- Authenticated catalog search for `SECOP`: HTTP 200, 3 items returned from a
  total estimate of 52.

## Measured footprint

Measurement immediately after the live journey:

| Pod | CPU | Memory |
| --- | ---: | ---: |
| API | 7 mCPU | 143 MiB |
| Dagster code | 25 mCPU | 202 MiB |
| Dagster daemon | 33 mCPU | 108 MiB |
| Dagster web | 147 mCPU | 128 MiB |
| **CPDI total** | **212 mCPU** | **581 MiB** |

- Pegasus node: 296 mCPU (7%), 1,227 MiB (16%).
- Thinker node: 257 mCPU (6%), 1,220 MiB (10%).
- Pegasus CPDI requests: 500 mCPU and 1,152 MiB.
- Pegasus CPDI limits: 3,500 mCPU and 5,632 MiB.
- Persistent CPDI footprint: 8.3 MiB.
- Pegasus root filesystem: 438 GiB total, 386 GiB available at capture time.

## Accepted limitations

- LAN HTTP only; no public hostname, TLS or Cloudflare Tunnel yet.
- No backup or off-host restore claim by explicit pilot decision.
- Pegasus is a single point of failure for application and data-plane state.
- Lance document search is unavailable on the pre-AVX2 nodes.
- No production load/soak, human UAT/accessibility, legal/privacy/source-terms or
  release-owner approval claim is made.

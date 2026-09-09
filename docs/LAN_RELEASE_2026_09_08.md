# LAN source-mapping release — 2026-09-08

Status: **deployed and verified for the bounded workflows below**. All five
application deployments run the same frozen source context. This is not universal
dataset mapping, full product functionality or production approval.

## Deployment identity

- Release: `sha-9f55d9bb66e5f7cde8e6abd6cd6ae06c440936ff`.
- Full context SHA-256:
  `9f55d9bb66e5f7cde8e6abd6cd6ae06c440936ff1e17663b671b263350fe586a`.
- Snapshot of the intentional dirty `codex/coverage-gap-resolution` branch,
  based on `20fa986d0882934a24723b6ae42c80e04445ec4d`; not a Git commit.
- API, data and three Dagster services remain on Pegasus. Frontend stays on
  Thinker. Exact Linux/AMD64 runtime configuration hashes, resource limits and
  placement were checked after rollout and again after API replacement.
- Pegasus transfers used its working 100 Mb/s full-duplex Ethernet. No network
  reconfiguration, paid resources, backup or public tunnel was added.
- The 300 GiB Pegasus PVC remains retained; capacity is not occupied data size.
  The previous accepted release remains available for rollback.

Open the [local SSH-forwarded application](http://127.0.0.1:8080/markets?department=geo-divipola-05)
or the [LAN read-only application](http://192.168.80.178/).
Loopback requires the existing SSH forward. Private credentials remain refused
on unencrypted LAN HTTP; no authentication guard was weakened.

The small [release receipt](../releases/deployments/cpdi-lan-9f55d9bb66e5.json)
contains image identities and hashes of local acceptance evidence, not raw rows
or credentials. Detailed artifacts are in
`artifacts/releases/source-mapping-20260908/`. Nothing was committed or pushed
in this follow-up.

## What passed on the actual deployment

| Check | Result | Local evidence |
| --- | --- | --- |
| Images, resources, placement | Five ready deployments; exact runtime image content; unchanged resource envelope | `snapshot-r2/live-after-restart-cluster-receipt.json` |
| Cluster verification | `CPDI_KUBERNETES_VERIFY_PASS`; health, database and retained volume checks | `cluster-verification.log` |
| Source foundation | 121,711 known source objects; 22,120 current registry entries; indexed page and recovered totals verified | `snapshot-r2/candidate-result.log`, `product-before-restart.json` |
| Company lookup | Four bounded observations for the known-company test; identical evidence on reuse | `product-before-restart.json` |
| OFAC and UN | Independent list versions and evidence; reused publications; no candidate is explicitly not clearance | `product-before-restart.json` |
| Five decision recipes | Crop supply, procurement methods, sectors, contract activity and tourism; shared result/evidence reuse and aligned 2023/2024 Antioquia DANE context | `decision-reads-r2.json` |
| Load/use/delete behavior | Zero scratch entries; 719,985 retained bytes for this decision service, not the entire corpus | `decision-reads-r2.json` |
| Saved private case | Synthetic case and note survive changed API pod UID and container ID; same case/version, reopened without writes | `product-after-restart.json` |
| Browser | Recovered utility total and 67/67 profiles; 19 scoped contracts; GDP unit/grain details; Antioquia overview, economic charts and national employment comparator | `browser-acceptance.json` |

The first decision verification failed on its immediate second procurement-method
read: HTTP 429, `DECISION_QUERY_BUDGET`. The one-minute per-key guard was preserved.
A later bounded fetch succeeded and the complete subsequent five-recipe check
passed. The attempt ledger still includes `FETCH_RETRIES_EXHAUSTED`; the initial
failure is not relabeled successful. See `decision-first-attempt-failure.json`.

The API restart acceptance verifies process replacement, **not** loss of the
Pegasus disk, off-host restore or disaster recovery.

## Data and ontology scope

The four assigned native total targets are recovered. The last targeted field
has actual bounded non-null type evidence, not merely a positive count. Both
SIEP flows have verified three-row alternate series queries; their original
requested keys still return 404. Original failures and observation times remain.

There are 19 **product-scoped** projection contracts: four Socrata, two screening
lists and thirteen DANE projections from ten pinned publications. DANE includes
GDP, activity, population, CENU, poverty, municipal value added, IPC, employment
and SIPSA. Units, grain, measures, periods, geography and source caveats are
explicit. This does not approve entire workbooks or all source rows.

On the live Antioquia page, the operator observed 874 observations across eleven
analytical groups and ten source revisions. GEIH is labeled a national comparator,
not a departmental employment estimate; city IPC is not department-wide inflation.

All known objects and exact field owners are accounted for. However,
`first_layer_complete=false` and whole-resource usability remains unapproved.
Broader source access, meaning, units, universes, grain and safe business joins
remain unfinished. This inventory cannot prove all Colombian public data is known.
See the [recovery details](SOURCE_MAPPING_FOLLOWUP_2026_09_08.md) and
[useful-source opportunities](USEFUL_DATASETS_2026_09_07.md).

## Tests, memory and cleanup

Corrected source tests: 2,371 Python tests passed, one skipped and one deselected
under the usual live/paid/release-evidence exclusions. Separately: 170 operations
tests passed / one skipped; 97 DANE tests passed; TypeScript and 115 frontend
tests passed. Failed private-import and disk-interrupted runs remain historical.

At a post-restart observation, CPDI pods used 715 MiB: about 694 MiB on Pegasus
and 21 MiB on Thinker. Whole-node memory was about 1.68 GiB and 1.40 GiB respectively.
This is observed working memory, not peak capacity. The five pod memory limits
still total 5.75 GiB. Kubernetes memory is not pooled into the Mac.

Live processing/storage uses the laptops. Docker image builds and development
tests used the Mac; the failure was its **SSD capacity**, not missing cluster RAM.
Authorized unused build-cache pruning reclaimed zero additional bytes and kept
the exact image/container/volume inventories unchanged. Two superseded local
image exports (about 1.6 GiB) were removed; their build identities and Docker
images remain. The rejected context was hash-verified on Pegasus before removing
its local duplicate. No source dataset or volume was deleted. The builder now
requires 25 GiB free before another image build.

## Explicit remaining limitations

- The historical missing-field batch summary still labels one field pending.
  The current resource index correctly shows the recovered 67/67 profiles.
  Historical versus current summary labeling needs correction; no historical
  receipt was silently rewritten.
- Readiness still lists `agent`, `document_search`, `metric_execution` and
  `report_drafts` as degraded/disabled optional capabilities. Passing the bounded
  journeys above does not establish these features or arbitrary analytical joins.
- API and Dagster scans each retain one high libpng finding, `CVE-2026-22020`,
  with the existing contradictory publisher/scanner state and no fixed version.
  No critical or fixable high was reported; the finding was not suppressed.
  Web has no reported critical/high findings. This is not security approval.
- No customer SSO, public HTTPS, human UAT/accessibility sign-off, production-load
  acceptance, off-host recovery or formal governance approval was added.
- Operator browser checks are bounded functional observations, not all journeys,
  full accessibility certification or pixel-level visual acceptance.

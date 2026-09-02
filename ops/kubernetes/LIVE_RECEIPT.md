# CPDI home K3s live deployment receipt

Captured: 2026-09-02T15:58:55Z

## Acceptance result

The LAN analyst application is live at http://192.168.80.178/ on immutable
runtime release sha-392f55fe319d3751643f63fd7aa06dc57e2bcf12.

The browser receives no bearer credential. The web pod on Thinker serves the
application and holds the read-only viewer credential only in server-side
runtime configuration. Its same-origin proxy exposes an exact GET allowlist.
The API and all stateful or orchestration workloads remain on Pegasus. Dagster
has no ingress. Cloudflare is not in the active path: the cloudflared Deployment
has zero desired and zero available replicas.

This is accepted as a functioning home-LAN pilot, not as a production or
compliance approval. No backup, high-availability, RPO/RTO, legal-clearance, or
complete-source-coverage claim is made.

Machine-readable evidence:

- [catalog reconciliation](../../releases/native_stack_r1/catalog-reconciliation-k3s-verification-2026-09-01.json)
- [current Company 360 receipt](../../releases/native_stack_r1/company-counterparty-k3s-verification-2026-09-02-392f55f.json)

The Company 360 receipt SHA-256 is
125229f5f4a22704a8b65504568c6ca97c3a965f4b7b1f9c7d34e230783c6931.
The live activation manifest SHA-256 is
0f96dae731ef4fa6ffdf0f1adc265109c854c3184fb70318d0a146aaf46acbe0.

## Runtime and image evidence

GitHub CI run
[33646699161](https://github.com/nicoceron/col-data-engine/actions/runs/33646699161)
and release-image run
[33646739053](https://github.com/nicoceron/col-data-engine/actions/runs/33646739053)
both completed successfully for source SHA
392f55fe319d3751643f63fd7aa06dc57e2bcf12.

| Image | Registry digest | Imported runtime image ID |
| --- | --- | --- |
| API | sha256:19e0cbd874c77ddb40b2087d8b8bb996fa3df25b28a4b16d783c3255199cf1c7 | sha256:13072fe370fe327a3f7cbbc7ebc330e2ce316dee2fd7f587527db562db6036c4 |
| Dagster | sha256:836aa51d296af9c9b17a6b07782c5440417b30a82753bb7506049944ab546c2e | sha256:aa1a4f7c8db317e0603427e6eac6cb781c7fb3c58ceec15e9d02009454759f08 |
| Web | sha256:cb30b2f864a72a0e0b6fd0b08269a620a1db90f94bfef78d72493f5aa75a81b6 | sha256:9f3fed99b1a90ee44f7238feeb280cea75ae68b9a62a35a2acc9ee0e5f1e2618 |

All five steady-state pods were Ready with zero restarts:

| Workload | Node | Observed CPU | Observed memory |
| --- | --- | ---: | ---: |
| CPDI API | Pegasus | 76 mCPU | 150 MiB |
| CPDI web and read-only BFF | Thinker | 1 mCPU | 21 MiB |
| Dagster code | Pegasus | 12 mCPU | 330 MiB |
| Dagster daemon | Pegasus | 25 mCPU | 115 MiB |
| Dagster web | Pegasus | 13 mCPU | 128 MiB |

At capture, all CPDI pods together used about 127 mCPU and 744 MiB. Kubernetes
reported Pegasus at 201 mCPU and 1,977 MiB and Thinker at 260 mCPU and 1,288
MiB. Thinker had 100 GiB disk free; Pegasus had 337 GiB free.

The 300 GiB local PV is Bound, has Retain reclaim policy, is hostname-affined
to Pegasus, and maps to /srv/cpdi. Current retained CPDI state is 408 MiB. The
capacity is headroom, not preloaded public rows.

After runtime and browser acceptance, the exact d0e308f and 392f55f compressed
transfer archives were removed from the Mac, Pegasus, and Thinker. This
reclaimed about 4.45 GiB without removing imported containerd images, pods,
catalog state, Gold projections, or /srv/cpdi evidence. The Mac Docker daemon
was not running and no local Docker workload was required for this acceptance.

## Catalog reconciliation

The currently reconciled inventory has 22,318 active unique assets and 30,709
records when preserved missing and superseded states are included:

| Source or state | Records |
| --- | ---: |
| Canonical Socrata datasets | 8,390 active |
| ICDE GeoNetwork metadata | 10,003 active |
| ICDE geoservices | 3,655 active |
| Priority public-source seeds | 72 active |
| Unique legacy non-dataset assets | 198 active |
| Exact legacy Socrata aliases | 8,389 superseded |
| Legacy native datasets absent from the current catalog | 2 missing |

The canonical Socrata manifest has source metadata and exact counts for all
8,390 current datasets and reports 3,258,355,766 logical source rows in
aggregate. Those rows are not stored on Pegasus.

The Catalog UI currently displays 31,724 discovered and classified observations
with zero inaccessible and zero unresolved. These are cumulative terminal scan
counters, not a unique-dataset total; the reconciled unique asset counts above
are the inventory totals.

A SIPSA search returns the active DANE agricultural-statistics/SIPSA source
seed and its official producer link. That seed currently has no pinned revision,
schema, quality receipt, or row materialization. The UI shows that absence
explicitly; it does not pretend SIPSA row-level data has been integrated.

## Bounded Company 360 proof

The current release ran one bounded organization journey from source request to
reviewed Gold projection and public redacted UI. It made four one-page requests:
one Supersociedades profile lookup, a SECOP provider lookup plus reverse
verification, and one SECOP contracts lookup.

The reconciled result contains:

| Result | Count |
| --- | ---: |
| Source receipts | 4 |
| Source company rows | 4 |
| SECOP provider bridge observations | 2 |
| SECOP contract rows | 478 |
| Financial observations | 20 |
| Procurement observations | 956 |
| Relationships | 478 |
| Promoted entity profiles | 175 |
| Review-required match candidates | 3,773 |
| Composite lineage rows | 6,057 |
| Review signals | 1 |
| Atomic Gold commits | 10 |

The five approved queries passed with one profile row, 20 financial rows, 956
procurement rows, 478 relationship rows, and one review-signal row. Each query
returned evidence and none was truncated. Raw evidence was retained; transient
Silver was deleted. Candidates are not auto-usable, name-only matches cannot
merge entities, and four optional CIIU values remain quarantined for review.

The tracked receipt contains no company identifier, company name, credentials,
raw row, or public raw/Bronze API. It does not claim full historical coverage or
human semantic approval.

## Browser acceptance

Chrome loaded the LAN application anonymously and showed the exact runtime
release. All seven navigation targets were exercised:

| Tab | Accepted live behavior |
| --- | --- |
| Company 360 | Masked identifier, organization profile, four financial years, 478 relationships, 174 counterparties, observed dates, and explicit coverage |
| Financials | Five measures across 2021–2024, source unit explicitly unspecified, and trend deltas |
| Procurement | 478 records over five bounded API pages, 174 counterparties, filter control, and incremental 40-row display |
| Relationships | Evidence graph and counterparty clusters with counts, periods, evidence totals, and review state |
| Sources and evidence | Two promoted source assets, four unique receipts, and unconnected source families stated explicitly |
| Review dossier | Observed facts, fail-closed conclusion, evidence appendix, print control, and downloadable evidence JSON |
| Data catalog | Searchable normalized inventory, coverage counters, quick filters, asset cards, and metadata detail |

The downloaded JSON passed an independent structural check:

- schema cpdi.public-company-dossier.v1;
- release ID exactly matches the live release;
- all 478 relationships are present and relationships_complete is true;
- 1,472 nested evidence items are present;
- the sole public identifier is emitted only as value_masked;
- no bearer, authorization, password, token, secret, raw-row, or raw-value key
  is present.

The browser-runtime download event hook did not observe the client-side blob
event, but Chrome wrote the file to Downloads and the file itself passed the
checks above. No console warning or error was recorded.

## Verification and defects caught

- Full default CI: 1,897 passed and one expected deselection.
- Web unit suite: 27 passed.
- Web typecheck: passed.
- Kubernetes pilot suite: 16 passed.
- Live bootstrap and ops/kubernetes/verify.sh: CPDI_KUBERNETES_VERIFY_PASS.
- API readiness, HTML shell, and same-origin BFF readiness all returned the
  exact runtime release.
- SQLite quick checks, catalog reconciliation, activation, and all five approved
  Company 360 queries passed.

Acceptance caught and corrected two release defects: the browser export now
attaches its temporary anchor before clicking it, and ingress routing no longer
lets the API health prefix swallow the web pod's private /healthz endpoint.
The verifier now checks the UI shell, BFF health, and exact release identity in
addition to API readiness.

## Known boundaries

- This is LAN HTTP only. It is not reachable as a supported public service.
- Cloudflare is stopped and Vercel is not the active runtime target.
- A Pegasus failure stops the API, orchestration, and retained data.
- There is no backup or off-host restore claim, by current pilot decision.
- Fresh dossier loading takes roughly 25–30 seconds because the current
  relationship contract pages 478 rows through five sequential bounded reads.
  This is accepted pilot latency, not a production SLO.
- Sanctions, judicial and disciplinary records, PEP screening, beneficial
  ownership, adverse media, and continuous monitoring are not connected.
- Generic metrics, geography profiles, report drafts, document search, and the
  model agent remain fail-closed.
- The inventory is broad and reconciled for its named sources, but it is not a
  proof that every public dataset in Colombia has been discovered.
- Production-duration load, representative human UAT and accessibility, legal
  and source-terms approval, backup, and high availability remain external
  production gates.

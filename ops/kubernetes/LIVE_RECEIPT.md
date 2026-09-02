# CPDI home K3s live deployment receipt

Captured: 2026-09-02T19:53:22Z

## Acceptance result

The complete LAN analyst application is live at <http://192.168.80.178/> on
immutable runtime release
`sha-81d0858a30dae054152e0a3f028b5b42be42a465`. The separate deployment
configuration is commit `e0a787eb04abf4c0f6ae5468c6e5d5e1040191bd`.

The browser receives no bearer credential. The web pod on Thinker serves the
application and injects the read-only viewer credential only in its server-side
same-origin proxy. The API, retained state, and orchestration workloads remain
on Pegasus. Dagster has no ingress. Cloudflare is stopped, and the Vercel site
is not an accepted runtime path until a public edge is configured.

This is a functioning home-LAN product pilot, not a production, legal, or
compliance approval. There is no backup, high-availability, RPO/RTO, or
universal-source-coverage claim.

Machine-readable evidence:

- [DANE and browser acceptance](../../releases/native_stack_r1/dane-market-profile-k3s-verification-2026-09-02-81d0858.json)
- [Company 360 acceptance](../../releases/native_stack_r1/company-counterparty-k3s-verification-2026-09-02-81d0858.json)
- [catalog reconciliation](../../releases/native_stack_r1/catalog-reconciliation-k3s-verification-2026-09-01.json)

The DANE receipt's provider hash is
`acfad2ca628a0864d26a46a152c4107e2d74d0bcba989cb054bfd8853a141196`.
The Company 360 receipt SHA-256 is
`677a28e0423f6408762d29abfecf1039e739f254734cee72f57ed419e1c217d6`.
The combined live activation manifest SHA-256 is
`5218fee45326a7d1236e1e15c40ec656cdc65c207da86a996c2d1f34785668e1`.

## Runtime evidence

Release-image run
[33671679029](https://github.com/nicoceron/col-data-engine/actions/runs/33671679029)
completed successfully for source SHA
`81d0858a30dae054152e0a3f028b5b42be42a465`.

| Image | Registry digest |
| --- | --- |
| API | `sha256:6f4fcc0a787e599bce8e534d17175cb35cffb5dc08f1ecd30cd9f71bd72fcd2d` |
| Dagster | `sha256:d019ab58854468efc214ff0de4ce6a7141957ba0dad1a7168eb0f1179459a1fe` |
| Web | `sha256:3bae1ececbc6192d1f19725220f8c2b2f53dd92500291215c97c517b11c6e9e5` |

All five steady-state pods were Ready with zero restarts. At capture, their
combined footprint was about 121 mCPU and 726 MiB. Kubernetes observed Pegasus
at 2,019 MiB and Thinker at 1,290 MiB.

The 300 GiB local PV is Bound, has `Retain` reclaim policy, is affined to
Pegasus, and maps to `/srv/cpdi`. Retained state occupied 409 MiB. That volume
contains catalog and bounded evidence state, not a copy of the national source
corpus or the DANE workbooks.

After acceptance, the exact Mac, Pegasus, and Thinker release-transfer
directories were removed, reclaiming about 2.3 GiB while preserving the
imported containerd images. The per-request Secret and ConfigMap and the local
mode-600 identifier file were also removed. All five pods remained Ready, and
the retained volume and activation evidence were not deleted.

## Catalog and DANE activation

The reconciled inventory includes 8,390 current canonical Socrata datasets,
10,003 ICDE GeoNetwork records, 3,655 ICDE geoservices, and 72 priority source
seeds. The browser's cumulative scan counters show 31,724 discovered and
classified observations with zero inaccessible and zero unresolved. Those
counters preserve multiple scan and legacy states; they are not a unique
dataset total.

The activated Territory & Market profile contains all 33 departmental
DIVIPOLA records and six pinned source revisions:

| Metric group | Accepted rows | Geographic meaning |
| --- | ---: | --- |
| Department GDP | 21 | Selected department, 2005-2025pr |
| Population projection | 33 | Selected department, 2018-2050 |
| CENU economic units | 1 | Selected department, 2024 product period |
| GEIH labor comparator | 307 | Colombia total, not a department estimate |
| SIPSA price pulse | 12 | Selected national product/market signals, not a department estimate |

Every metric response carries evidence. The compact provider is 273,328 bytes;
the source workbooks are not retained on the PV. This is a reviewed backbone,
not a claim that every DANE product is normalized.

## Bounded Company 360 proof

The current release ran one fresh bounded organization journey for a real
public legal entity. The private NIT was never committed or printed. The
accepted projection contains four source company rows, 20 financial
observations, 956 procurement observations, 478 relationships across 174
counterparties, one review signal, and ten atomic Gold commits. All five
approved queries returned evidence and none was truncated.

Raw source evidence is retained privately, transient Silver was removed, and
the public model remains redacted. Match candidates are review-required and
name-only matches cannot merge entities or support a compliance conclusion.

## Browser acceptance

Chrome loaded the LAN application anonymously and exercised all eight tabs:

| Tab | Accepted live behavior |
| --- | --- |
| Company 360 | Masked identifier, company profile, financial and procurement summaries, explicit coverage |
| Territory & market | 33 departments, five metric groups, charts, caveats, and six source revisions |
| Financials | Five measures across 2021-2024; source unit explicitly unspecified |
| Procurement | 478 relationships, 174 counterparties, bounded paging, dates, and evidence |
| Relationships | Evidence graph and clusters with counts, periods, and review state |
| Sources & evidence | Promoted Supersociedades and SECOP evidence plus explicit unconnected families |
| Review dossier | Observed facts, fail-closed conclusion, print, and evidence export controls |
| Data catalog | Searchable inventory; DANE search estimated 56 matching assets and rendered 24 |

The UI showed the exact runtime release and `Local API ready`. No browser bearer
was requested or exposed.

## Verification and boundaries

- Full default test suite: 1,911 passed and one expected deselection.
- Web unit suite: 30 passed.
- Kubernetes deployment configuration suite: 24 passed.
- DANE promotion regression suite: 17 passed.
- Live bootstrap and cluster verifier: `CPDI_KUBERNETES_VERIFY_PASS`.
- Actual in-pod DANE verifier: department `05`, five metrics, six revisions.
- Health, geography list/profile, entity search, catalog search, and all eight
  browser tabs passed against the LAN runtime.

The live readiness response intentionally keeps `agent`, `document_search`,
generic `metric_execution`, and `report_drafts` degraded. Sanctions,
judicial/disciplinary, PEP, beneficial-ownership, adverse-media, and monitoring
sources are not connected. These are explicit product gaps; they are not
negative screening results. Public HTTPS, backup, high availability, production
load, representative human accessibility testing, and legal/source-terms
approval remain later gates.

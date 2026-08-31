# CPDI home K3s live deployment receipt

Captured: 2026-08-31T08:43:10Z

## Acceptance result

Release `sha-670c2919e754132a99f3cf587d8f880d5b967bb9` is live on the
two-node home K3s cluster. Both nodes are Ready; the API, Dagster code server,
web server, and daemon are Ready on Pegasus with zero restarts; and the 300 GiB
local PV is Bound with `Retain` policy. The exact release's reviewed Company 360
analytical views and entity projection are promoted.

This is a home pilot acceptance, not a production approval. The receipt contains
no credentials, API tokens, company identifiers, names, raw source rows, or raw
values. The complete machine-readable evidence is
[`company-counterparty-k3s-verification-2026-08-31.json`](../../releases/native_stack_r1/company-counterparty-k3s-verification-2026-08-31.json).

## Registry, metadata, and ontology acceptance

The independent fail-closed recomputation passed all 11 registry checks and all
eight focused tests. It reconciled:

- 8,393 historical Socrata datasets, 8,391 current datasets, and the 8,387-record
  frozen baseline, with six additions and two withdrawals;
- 104,001 field dispositions, 128,456 semantic/ontology candidates, and 9,107
  join candidates;
- 13,782 historical cross-source assets in 22 evidence families, 19 priority
  source-family records, and 1,637,751 cross-source columns; and
- zero machine-resolution, metadata-disposition, ontology, canonical-reference,
  field-disposition, family-coverage, or cross-source-column disposition gaps.

Absence is represented rather than hidden: 3,258 current datasets have explicit
metadata-absence records, 50 exact counts are unavailable, 168 nonempty-sample
counts are unavailable, and 104 datasets have aggregate keyset profiles instead
of full key-path profiles. There are zero unresolved count requirements.

“Resolved” here means every record in the dated evidence universe has a
machine-readable disposition. It does not mean the source supplied every value
or that a human approved a semantic claim. Every candidate, field, and join is
still review-required and non-auto-usable; no join is human-approved. The
registry is not an assertion that every Colombian public dataset outside the
inventoried source families has been discovered.

## Live Company 360 journey

The bounded operator run completed a terminal 8,391-record catalog scan,
preserved four immutable source receipts, removed transient Silver state, and
published ten atomic Gold commits. The authenticated API journey returned:

| Surface | HTTP | Rows | Evidence refs |
| --- | ---: | ---: | ---: |
| Financial observations | 200 | 5 | 1 |
| Procurement observations | 200 | 2 | 1 |
| Company profile | 200 | 1 | 1 |
| Relationships query | 200 | 1 | 1 |
| Review signals | 200 | 2 | 1 |

All query responses were untruncated. An incorrect materialization ID returned
zero rows, entity detail carried three evidence references, the relationship
endpoint returned one row, and unauthenticated entity detail returned 401.
Candidate matches remain review-only and name-only merging is forbidden.

## Runtime and supply-chain evidence

- Both immutable images are `linux/amd64`, carry the exact source-revision
  label, and are loaded locally with `imagePullPolicy: Never`.
- Archive and imported-manifest hashes were verified before deployment. No GHCR
  credential is stored in the cluster.
- Raw Trivy reports contain zero critical and one high record per image:
  CVE-2026-22020. The package-specific VEX reports contain zero critical/high;
  the owning CNA rejected that CVE record and the installed package has no fixed
  version.
- Four post-promotion readiness samples over 60 seconds returned HTTP 200 in
  0.134–0.262 s.
  Every sample observed four Ready pods and zero restarts. `analytical_query`
  and `entities` remained active.
- The fail-closed home-network workflow passed the persistent Pegasus Wi-Fi
  binding, UFW, CoreDNS, cross-node pod, and Kubernetes service probes. No
  transient root helper or probe pod remained afterward.
- The K3s join credential was rotated after it appeared in local operator
  output. Thinker and Pegasus restarted in order, the normalized server/agent
  credential hashes matched, the Pegasus environment is root-only `0600`, and
  no credential value is present in this receipt or repository.
- Observed CPDI steady-state usage was 264 mCPU and 586 MiB across all four
  pods. `/srv/cpdi` used 54 MiB at capture time.

## Accepted limitations

- No backup or off-host restore claim, by explicit pilot decision.
- Pegasus is a single point of failure for the application and data plane.
- LAN HTTP only; no public TLS hostname or Cloudflare Tunnel yet.
- No production-duration soak, production load test, human UAT/accessibility,
  or legal/privacy/source-terms approval.
- Generic metric execution, geography profiles, report drafts, document search,
  and the model agent remain fail-closed.
- No bulk ingestion of all 8,391 current datasets. The system retains the
  catalog and reviewed evidence, materializes bounded data needed for a use case,
  and can clean transient working data after publication.

# Read-only live product acceptance

`ops/kubernetes/verify_product_workflows.py` now uses **DISTRACOM** for both
organization lookup and independent OFAC/UN screening. It never creates cases
or notes. `--write-synthetic-case` is retained only to refuse old invocations
with `SYNTHETIC_CASE_WRITES_FORBIDDEN`, before requests or receipt writes.
This supersedes the synthetic-case procedure in
[content-snapshot release instructions](CONTENT_SNAPSHOT_RELEASE.md).
Historical release receipts are not rewritten or reclassified as genuine cases.

Public acceptance still checks the asserted release, readiness, source accounting,
semantic non-approval, real company observations, shared lookup evidence/reuse,
and independent screening versions/evidence/reuse without clearance claims.
The two permitted public origins remain loopback through the existing forward
and the documented LAN address. Reads may exercise the existing source/cache
services; they do not submit case or note mutations.

## Optional genuine private case

The operator must supply `--existing-case-id` for an already existing genuine
case belonging to the authenticated operator's tenant, plus
`--api-image-config-sha256` from the verified OCI index → platform manifest →
configuration chain. There is no default case, search, sample or creation fallback.
Without a selected case the receipt explicitly says `private_case.status=not_checked`;
public success does not mean private-case acceptance.

The existing bootstrap credential stays in the exact API pod. The program permits
only authenticated GETs to `/health/ready`, `/v1/me` and the exact selected case.
Redirects and proxy forwarding are disabled for these private requests. Each
response is bounded to 5 MB and 15 seconds. No content or credential is sent to
the LAN origin. Kubernetes operations inspect pods or execute the read program;
the verifier never restarts, patches or deploys anything.

The case must match the requested ID and authenticated tenant. Each recent note
must match that same case/tenant; at least one typed, nonempty evidence reference
must exist, and source-revision references must identify a revision. A second GET
must return the same complete case detail, including notes and evidence, compared
only in pod memory. Known old synthetic acceptance titles are refused. The
operator is responsible for selecting genuine work: a title check is not proof
that arbitrary content is authentic.

For restart validation, first record the read-only baseline using the selected
case, release and image configuration digest. After an independently authorized
API restart, invoke the same verifier with those same arguments plus
`--reopen-case-only --previous-receipt <baseline-path>` and a separate output path.
The verifier requires the same release/image, changed pod UID **and** container ID,
and unchanged case ID/version/tenant and recent-note/evidence counts. It checks
runtime identity again after the reads. Old synthetic receipts cannot serve as
the baseline. Neither phase creates or modifies the case.

## Evidence and retention limits

Private validation reports `persistence_status=pass` only for the bounded reads,
but overall `status=partial`: typed persisted references are **not** independently
resolved source evidence. The API's case GET returns at most 50 recent notes;
this verifier cannot certify all older notes, every referenced artifact's contents,
case authenticity, cross-tenant denial, disaster recovery or human UAT. Restart
proof binds API-returned version/counts and runtime replacement; it is not a
byte-for-byte comparison of all private contents across restart.

The private receipt retains application case/tenant IDs, version, counts and
runtime identity only. Keep it access-controlled. No title, description, note
body, source row, evidence label/URI, credential or private-content hash is exported.
CLI failures emit safe codes, not provider response bodies or model-validation
values. Missing genuine case/evidence or an unavailable private runtime must not
be replaced with fabricated contents to make acceptance pass.

## Bounded validation on 2026-09-08

At 15:41:02 UTC, real loopback HTTP acceptance against the then-deployed
`sha-9f55d9bb66e5f7cde8e6abd6cd6ae06c440936ff` returned four DISTRACOM lookup
observations with unchanged evidence on reuse. OFAC and UN each returned
`no_name_candidate` with reused publication evidence and `clearance=false`.
This is no clearance conclusion and is not acceptance of the next release.
Source accounting remained 121,711 known objects, 22,120 current registry records
and `first_layer_complete=false`. Only counts, hashes and safe statuses were printed.

Host and embedded private programs compile; final Ruff lint/format checks passed.
The legacy write flag was invoked and refused with
`SYNTHETIC_CASE_WRITES_FORBIDDEN` (exit 1), before requests or output writes.
No genuine case ID was supplied, so no private request
or restart proof was attempted. No mocks, fixtures, tests or deployment files were
changed. Existing verifier tests still assume synthetic creation/old signatures;
their authorized replacement or adjustment remains with the main integrator.

## New live release acceptance

The same real public acceptance passed against deployed
`sha-d433f9e4c408e51839a6b0efae4fc91f40ffe410` at 2026-09-08T16:26:20Z.
Four DISTRACOM observations and independent OFAC/UN publication reuse were
verified. Both list outcomes remained `no_name_candidate`, `clearance=false`.
Browser verification also queried the real DISTRACOM S.A. name and showed the
two source results separately. No synthetic case or note was created.

The exact two historical acceptance cases have now been recoverably quarantined;
see [case quarantine](CASE_QUARANTINE.md). Genuine case persistence remains
`not_checked` because no existing genuine case was selected.

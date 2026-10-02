# Retained report comparison and selected-field derivatives

This local implementation advances R052/R053/S29. It does not establish real-customer,
public HTTPS recipient, or human accessibility acceptance. Original artifacts are
immutable. An extract is a separate report; it does not revoke or replace its parent.

## Ownership and read boundary

P05 owns migration `p05_0030__report_derivatives.sql`, immutable parent/selection/actor
receipts, command idempotency, normal report requests and case/report links. P18 owns
the versioned structural adapter, projection, deterministic verifier and rendering.
P03 owns all four artifact writes and verified readback. P20 provides authenticated
private routes; the same-origin gateway forwards only the caller's credentials.

`GET /v1/workflows/{case_id}/reports/{report_id}/view?version=N` reads exactly one
retained `input_json` artifact, bounded to 1,000,000 bytes. Artifact, object and report
input hashes must agree, and its case/revision/work hash/template/cutoff must match the
retained P05 request. The service rechecks current authorization, case lifecycle and
report version after object I/O. A missing, oversized, corrupt, inaccessible or unknown
input fails explicitly. It never rebuilds the input from a newer case head.

The viewer supports the versioned `case_workflow_v1` original and
`case_workflow_redacted_v1` extract. A comparison shows two explicitly selected retained
reports and both provenance bindings. Field presence means presence in that report,
not deletion from a source. Current source-impact annotations remain separate and
bound to each report's retained work revision. No supersession is invented.

## Selection and rendering

The user opens an original report, chooses fields (none are selected initially), then
requests `/redaction-preview`. `/derivatives` requires that exact preview SHA-256,
parent state version, parent input SHA-256 and sorted unique field IDs. Selection is
bounded to 100 catalog entries. Individual scope fields, owner and note are selectable;
decision plus conditions, checks, tasks, qualification, supplier comparison, and each
complete evidence record are atomic groups. Arbitrary leaf selectors are rejected.
This prevents stripping quote units, denominators, time bases or conditions from a
selected structured record. A selected group may still contain private names or notes;
the full values are shown before confirmation. This is not automatic anonymization.

The distinct P18 template reconstructs only selected values from the original retained
bytes. It retains mandatory opaque provenance, revision/cutoff and invariant limits.
Original title, author, reviewer and outcome caveats are not copied. Decision outcome
is included only when its complete decision group is selected. Derivatives cannot be
used as new parents. The verifier reconstructs the entire expected projection before
writing JSON input, evidence manifest, HTML and PDF, then rechecks authorization and
exact parent input/version after final artifact I/O before publishing success. A
failed attempt remains failed; it never substitutes an original full report.

The original report bytes and metadata remain unchanged. Independent output hashes
and immutable lineage distinguish the extract. Rendering calls no source/provider.
Parent state changes after preview are conservative conflicts; the user must obtain a
new preview. Completed extract reads use their own retained artifacts and authorization.

## Recovery and sharing

A browser marker stores only tenant/actor/case-scoped key, request digest, selected IDs
and opaque parent/preview bindings. It stores no selected values. Transport/5xx,
session changes, permission/rate-limit failures or invalid receipts retain the marker.
Recovery reads the actor-bound operation receipt and exact immutable receipt again;
a stale actor/token/selection response cannot clear it. Explicit resend uses the same
key and body. A narrow server validation refusal can clear only after an authorized
operation GET returns the exact not-found code with HTTP404. A successful request
means queued report creation, not completed artifacts. Rendering and download retain
the normal report execution and artifact-hash checks.

Managed sharing binds the completed extract's report version and its own PDF/HTML
hashes and sizes. Creation requires the reviewed derivative receipt hash, preventing
an unreviewed original/extract substitution. Recipients receive only the selected
formats and fixed extract disclosure (group count and provenance hashes); neither
input JSON nor evidence JSON is shared. Existing expiry, lifecycle, grantor permission,
quarantine and revocation checks remain active for every download. Revocation cannot
recall previously downloaded copies. See [LIFECYCLE_AND_REPORT_SHARING.md](LIFECYCLE_AND_REPORT_SHARING.md).

## Local verification

- `packages/cpdi-reports/tests/test_retained_report_derivatives.py`: real SQLite, local
  P03 and PDF rendering; denied canaries and omitted outcome caveats absent from every
  output and PDF metadata; original bytes unchanged; distinct retained reports despite
  a newer head; object corruption/current revocation; immutable restart/replay lineage;
  revocation during final I/O cannot publish success; derived share scope.
- `apps/api/tests/test_report_views.py`: authenticated closed routes over real P05/P18
  with an isolated artifact port; exact versions/inputs, actor-bound recovery, refusal
  without a receipt, foreign case/role denial and corrupt input refusal.
- `apps/web/tests/report-views.test.ts`: retained comparison, binding/hash verification,
  stale response suppression, preview admission, uncertain-write same-key resend,
  independent actor scopes and exact receipt/readback clearing.
- Existing lifecycle and private-gateway suites preserve original-share compatibility,
  secret/session isolation, bounded artifact downloads and closed routes.

These are isolated tests. They neither create production cases nor certify an external
recipient journey or business outcome.

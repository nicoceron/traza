# Citation-bound commercial assessments

This bounded implementation addresses C110/C117/R049 and S42/S45/S46. It records a
human interpretation of selected evidence. It does not authenticate a certificate
publisher, certify a supplier, infer capability from directory presence, guarantee
commercial fit, or approve a relationship. No external certificate service is called.

An opportunity can retain a specification-fit assessment. A shortlist can retain an
assessment of an explicitly selected supplier certificate. Both use the ordinary
P05 work revision, optimistic expected revision, actor-owned operation receipt,
audit transaction and current case permissions. Up to 20 assessments, each with at
most four citations, belong to a case revision. Replacing an assessment identifier
creates another revision; earlier revisions retain their original interpretation.
The absent field is excluded from serialization, so old workflow and report hashes
remain unchanged. Old free-text fit/certificate notes are unbound declarations;
they are neither migrated into evidence nor treated as typed assessments.

A source citation selects an exact retained procurement evidence hash, explicitly
selected observation, description field and Unicode code-point span, with its quote
hash. A document citation selects an exact same-case document revision/hash and
extraction revision/hash. The server resolves its stored artifact hash, page locator,
quote hash, provenance, extraction method and review. Clean/released current document
state and the current extraction head are required. Manual transcription remains
labelled manual. No quote text is copied into the immutable assessment record; current
authorized quote reads come from the existing source/document owner. User-entered
rationale and observed values remain private user declarations.

A positive certificate interpretation requires a supplier certificate, literal
agreement of holder with the selected directory name, exact requested activity,
operating site and product targets, four explicitly cited coverage assertions, and
current start/end dates. Observed dimension values must occur in their selected
quotes; issuer and ISO dates must occur in the quoted text. This conservative first
slice performs no name crosswalk, date-format conversion, OCR or issuer verification.
Different identities or date formats require an unknown result and further review.
Issuer accreditation is always displayed separately and never counts as supplier
certification. Contradiction and unknown are valid recorded outcomes.

`POST /v1/workflows/{case_id}/commercial-assessments` uses `RecordCommercialAssessment`
and the existing workflow idempotency key. Replay precedes revision and evidence
checks. Validation/append/audit/operation insertion are atomic. The command resets
the case decision to pending. Generic work updates cannot inject, remove or alter the
server-bound assessment list. A transition to qualified/pursuing requires a supported
fit with currently usable citations and matching scope. Changing the scope of an
already qualified/pursuing case reopens it as needs_information. An explicit
fit reassessment also reopens that qualification, so replacing its support with
unknown or contrary evidence cannot leave the current stage qualified. Unrelated legacy
edits remain possible. This never overwrites the prior stage or review in history.

`GET /v1/workflows/{case_id}/commercial-assessments?revision=N` verifies exact retained
work and current authorization on every call. Its separate current interpretation
checks the present scope, selected supplier, source operational state, document and
extraction heads, and certificate dates. A changed scope, unavailable/withdrawn
source, deleted document, changed extraction review or revoked authority cannot be
presented as a current supported interpretation. Historical work bytes remain intact.
The response binds tenant/case/revision/work hash and each assessment hash. It never
returns quote text for changed/unavailable evidence. Authentication/authorization or
integrity failures are not converted to an ordinary empty state.

The workflow panel and stable opportunity/shortlist views use the same annotation.
Their owners remount for tenant, actor/session and revision changes; private quotes
and form bodies stay in memory. Shared workflow recovery stores only the operation
key/digest, verifies the exact retained work after POST and retains uncertainty on
permission or transport failure. An explicit correctable refusal clears only after an
authorized exact operation lookup proves 404 absence. Documents are selected from a
disclosed bounded first page of 50 current extracts; the Document workspace owns
upload, page extraction and review.

Original reports add a complete optional historical assessment section, including
scope, author/time, conclusion, limitations, certificate dimensions/dates and all
exact references. Selected-field derivatives expose that whole group as one unit,
never a standalone positive outcome stripped of its context. Reports do not claim
current document availability or certificate validity; readers must consult the case.
Existing reports without this group reconstruct identically.

Acceptance evidence uses synthetic isolated P05/API, gateway and browser fixtures.
No live customer assessment, real certificate validation, external receiver or
commercial outcome is claimed by this implementation.

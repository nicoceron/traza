# Durable workflow extension

Implements the dependency-ordered case work in FINAL_PRODUCT_PLAN.md on P05,
P18 and the existing private API. Frozen R1 contracts and public source reads
remain compatible. This is an additive contract, not a new persistence system.

* A workflow belongs to an existing private case. Each accepted command writes
  a complete immutable revision, an actor-bound operation receipt and audit in
  one P05 transaction. Updates require the expected workflow revision. Replays
  return the original revision; another payload with the same key is rejected.
* Source evidence is resolved by the API from existing producer services. The
  browser submits candidate identifiers or retained buyer-case identifiers,
  never authoritative source facts. Private scope, tasks, quotations and analyst
  conclusions never enter the shared source cache.
* Commercial states, shortlist readiness, source outcomes, review and business
  disposition remain separate. Closing needs a reason; a claimed win needs a
  customer evidence receipt. Missing required checks prevent approval. Scope or
  evidence changes reopen review and retain previous conclusions.
* At most ten shortlist candidates are explicit selections. Prices compare only
  with equal currency, quantity, unit, tax and delivery bases and valid dates.
  Capability and certificate records are declarations with exact scope, never
  inferred from directory membership or issuer accreditation.
* Reports pin a workflow revision and use P18's fetch-free rendering and P03
  artifact verification. P05's existing report lifecycle remains authoritative.
  Render failure is a failed report; downloads require current tenant/case access.
* Changes compare exact accepted source identities/revisions. Truncated or
  incomplete responses cannot establish removal. Duplicate changes produce one
  task; acknowledgements and reopened decisions remain in revision history.
* All collection reads are bounded and cursor-scoped. No synthetic examples,
  production data or credentials are checked into Git. Source licensing,
  customer identity-provider setup, recovery and customer acceptance are
  independently verified release dependencies.
* Browser readiness must match the exact displayed workflow revision. A newer
  head cannot supply rankings or approval gaps for an older case view; historical
  views retain their evidence and require opening the current revision to check
  current readiness. Both comparison and case editing use the same validator.
* Uncertain browser commands retain only an operation key and digest, scoped to
  tenant and actor. Recovery verifies the operation receipt and exact retained
  revision hash before clearing the key. Legacy unscoped keys are not discarded
  or silently attributed: they require successful authorized reconciliation.

## Batch preparation and admission

Manual case IDs and UTF-8 CSV files use the same retained batch workflow. CSV
intake accepts at most 128 KiB, 100 nonempty data rows, 20 columns and 1,000
characters per cell. The shared delimited-text parser also serves private-list
imports under their existing larger bounds. Encoding/control failures reject
the whole file; inconsistent column counts, formulas (including ignored
columns), cell line breaks and invalid IDs are visible row errors. Quoted
separators remain literal text. No name or NIT is inferred into a case identity.

`POST /v1/batches/import/preview` proposes a case-ID column only when its header
is unambiguous. The user must explicitly confirm the column. Original record
numbers and duplicate correspondence survive; duplicates share the first row's
execution. All row errors must be corrected. File text stays in memory during
preparation and is not retained in the batch or browser storage.

The ordinary source preview binds the exact file, delimiter, header choice,
mapping, rows, case revisions and policy into `preview_sha256`. Confirming a
batch reparses the file and verifies that mapped rows are identical; changing
even an ignored cell invalidates the preview. Manual requests omit the optional
file field from serialization, preserving their existing operation hashes.

The browser consults `/v1/usage/admission` for independent rows, verifies the
applicable budget records, and displays consumed/reserved/remaining units before
confirmation. It separately shows the source-call upper bound and the absence
of a monetary price. This preview is not a reservation: execution still admits
each row atomically. A stored batch also requires a current admission preview
before its next bounded run. The browser submits the displayed batch version
and an explicit maximum of 1–10 items; the server rejects an already changed
batch and enforces that maximum. Atomic command admission binds its idempotency
key to the batch, version and maximum, fixes the exact row set, and advances the
batch version. Each subsequent claim and completion compares the retained
version, so a cancel/resume or another command stops the old run before it can
claim another row. An interrupted run retains and returns the actual current
batch state; it does not report every admitted row as completed. The operation
receipt advances with each committed result.
Retrying the same command returns its retained batch receipt without starting
more rows; changing its version or maximum conflicts. A crashed or interrupted
run is reconciled to the current batch, and remaining or expired work needs a
new explicit command. Existing callers using an empty execution body retain
the original ten-item upper bound with the same durable command semantics.
Refresh accounting and watch comparisons include only the selected sources of
the exact refreshed revision. Historical observations retained after narrowing
a policy are not counted again; a replay uses its retained policy even when the
current case has since changed.

October 2 local regression evidence: `test_batch_intake.py`,
`test_repeated_work.py::test_csv_confirmation_binds_raw_file_and_mapping_to_the_source_preview`,
`test_repeated_work_routes.py::test_csv_preview_requires_auth_and_revalidates_the_explicit_mapping`,
`test_batch_execution_bounds.py`, `test_batch_execution_concurrency.py`,
`test_repeated_work_source_scope.py`, and browser client `batch-intake.test.ts`.
These isolated fixtures establish rejection, correspondence and bound behavior;
they do not establish customer-file acceptance, measured provider prices or
deployed batch usefulness.

# Documents, KYB requests, counterparty submissions and declared ownership — September 30, 2026

This checkpoint (branch `claude/product-documents-kyb`, based on `4381308`) adds
secure customer document intake, ClamAV quarantine, bounded text extraction with
exact page locators, versioned conditional KYB templates, capability-link
counterparty requests with a separate portal and gateway, attested submissions,
dated ownership declarations and a hold-aware document deletion workflow. It does
not finish the plan. The [acceptance matrix](ACCEPTANCE_MATRIX_2026_09_22.md) is
unchanged; this record states what the new code proves and what remains.

Document collection is enabled only when private storage, a public portal
origin and (for release to review) a configured `clamd` exist. Each missing
dependency surfaces an explicit Spanish *not configured* state. **E-mail delivery
is not built**: the issuing analyst copies a link shown once and sends it through
an authorized channel; the product says "Envío por correo no configurado".

## Architecture

| Layer | Implementation |
| --- | --- |
| P01 contracts | [`documents.py`](../../packages/cpdi-contracts/src/cpdi_contracts/documents.py) (revisions, scan/extraction summaries, page locators, extraction records, work tickets), [`kyb.py`](../../packages/cpdi-contracts/src/cpdi_contracts/kyb.py) (closed equality/membership conditions, templates, frozen requests, portal view, submission receipts, field validation), [`ownership.py`](../../packages/cpdi-contracts/src/cpdi_contracts/ownership.py) (parties, holdings, totals, chain gaps, chain products, fixed `declared_not_registry_verified` disclosure). Every retained record is canonical-hash verified. |
| P05 migrations | `p05_0020__tenant_documents.sql`, `p05_0021__kyb_requests.sql`, `p05_0022__ownership_declarations.sql`. Revision, extraction, template, request, submission, ownership and operation-receipt tables have no-update/no-delete triggers. Mutable tables are limited to processing projections, upload reservations, portal sessions, drafts and deletable private text. `kyb:request` is granted to exact analyst/reviewer/workspace-admin assignments and `kyb:template` to workspace administrators; `internal:document_processing` is code-owned for the internal service. |
| P05 repositories | [`documents.py`](../../packages/cpdi-app-state/src/cpdi_app_state/documents.py), [`kyb.py`](../../packages/cpdi-app-state/src/cpdi_app_state/kyb.py), [`ownership.py`](../../packages/cpdi-app-state/src/cpdi_app_state/ownership.py), registered in `state.py`; the linked-task gate runs inside `WorkflowRepository._validate`; lifecycle retention counts and offboarding include the new stores. |
| P03 | `tenant_document_key`, `TenantDocumentStore` and hash-verified `delete_object` that only works under prefixes explicitly configured as purgeable (`tenant-documents/`). |
| P20 | Streaming multipart intake ([`document_intake.py`](../../apps/api/src/cpdi_api/document_intake.py)), clamd INSTREAM adapter ([`document_scanner.py`](../../apps/api/src/cpdi_api/document_scanner.py)), isolated pypdf extraction ([`document_text.py`](../../apps/api/src/cpdi_api/document_text.py)), leased processor ([`document_processing.py`](../../apps/api/src/cpdi_api/document_processing.py)), tenant routes ([`document_routes.py`](../../apps/api/src/cpdi_api/document_routes.py)), KYB and portal routes ([`kyb_routes.py`](../../apps/api/src/cpdi_api/kyb_routes.py)); multipart is accepted by the request-boundary middleware only on the two exact upload paths. |
| P21 | `document_processing_sensor` / `document_processing_job` over signed `/internal/v1/documents:due|execute` callbacks, stopped by default like webhooks. |
| P22 | `compose_document_store` builds a purge-scoped store (S3 in production; `CPDI_DOCUMENT_STORE_LOCAL_ROOT` only outside production). |
| Gateways | Private BFF allowlists the exact new routes, streams a bounded multipart body to `/v1/documents` only and re-proves PDF/PNG/JPEG magic on download. New [`api/cpdi-counterparty.js`](../../api/cpdi-counterparty.js) forwards only `__Host-cpdi-submit` to seven portal routes; `server.mjs` routes it. |
| Web | Case tabs **Documentos**, **Solicitudes**, **Propiedad** ([`CaseDocumentsWorkspace.tsx`](../../apps/web/src/components/CaseDocumentsWorkspace.tsx)); `/kyb-templates` ([`KybTemplateWorkspace.tsx`](../../apps/web/src/components/KybTemplateWorkspace.tsx)); `/submit` external portal with a minimal shell ([`CounterpartyPortal.tsx`](../../apps/web/src/components/CounterpartyPortal.tsx)); clients in `documents.ts`, `kyb.ts`, `counterparty.ts`. |

**Background processing choice.** Scanning, extraction, purges and abandoned
upload reconciliation follow the existing P21 + signed-callback pattern used by
webhooks and scheduled watches instead of a new in-process worker: Dagster
already provides run history, bounded retries and stopped-by-default operation,
the API remains request-driven, and P05 leases (5 minutes, bounded attempts,
backoff) make a killed run recoverable after lease expiry. No SQLite transaction
is open while clamd, the object store or the PDF parser runs. When no scanner is
configured, intake records `received` and an explicit `scan_unavailable`
(`SCANNER_NOT_CONFIGURED`) revision immediately, so no schedule is needed to show
the honest state.

**PDF parsing isolation.** `pypdf` runs in `python -I -m cpdi_api.document_text`
with CPU and address-space limits (where the platform allows), a 90 s wall clock,
200-page and 20,000-character-per-page bounds and a bounded output. Encrypted,
unreadable or text-less PDFs become `failed`/`no_text_layer` states that require
manual transcription; images are `not_applicable` (no OCR is claimed).

**Deletion model.** Immutable revisions carry only hashes of private text.
Display names, page text, quotes and values live in `document_content`, which the
deletion workflow removes in the same transaction that appends a
`deletion_pending` receipt; the object purge then completes the receipt
(`deleted`, `object_deleted_at`). The UI shows "Contenido eliminado". Active
holds and submitted counterparty files refuse deletion; submitted files follow
the case lifecycle.

## Requirements

| ID | Status | Evidence | What remains and why |
| --- | --- | --- | --- |
| R025 | Verified (engineering, local) | Contract condition/resolution tests (`test_conditions_are_closed_and_resolution_is_deterministic`); P05 `test_template_versions_are_immutable_and_requests_freeze_requirements`; API `test_templates_conditions_and_request_issue`; local browser: draft → preview for a case context → publish revision 3 → request frozen to that hash. | Customer-authored templates and legal review of notices are an external gate. |
| R026 | Verified for the capability-link path; external gate for e-mail | P05 `test_portal_draft_upload_submit_replay_and_task_receipt_gate`, `test_revoked_and_expired_links_fail_closed_and_withdraw_uploads`; API `test_portal_exchange_draft_upload_submit_and_fail_closed`, `test_portal_disabled_and_revoked_links`; gateway tests; local browser issue → open → submit, replayed submit returned the same receipt, reused link failed closed. Issued/opened/submitted/revoked receipts are request revisions. | CPDI does not send e-mail (by design, not configured); actual delivery to a real counterparty is not accepted. |
| R027 | Verified (engineering) | `ExtractionRevision`/`OwnershipRevision` provenance types exclude official records; P05 and API tests assert provenance is unchanged after accepted + corroborated review; web test rejects a provenance change by hash. | Genuine reviewer workflow acceptance. |
| R028 | Verified (engineering + local real ClamAV); external gate for production scanner | API `test_upload_validation_rejects_unsafe_files_and_cleans_scratch` (text, extension/type mismatch, executable, empty, 10 MiB+, unknown field, storage failure), `test_scan_extract_review_download_and_injection_stays_inert`, `test_deletion_refuses_hold_then_purges_object_and_text`; `test_real_clamd_detects_eicar_and_passes_clean_pdf` passed against local ClamAV 1.5.4 (database 28121) with EICAR detection; local browser upload was scanned clean by that daemon and extracted into exact page spans. Tenant isolation: P05 cross-tenant reads return not found. | Production clamd deployment, `DeleteObject` permission on the document prefix, privacy review of document categories (R031) and enabling the P21 sensor are operator/customer gates. |
| R029 | Verified | Issuing a request appends an open linked task (owner, due date = expiry); `assert_task_transitions` rejects closing without the submission receipt id and cancelling/removing while the request is open (P05 + local browser: first save rejected with a Spanish message, save citing the receipt accepted as revision 3). Request issuance is hidden unless storage and portal are configured. | — |
| R030 | Verified (engineering, local) | Contract `test_ownership_totals_gaps_and_chains_never_claim_registry_facts` (per-basis totals ≤ 100 %, undeclared remainder, incomplete-chain markers, cycle rejection, citation required for official-record references); P05 `test_ownership_declaration_review_keeps_provenance` (source binding, independent review, content change resets review); local browser: declaration from a submission showed 70/30 declared/undeclared, an incomplete chain and a 35 % chain product labeled unverified. UI states CPDI has no RUB access. | Genuine declarations; natural-person data handling needs the R031 purpose/retention review before customer use. |
| R032 (documents) | Verified for tenant documents; Partial overall | P05 `test_deletion_refuses_holds_removes_text_and_keeps_receipts`, `test_restriction_and_offboarding_close_documents_and_capabilities`; API deletion test purges the stored bytes; local browser deletion removed the object file and all private text rows while the receipt remained. | Object-store versioning/backups and restore manifests may still hold bytes until their own expiry; other artifact types (reports, indexes) keep their previous limits. Downloaded copies cannot be recalled (stated in UI and runbook). |
| R045 (upload/extraction) | Verified for this path | Web `reads page text only for the exact document bytes and renders it as inert text` (script/img/link markup escaped, no `dangerouslySetInnerHTML`); API test returns injected instructions verbatim as JSON data; `test_uploaded_content_never_reaches_agent_tools` proves the six-tool agent registry and its services have no tenant-document access. | Integrated agent/source injection acceptance for other paths remains as recorded in the matrix. |
| R048 (uploads) | Verified for upload/processing paths | Intake scratch removed on success, rejection, storage failure and client disconnect (`test_client_cancellation_and_restart_leave_no_scratch` drives a real mid-body `http.disconnect`); stale intake and processing scratch swept at composition; processing scratch empty after successful and failed extraction; lease expiry after a killed worker (`test_quarantine_until_clean_scan_and_extraction_restart`); abandoned reservations purged after 15 min; expired/revoked requests withdraw unsubmitted uploads exactly once. | Abrupt-kill behavior under production resource limits and load is not measured. |
| C119 | Verified for documents, extractions and ownership | Origin (provenance), processing (text-layer span vs manual transcription), review and corroboration are separate fields with independent validators and UI columns; an independent reviewer is required to accept or corroborate. | — |

## Screens

| ID | Status | Evidence | What remains |
| --- | --- | --- | --- |
| S16 KYB request template | Verified locally | `/kyb-templates`: purpose, retention and attestation notices, fields/documents with closed conditions, validity, draft → preview for a declared context → publish exactly the previewed draft, history; request issuance in the case is a separate confirmed action showing the link once. Checked in the browser at desktop width. | Authenticated customer (OIDC) session acceptance; 375 px checked only for case and portal screens. |
| S17 External portal | Verified locally | `/submit` minimal shell without workspace navigation: capability fragment cleared before any request, notices, conditional fields, ownership table, uploads with quarantine states, server-side draft, attestation, submission receipt; revoked/expired/submitted links show one unavailable message. No horizontal scroll at 375 px after wrapping hashes. | Real counterparty participant; Vercel body limit (~4.5 MB) for the serverless gateway path. |
| S18 Documents and declarations | Verified locally | Case **Documentos** (quarantine, engine/signature, extraction state, verified download, inert page text, exact span or manual value, separate origin/processing/review/corroboration, deletion receipt), **Solicitudes** (receipts, linked task, revocation, submission view) and **Propiedad**. No new horizontal overflow at 375 px (the pre-existing case-type tab list overflows by 44 px). | Customer workflow acceptance. |

## Security and privacy notes

- Uploads: magic-byte sniffing must agree with the part `Content-Type` and file
  extension; object keys are server-generated; downloads are `attachment`,
  `nosniff`, `sandbox` CSP, verified by SHA-256 in the API, the gateway and the
  browser. Quarantined or infected bytes are never served.
- Capability links: 256-bit tokens stored as SHA-256 verifiers, expiry ≤ 30 days,
  revocation, uniform failure, bounded opens/sessions (≤ 50/≤ 5), sessions ≤ 60
  minutes in an HttpOnly `__Host-` cookie, same-origin writes, issuer must still
  hold `kyb:request`, case lifecycle and active workspace re-checked on every use.
- The portal gateway rejects bearers and forwards no workspace cookie; the private
  gateway and public gateway cannot reach portal routes (tested).
- Browser storage keeps only key/digest/action markers; drafts, values and
  reasons never enter sessionStorage (tested).

## Verification

Commands run in the worktree (final counts in the branch report):

```bash
uv run ruff format --check . && uv run ruff check .
uv run python scripts/check_boundaries.py
uv run python scripts/check_lock.py && uv run python scripts/check_references.py --all
uv run pytest -q packages/cpdi-contracts packages/cpdi-app-state packages/cpdi-object-store
uv run pytest -q packages/cpdi-contracts packages/cpdi-app-state apps/api tests/e2e -p no:cacheprovider
uv run pytest -q apps/dagster apps/web-contract
(cd apps/web && npm run typecheck && npm test)
CPDI_TEST_CLAMD_PORT=<port> uv run pytest -q apps/api/tests/test_document_scanning.py -k real_clamd
git diff --check
```

Pre-existing failures, identical on `4381308` in a clean baseline worktree:
`tests/e2e/test_source_foundation_semantic_contracts.py` (3 tests; the retained
data is a symlink outside the worktree, so `relative_to(ROOT)` fails) and
`ops/tests/test_oracle_pilot.py::test_oracle_pilot_stays_within_memory_budget_and_single_run_concurrency`
(unexpected `api-internal` service). `ruff format --check .` also failed on
`4381308` for `apps/web-contract/tests/test_openapi_compatibility.py`; this branch
edits that file and formats it.

**Local acceptance (not a release receipt).** A development API (TLS, migrations
through `0022`), the internal listener, the Node web server and a real `clamd`
(ClamAV 1.5.4, database 28121) ran from scratch state with a local document store.
Acceptance principals were issued locally; the case was a scenario-backed market
case created for this check. Through the browser: a template was drafted,
previewed for the case context and published; a request was issued and its link
copied; the portal saved a draft with fields and a declared ownership table,
uploaded a PDF (scanned clean by clamd through the signed P21 callback client,
two pages extracted), attested and submitted; the reused link then failed closed.
The analyst recorded a value by exact span, self-review was refused, a separate
reviewer accepted and corroborated it with the submission receipt, ownership was
registered from the submission, the linked task closed only when citing the
receipt, and a mistaken upload was deleted with its object and private text
removed. The tenant audit chain and database integrity check passed. Nothing was
deployed to the cluster.

## Remaining acceptance

Production clamd and object-storage purge permissions, enabling the P21 sensor,
customer OIDC sessions, a genuine counterparty submission, natural-person data
review (R031), backup/restore handling of purged objects and any e-mail delivery
(explicitly not configured) remain outside this checkpoint. See the
[operator runbook](../../ops/runbooks/DOCUMENT_SCANNING.md).

## Extraction correction follow-up

The same-ID append-only correction and paginated retained history now have an explicit contract in [EXTRACTION_CORRECTIONS.md](EXTRACTION_CORRECTIONS.md). A correction resets review/corroboration, preserves prior hashes and text until normal document deletion, and makes prior extraction citations unavailable as current commercial support. Document command recovery verifies the exact retained result before clearing an uncertain operation. This closes the bounded extraction correction journey; it does not claim complete cross-artifact erasure or external KYB delivery.

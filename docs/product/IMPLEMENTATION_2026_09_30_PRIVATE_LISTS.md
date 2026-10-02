# Tenant-private lists in relationship review — September 30, 2026

This record covers R022 (tenant-owned private lists) and its integration into the
relationship-review check model. It is an implementation checkpoint on branch
`claude/product-private-lists` (base `4381308`), not a release certificate. It
does not edit the [acceptance matrix](ACCEPTANCE_MATRIX_2026_09_22.md); the status
below is proposed for the integration lead.

October 2 follow-up: [bounded entry-content removal](PRIVATE_LIST_ENTRY_RETENTION.md)
adds retired/expired-list purge receipts and verified recovery. The original
append-only description below is the September 30 baseline.

## What a private list is

A private list is the customer's own record, created for one declared purpose
(`counterparty_review`, `supplier_exclusion`, `customer_exclusion`,
`conflict_of_interest`) with a legal-basis note, an accountable owner, an owner
review cadence (7–730 days) and a retention end date (today to ten years). The
purpose never changes after creation; another purpose needs another list.

| Object | Storage (P05 migration `p05_0023`) | Immutability |
| --- | --- | --- |
| List revision (metadata, status, head content version, manifest hash, review due date) | `private_list_revision` | Append-only, `previous_sha256` chain, row bindings re-verified on every read |
| Content version (source, counts, manifest, import receipt) | `private_list_version` | Append-only; manifest = hash of the exact active entry set |
| Entry revision (NIT, name, aliases, category, private note, source reference, `valid_until`, added/updated by) | `private_list_entry_revision` | Append-only; removal is a tombstone that copies no content forward |
| Match keys (NIT base, normalized name and aliases) | `private_list_match_key` | Append-only, indexed per tenant/list |
| Command receipts | `private_list_operation` | Append-only, bound to actor, request digest and resulting revision/version |
| Case-use projection (case revision, check, list, version, entry validity) | `private_list_case_use` | Written in the same transaction as each case revision |

All tables have no-update/no-delete triggers. The contract module is
`packages/cpdi-contracts/src/cpdi_contracts/private_lists.py`; the repository is
`packages/cpdi-app-state/src/cpdi_app_state/private_lists.py`.

### Identifiers and names

Only corporate NITs are accepted, with the same scope and DIAN weights as the
company directory (`[89]` + 8 digits; `41,37,29,23,19,17,13,7,3`). Accepted forms
are `900123456`, `900.123.456` and either with `-DV`. A declared digit must match
(`ROW_DV_MISMATCH`); an undeclared digit is calculated and recorded as
`calculated_not_declared`. Other digit strings are rejected as outside scope
(natural-person identifiers are not collected, consistent with R031). Name
normalization is identical to organization screening (case, accents,
punctuation; no fuzzy variants); `tests/e2e/test_private_list_parity.py` proves
parity with the directory check digit (5,004 bases) and screening names.

An entry's identity is its NIT when declared, otherwise its normalized primary
name. Two active entries can never share an identity; two file rows with the same
identity are both rejected (`ROW_DUPLICATE_KEY`), never merged.

## Permissions

| Permission | Granted by `p05_0023` and `ROLE_PERMISSIONS` | Allows |
| --- | --- | --- |
| `private_list:manage` | `workspace_admin` | Create, change, retire, edit entries, preview/commit imports, audited export, entry history and earlier-version content |
| `private_list:read` | `workspace_admin`, `reviewer` | List metadata, versions, history, current entries (body-only search), affected cases (also needs `case:read`) |
| `private_list:screen` | `workspace_admin`, `reviewer`, `analyst` | Run the policy-selected list check on a relationship case (also needs `case:write`) |

Viewers and API clients receive none. The migration only appends to the exact
roles, preserves custom grants and inactive flags, and never reactivates an
identity (`test_additive_permission_upgrade_preserves_disabled_and_unrelated_roles`).

## Safe import (R057)

1. The browser reads the file strictly as UTF-8 (`TextDecoder` fatal mode); a
   UTF-16 BOM, invalid bytes or more than 512 KiB are rejected before upload.
2. `POST /v1/private-lists/{id}/imports/preview` is read-only. The server
   re-validates: at most 512 KiB, 5,000 rows, 20 columns and 1,000 characters per
   cell; NUL/C0/C1 controls, bidirectional overrides and isolates, zero-width
   marks, byte-order marks inside the text, U+FFFD and unpaired surrogates reject
   the whole file (`PRIVATE_LIST_ENCODING_INVALID`), never a guessed repair.
3. Without a mapping the server proposes one from Spanish headers and blocks
   commit (`MAPPING_CONFIRMATION_REQUIRED`). The explicit preview shows per-row
   action (new/update/unchanged/error), normalized NIT and name, error codes,
   normalization notes (NIT formatting, calculated digit, whitespace, date
   reformatting, default category, formula prefixes), removals in replace mode,
   the resulting entry count and blockers. Errors can be skipped only in append
   mode and only by an explicit choice; replace mode requires a valid file.
4. `POST /v1/private-lists/{id}/imports` recomputes the plan and rejects any
   difference from `preview_sha256` (file, mapping, options, base version or
   manifest changed). The commit is one P05 transaction: list revision, version,
   entries, match keys, receipt and audit. The original file is not retained; the
   version keeps a receipt with the file hash, bounds, mapping and skipped row
   numbers with codes only.
5. Exports (`POST /v1/private-lists/{id}/exports`) are audited, return one exact
   version, prefix every cell that starts with `= + - @ TAB CR LF` with `'`, and
   keep the declared NIT form so re-importing an export is an exact no-op.

## Matching inside relationship review

A published review policy selects a list with `collection: "private_list"`,
`source_id: <list_id>` and `check_id: private-list-<list_id>`. Saving or
publishing such a policy requires an active, retained list of the same tenant
(`POLICY_PRIVATE_LIST_UNAVAILABLE`). `POST /v1/workflows/{case_id}/private-lists`
runs every selected list against the case's single selected directory
observation:

- The API reads the selected candidate's base NIT from the accepted directory
  transiently; P05 re-verifies it against the retained masked NIT, name and
  digit disposition (`PRIVATE_LIST_SUBJECT_MISMATCH` otherwise). Directory
  sources that declare no digit keep `not_declared_by_source`.
- Exact NIT → candidate flagged `exact_identifier_match`; normalized primary name
  or alias → candidate requiring review (a different declared NIT is flagged as
  `identifier_conflict`); no candidate → `no_match_in_version` ("Sin coincidencia
  en la versión N"), with `clearance: false`. Retired, expired or empty lists are
  `unavailable`. An owner review past its due date yields `partial`/`stale`
  evidence that cannot satisfy a required check. Entries whose `valid_until`
  passed are excluded and counted.
- Evidence (`WorkEvidence.kind = "private_list"`) carries the list ID, name,
  purpose, revision, version and manifest, each candidate's entry ID, revision and
  hash, masked identifiers and category. Private notes, source references and full
  NITs are never copied into cases.
- The check uses provenance `customer_record` and `deterministic_calculation`;
  outcomes cannot be rewritten by review (`WORK_POLICY_CHECK_INVALID`). Human
  review reuses the existing dispositions (accepted, rejected match, escalated,
  needs information). A disposition survives a re-run only when list version,
  status and matched entry hashes are unchanged; a new version resets it, adds a
  follow-up task, resets the decision and marks the revision
  `PRIVATE_LIST_EVIDENCE_CHANGED`. Earlier case revisions keep their evidence.
- Read-time supersession: readiness (`private_lists` states and
  `PRIVATE_LIST_RECHECK_REQUIRED:<check>` gaps), approval (`APPROVAL_REQUIRED_GAPS`)
  and the review queue (`stale_required`, mandatory-evidence priority) treat a
  retained match as reopened as soon as the list has a newer version, is retired,
  passes retention, is overdue for owner review or a matched entry expires.
  `GET /v1/private-lists/{id}/affected-cases` lists the latest visible case
  revisions in that state. Directory refresh removes obsolete list evidence with
  the screening evidence.

## Isolation and privacy (R022, C126, R001)

Every query is tenant scoped and requires an active tenant. Cross-tenant reads,
searches, policy references and screening return not found or forbidden
(`test_administration_reading_and_screening_are_separate_and_tenant_isolated`,
`test_private_list_api_import_match_readiness_export_and_isolation`). No list
code touches the public read cache or public BFF; `api/cpdi-public.js` has no
route for these paths (asserted in `private-proxy-function.test.mjs`). Search text
and file content travel only in JSON bodies, so they never appear in URLs,
browser history or access logs; audit metadata contains identifiers, hashes and
counts only; the API test asserts the logger saw no list content. The browser
keeps only operation markers (key, digest, action) in `sessionStorage`.

## Routes

Registered by `register_private_list_routes` and listed in
`apps/api/product-route-registry.json`, exact-allowlisted in
`api/cpdi-private.js` (1.2 MB body bound only for the two import routes; 60 KB
elsewhere), present in the regenerated current OpenAPI snapshots; frozen R1 is
unchanged.

| Method | Path | Permission |
| --- | --- | --- |
| GET/POST | `/v1/private-lists` | read / manage |
| GET/POST | `/v1/private-lists/{list_id}` | read / manage (update, confirm review, retire) |
| GET | `/v1/private-lists/{list_id}/history`, `/versions` | read |
| POST | `/v1/private-lists/{list_id}/entries/search` | read |
| POST | `/v1/private-lists/{list_id}/entries` | manage |
| GET | `/v1/private-lists/{list_id}/entries/{entry_id}/history` | manage |
| POST | `/v1/private-lists/{list_id}/imports/preview`, `/imports` | manage |
| POST | `/v1/private-lists/{list_id}/exports` | manage (audited) |
| GET | `/v1/private-lists/{list_id}/affected-cases` | read + `case:read` |
| GET | `/v1/private-list-operations/{key}` | manage (reconciliation) |
| POST | `/v1/workflows/{case_id}/private-lists` | screen + `case:write` |

## Screens

`/lists` ("Listas privadas", administration navigation) uses TanStack tables in
keyboard-focusable scroll regions for lists, entries, import rows, versions and
affected cases; Radix tabs (Resumen, Entradas, Importar, Versiones, Casos
afectados); loading, empty, error, stale (version conflict with reopen),
interrupted (receipt reconciliation or explicit key discard) and partial
(truncated preview/removals, more pages) states. Relationship cases show the
distinct "Lista privada del cliente · Registro del cliente" check with version
wording, candidates, supersession state and a run button when the pinned policy
selects a list. The policy studio offers active lists as a check source. Case
reports label the evidence with the list name and version.

## Runbook

- Deploy: trusted startup applies `p05_0023` (additive tables and role grants);
  no configuration or secret is required. Health checks never migrate.
- Create a list with purpose, legal basis, owner, cadence and retention; add
  entries or import a UTF-8 CSV through preview; publish a policy that selects
  the list; apply it to relationship cases; run "Verificar listas privadas del
  cliente". Reviewers disposition candidates with the existing check fields.
- After changing a list, open "Casos afectados" and re-run the check from each
  case; approval stays blocked until then.
- Confirm owner review before the due date, otherwise results are incomplete.
- At retention end the content is withheld and unusable; only retirement
  remains. Exports cannot be recalled once downloaded.
- An interrupted command keeps only its key; "Recuperar recibo" reconciles it.

## Requirement and screen status (proposed)

| ID | Proposed status | Evidence | What remains and why |
| --- | --- | --- | --- |
| R022 | Partial | Contracts, P05, API, BFF, UI above; `packages/cpdi-app-state/tests/test_private_lists.py` (20), `apps/api/tests/test_private_list_routes.py` (3), `packages/cpdi-contracts/tests/test_private_list_contract.py` (13), `apps/web/tests/private-lists.test.ts` (6), BFF test; local browser run below | Physical purge of expired/removed content is not implemented (retained immutable rows are withheld, consistent with the lifecycle stance). No authenticated customer (OIDC) browser acceptance and no genuine customer list. Repeated-work watches do not yet re-run list checks; re-running is explicit per case. |
| R018 | Partial (unchanged overall) | List outcomes keep candidate, version-scoped no-match, unavailable and stale separate; `test_list_outcomes_are_never_a_clearance` | Other R018 gaps (genuine positive public-source review) are unchanged. |
| R020 | Partial | Version-scoped list dispositions and reopening (`test_version_scoped_matching_reopens_and_keeps_historical_evidence`) | Supervisor escalation queue and genuine reviewed finding remain as before. |
| R024 | Partial | Match method, identifier conflict, policy requirement and business decision stay separate fields | No scoring added; usability proof remains. |
| R057 | Partial | Safe file/column mapping, row errors, duplicates, normalization, formula neutralization and unsafe-encoding rejection for list imports | Batch (S14) intake is not changed by this work. |
| C119 | Verified (unchanged) + extended | Lists are `customer_record` evidence; review cannot rewrite outcomes | — |
| C120 | Verified (unchanged) + extended | Unavailable/stale/superseded lists block approval (`test_superseded_or_expired_match_blocks_approval_and_queues_attention`) | — |
| C126 | Verified for this slice | Repository and API cross-tenant denial; no public cache/BFF path | Final all-route isolation audit remains an integration task. |
| S13/S38 (R022 screens) | Partial | `/lists` screen; policy studio list option; case check rendering | Authenticated customer and human WCAG review outstanding. |

## Verification record

Run in the worktree after the final commit:

- `uv run ruff format --check . && uv run ruff check .` and
  `uv run python scripts/check_boundaries.py`: pass.
- `uv run pytest -q packages/cpdi-contracts packages/cpdi-app-state apps/api tests/e2e -q -p no:cacheprovider`:
  2,037 passed, 5 skipped, 3 failed. The three failures are
  `tests/e2e/test_source_foundation_semantic_contracts.py`
  (`test_real_sidecar_is_deterministic_and_keeps_finance_gap_explicit`,
  `test_projection_reference_facts_and_finance_metadata_are_fail_closed`,
  `test_projection_rows_enforce_exact_grain_and_measure_null_withholding`): the
  retained source-foundation data is a symlink outside the worktree and
  `Path.relative_to` rejects it. They fail identically on `4381308` with the same
  symlink layout and are unrelated to this slice.
- `uv run pytest -q packages/cpdi-reports`: 52 passed.
- `(cd apps/web && npm run typecheck && npm test)`: typecheck clean; 49 Node
  gateway/server tests and 217 Vitest tests passed (1 skipped).
- `git diff --check`: clean.

Local browser acceptance (not customer acceptance): a throwaway TLS API over a
scratch P05 database and a scratch copy of the retained accepted directory
generation, and the built web server with the private BFF. Through the UI a
workspace administrator created a list, imported a CSV with mixed valid,
invalid and formula rows (preview, explicit mapping, skip, commit), searched
entries, ran the policy-selected check on a relationship case bound to a real
retained directory observation (exact NIT candidate against an isolated test
entry; the source declares no digit), saw read-time supersession after a new
version, and re-ran the check (reopened revision, version 2). All `/lists` tabs
had no page-level horizontal overflow at 375 px after wrapping long hashes. The
list content used was isolated test text, not a customer record, and the scratch
state was not retained in the repository. The pre-existing `/cases` type tabs
overflow at 375 px outside this slice.

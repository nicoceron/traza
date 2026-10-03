# Batch result export, portfolio watches and discovery continuity

Implemented for R058/S15 (per-row batch export), S13 (watch from a portfolio
row), R005/S05 (the selected discovery candidate survives reload) and R009
(labeled discovery-quality benchmark with search fixes). Evidence is source
tests on Pegasus only: no browser journey, customer session, LAN deployment or
genuine customer use is claimed. Run names and counts are listed at the end.

## Batch result export (R058/S15)

`GET /v1/batches/{batch_id}/export?version=N&format=csv|json` (`batches.export`)
returns every persisted row of exactly batch version `N` as an attachment. The
batch keeps only its current revision, so any other version is refused with
`409 BATCH_EXPORT_VERSION_CHANGED` instead of exporting different content. The
export is read authority (`case:read`) over the same per-case checks as
`GET /v1/batches/{id}`; a foreign tenant gets 404. Query parameters are closed
and unrepeated. Each download appends a `batch_results_exported` audit event
(`action=case:read`) with version, state, format, row count, neutralized-cell
count and the export SHA-256; the batch title is not copied into the audit.

- **Rows.** One row per item in original order, whatever its state: pending,
  running, succeeded, failed, cancelled and duplicate rows all appear, with
  attempts, refresh generation, result revision, error code, preview error and
  lease. The batch state (`partial`, `cancelled`, …) is repeated on every CSV row;
  the JSON document carries an explicit count per item state and validates that
  the counts and `item_count` match the rows. There is no aggregate "success".
- **Unknowns.** A missing value is an empty CSV cell or JSON `null`, never `0`.
- **Bounds.** More than 100 rows or 2,000,000 bytes is refused with
  `413 BATCH_EXPORT_BOUND`; nothing is truncated.
- **CSV safety.** UTF-8, every cell quoted, CRLF rows; every text cell starting
  with `=`, `+`, `-`, `@`, tab, CR or LF is prefixed with `'`. The guard is the
  private-list exporter's, moved to `tabular_intake.neutralize_cell` and shared.
- **Transport.** The API sets `Content-Disposition: attachment`, `no-store`,
  a sandbox CSP and an `ETag` equal to the body SHA-256. The private BFF admits
  only `version` and `format`, accepts only the requested media type, derives
  the filename itself (`lote-<id>-v<N>.<csv|json>`), bounds the body and keeps
  the ETag. The client recomputes the SHA-256, then checks tenant, batch,
  version, row order and per-state counts (JSON) or the exact header and every
  row's batch/version/row identity (CSV) before saving anything.
- **UI.** The batch panel in `/work` offers "Exportar resultados CSV/JSON" for
  the displayed version and explains that every row state is included.

## Watch from a portfolio row (S13)

`GET /v1/portfolios/{portfolio_id}/watches` (`portfolios.watches`) lists the
current watches of each saved member, bound to the portfolio version, member
case and tenant. More than 200 watches across the portfolio is refused with
`PORTFOLIO_WATCH_COVERAGE_BOUND` rather than truncated. The portfolio table has
a "Monitoreo" column: an existing watch shows its activity and opens in
Monitoreo; otherwise writers get "Vigilar". "Vigilar" re-reads the coverage
(it never creates a second watch when one appeared meanwhile), reads the case,
and creates the normal `WatchContent` through `POST /v1/watches` for that exact
case with the member's owner, the case's retained policy version, 24 h interval
and 48 h freshness. The existing repeated-work recovery marker makes the create
idempotent across a lost reply; the server still rejects non-relationship cases
and policy mismatches (`WATCH_SCOPE_INVALID`). Draft-only or unsaved rows ask the
user to save first. The model still permits several watches for one case when
created deliberately in Monitoreo.

## Discovery continuity (R005/S05)

The supplier candidate used to live only in `supplier-handoff.ts` memory.
`/screening` and `/suppliers` now carry the executed query `q` and the opaque
`candidate` identifier in closed search params (`discovery-links.ts`):

- the identifier must match `company-candidate-<64 hex>` and needs a valid
  3–120 character query; `/screening` drops it whenever a promoted `entity` is
  selected, so the two identity kinds can never both be selected;
- it resolves only inside the validated result of that same bounded query, and
  is never re-selected by name; when the observation no longer appears, the
  screen says so and nothing is selected;
- "Revisar esta identidad seleccionada" carries the supplier's executed query,
  not the candidate's name, so the exact candidate resolves from the shared
  cached result; workspace-search company hits now restore their candidate too;
- each selection is a history entry, so back/forward restore the previous one.

`discoverCompanies` now also checks that the response answers the requested
query, including the masked echo of identifier queries. The previous literal
comparison on `/suppliers` rejected every NIT search as an invalid response.
The `/suppliers` comparison shortlist (up to ten candidates) remains page state.

## Discovery quality benchmark (R009)

`tests/e2e/test_company_discovery_benchmark.py` runs the production
`CompanyDirectory.discover` path (parsing, 20-candidate limit, composition)
over the accepted Supersociedades 6cat directory, revision
`a4d5ccb281878a7a7ba7540dd49d6116883c3377d50866868627bb4ddd4cf7bc`
(47,349,760 bytes, SHA-256 `ed2aa4e7e2656065e762c008654fe39ff32ff9222c04148f3bd6de0e7cdf0edb`).
The labels (`tests/e2e/fixtures/company_discovery_benchmark.json`) are literal
registry names of that revision; identifier queries are built from the NIT the
directory holds for each subject, so no NIT is tracked. The test fails if the
installed directory has another revision: relabel, never loosen. It is a
`retained_data("company-directory")` test (see
[CODE_AND_RETAINED_DATA](../CODE_AND_RETAINED_DATA.md)); CI skips it.

Classes and floors: exact NIT (7 subjects × 6 written forms, including literal
name conflicts; precision, recall and top-1 must be 1.0), accents (6), legal-form
tokens (9), ambiguity (5 queries, every labeled company and `ambiguous=true`),
one-edit typos (6, measured on the separate suggestion list; suggestions never
become candidates) and out-of-scope names (3; no candidate may appear).

Measured by the pytest benchmark on Pegasus: micro precision / recall at the
20-candidate limit, then the share of queries whose first result is a labeled
entity (top-1). "Before" is run `repeat-and-discovery-r5` on the unchanged
search code (commit `97e7feb`, a measurement-only baseline that is not part of
this branch); "after" is the final run `repeat-and-discovery-r6`.

| Class | Queries | Labeled candidates | Before: P / R / top-1 | After: P / R / top-1 |
| --- | ---: | ---: | --- | --- |
| Exact NIT, six written forms | 42 | 78 | 1.00 / 0.50 / 0.50 | 1.00 / 1.00 / 1.00 |
| Accents | 6 | 7 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 |
| Legal-form tokens | 9 | 14 | 1.00 / 0.14 / 0.22 | 1.00 / 1.00 / 1.00 |
| Ambiguity | 5 | 24 | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 |
| One-edit typos (suggestions) | 6 | 6 | 0.86 / 1.00 / 1.00 | 0.86 / 1.00 / 1.00 |
| Out of scope (no candidate allowed) | 3 | 0 | 0 returned | 0 returned |

Before the fix, 7 identifier queries were refused as invalid (`DIRECTORY_NIT_INVALID`,
the spaced DV form) and 14 more silently returned nothing (the `NIT` label made them
name searches). The 7 `NIT: <base>` queries also echoed the full NIT back in the
public response's `query` field; after the fix every identifier query is echoed
masked, and the benchmark fails on any echo. The typo class's one extra
suggestion is ALMACENES EXITO INVERSIONES S.A.S. beside the intended ALMACENES
EXITO S.A. for "Almacenes Exitp", a legitimate one-edit hint.

The baseline also missed every query that wrote a legal form unlike the source
("SA" for "S.A.", "Ltda" for "LIMITADA", or a company since converted to
S.A.S.). Fixes, both general and without brand aliases:

- **Legal forms.** A closed list of Colombian legal-form spellings (S.A.S., S.A.,
  LTDA/LIMITADA, S.C.A., S. en C., S. en C.S., E.U., E.S.P., BIC, C.I.) compares
  canonically. A legal form only ranks: it never excludes a candidate, since
  companies change form and sources abbreviate. Names equal apart from their
  legal form are always retrieved with an exact name, ranked after it; a query
  without a legal form keeps the existing exact-name behavior.
- **Identifiers.** `parse_query` accepts an optional `NIT`/`N.I.T.` label and
  spaces around the DV hyphen, matching the private-list importer. A wrong DV is
  still refused, a 10-digit string is still never split into base and DV, and a
  label without a full identifier stays name text.

## Not verified

- No browser run: the 375 px layout, keyboard flow of the new buttons and the
  real download dialog were not exercised; the Mac cannot run the web app.
- No customer-session, LAN or genuine-use acceptance for any part.
- The benchmark covers the 6cat publication only; RUES (1.4 M candidates) is not
  installed on the validation host and was not measured, although it uses the
  same search code. Labels are the author's judgement of intended entities, not
  user studies. Live failure and spelling journeys remain open (R009).
- Older retained directory tests still read `CPDI_COMPANY_DIRECTORY_TEST_ROOT`
  and stay skipped on Pegasus; only the new benchmark uses the marker.

## Validation runs

All runs used the serial 3 GiB / 2 CPU Pegasus runner in the shared checkout.

- `repeat-and-discovery-r6` is the final run, on tested commit `1d1b1b4`. Its
  generated patch is applied as branch commits `6801775` (the same change plus
  ruff formatting) and `40820cb` (the OpenAPI snapshots). Format, OpenAPI
  export, ruff format/lint, boundaries, lock and references passed. The focused Python set
  passed: 231 passed, 21 skipped, 1 deselected. It covers the benchmark,
  catalog-state and socrata directory tests, ops directory tests, repeated-work
  contract/state/API tests, repeated-work tenant isolation, the isolation
  registry, the route-registry contract, OpenAPI compatibility and private-list
  parity. Web passed: TypeScript, contract TypeScript, 83 Node tests and 781
  Vitest tests (1 skipped), plus the production build.
- `repeat-and-discovery-r5`: the benchmark on the unchanged search (baseline
  numbers above). It fails, as expected, on the legal-form, identifier and
  echo floors.
- Earlier iterations: `r1`, `r2` and `r4` found an export body stripped of its
  final CRLF, a duplicated `nosniff` header, an unknown-key router assertion and
  one lint finding, all fixed before `r6`. `r3` stopped at the identifier echo,
  which is now recorded and asserted at the end of the benchmark.

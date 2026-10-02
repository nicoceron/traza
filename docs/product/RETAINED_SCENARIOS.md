# Retained scenario editing and comparison

This implements the bounded retained-scenario part of S24 / R039 / C124. The three
existing formulas remain conditional calculations, not observations of demand or
validated forecasts. Neither a supplied source name nor a locator authenticates
an input. There is no upstream lookup, unit conversion, or new persistence owner.

## Exact retained selection

The case evidence view opens `/scenarios` with tenant, case, work revision and
SHA-256, and scenario evidence ID and SHA-256. Missing, extra, foreign-tenant or
inconsistent selection fields refuse the read. The server reauthorizes the case
and its current lifecycle access for every preview, comparison, save and replay.
Both selected results are recomputed using the existing versioned Decimal formula.
Historical selections can be compared; editing requires the current case head and
normal `case:write` authority. No head fallback replaces a requested revision.

`POST /v1/workflows/{case_id}/scenario-preview` binds the selected baseline and
candidate request to the current actor. `scenario-comparison` instead accepts two
exact retained selectors from that case. Both are private reads carried in bounded
POST bodies, with the ordinary private gateway headers and no-store responses.

## Editing and input provenance

The editor hydrates the exact original decimals, origins, locators, validity,
sensitivity and cost components. Any edit immediately clears the calculated
candidate and comparison. Blank or invalid values are not replaced with zero.
Changing a retained numeric value clears its origin selection, requiring the user
to choose again. The copied reference is explicitly described as a declaration,
not evidence that the changed value is authenticated.

Preview derives `review_input_keys` from every new or changed input value or its
provenance. Saving requires the exact sorted `reviewed_input_keys` acknowledgement;
missing, extra or duplicate acknowledgements refuse before a revision is accepted.
The UI asks the user to review value, origin, reference, scope and validity and to
identify assumptions honestly. This is an explicit human review, not independent
source verification. Its acknowledgement is bound to the normal operation digest.

`POST /v1/workflows/{case_id}/scenario` recomputes the candidate and preview hash,
requires the exact current revision/hash, and appends through `WorkRevision` and
`work_operation`. It replaces only the selected scenario evidence in the new
revision. The previous evidence and reports retain their original bytes and hashes.
The new revision reopens the business outcome as pending and resets check reviews.
Checks referring to the replaced evidence must be resolved first; a different
formula or ambiguous multiple-scenario case cannot silently replace this scenario.

The same-key retry replays the accepted revision before stale-preview checks, but
still verifies current case access, actor and request digest. A lost response uses
the existing exact-work receipt recovery. Transport errors, revoked access and
uncertain writes retain the original marker. A correctable new-command refusal
clears it only after authorized `WORK_OPERATION_NOT_FOUND` absence. Session changes
across hashing or readback cannot initiate or complete an old-session command.

## Comparison semantics and reports

The display names the baseline and candidate revisions and gives candidate minus
baseline only when formula/version, output unit/currency, question, geography,
universe, period and cutoff agree. Paint area basis/eligibility and delivered-cost
unit/delivery basis must also agree. Otherwise it shows both results and concrete
reasons, with no numeric delta. Text equality is declared compatibility, not proof
of real-world equivalence. Sensitivity remains one input at a time, not probability.

Each report continues to pin its own work revision through the existing P18
scenario recomputation. The comparison is an interactive view, not a new report
artifact or a replacement of earlier reports. A pending outcome cannot be reported;
the UI explains that a saved result such as "requires information" is needed.
Scenario tables are named keyboard-focusable horizontal-scroll regions.

## Validation and limits

Real SQLite tests cover exact revisions, current restrictions and cross-tenant
reads, stale revision/preview rejection, provenance acknowledgement, atomic audit
failure, restart and same-key replay. Contract tests cover all three formulas,
Decimal precision, incompatible dimensions and recomputation refusal. Client tests
cover hydrated form roundtrips, exact actor/hash binding, session changes during
hashing, lost response plus role denial, authorized recovery and closed BFF routes.

An isolated actual API/BFF/P05/P03/P18 browser journey uses only disposable records:
retained paint baseline 44, edit to 88, explicit provenance review, blank-field
invalidation, incompatible-question delta refusal, a first dropped TCP reply replayed by Chromium with the same command, a separate
accepted reply replaced with 502 then reload and original GET receipt recovery,
revision 2 versus 3 comparison,
reopened pending outcome, original report still available, and 375px layout with
named focusable tables. A later current lifecycle denial hides the retained
content and save action. Secret-free receipts are retained under
`artifacts/retained-scenario-20261002/browser/`; fixture state and credentials are
removed after verification. This does not establish a genuine customer journey,
source authenticity, or empirical market validity. Household spending remains
outside this feature and retains its existing methodological gate.

Focused validation commands (from repository root):

```sh
uv run pytest packages/cpdi-contracts/tests/test_scenarios.py packages/cpdi-contracts/tests/test_scenario_comparison.py packages/cpdi-app-state/tests/test_scenario_work.py packages/cpdi-app-state/tests/test_workflows.py apps/api/tests/test_scenario_routes.py --basetemp artifacts/tmp-scenario-broader2 -q
uv run pytest packages/cpdi-reports/tests/test_scenario_reports.py --basetemp artifacts/tmp-scenario-report-regression -q
uv run python scripts/check_boundaries.py
uv run python scripts/check_references.py
```

From `apps/web`, `npx vitest run tests/scenario-comparison.test.ts tests/scenarios.test.ts tests/workflow-session.test.ts tests/workflows.test.ts`,
`node --test tests/private-proxy-function.test.mjs`, and `npm run typecheck`.
The complete Vitest suite and production build also pass. These checks do not
change deployment or constitute customer acceptance.

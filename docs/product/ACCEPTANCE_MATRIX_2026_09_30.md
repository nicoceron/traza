# Full product acceptance matrix — September 30, 2026

This audit supersedes the [September 22 matrix](ACCEPTANCE_MATRIX_2026_09_22.md).
It covers **all 116 requirements and all 46 screens** in
[REQUIREMENTS.md](REQUIREMENTS.md), [SCREENS.md](SCREENS.md) and
[FINAL_PRODUCT_PLAN.md](FINAL_PRODUCT_PLAN.md) against the integration branch
`claude/integration-2026-09-30` at `c0e7b1a`, which merges the six September 30
slices: [workspace](IMPLEMENTATION_2026_09_30_WORKSPACE.md),
[operations](IMPLEMENTATION_2026_09_30_OPERATIONS.md),
[private lists](IMPLEMENTATION_2026_09_30_PRIVATE_LISTS.md),
[investigations](IMPLEMENTATION_2026_09_30_INVESTIGATIONS.md),
[documents and KYB](IMPLEMENTATION_2026_09_30_DOCUMENTS_KYB.md) and
[Geo Analytics](IMPLEMENTATION_2026_09_30_GEO.md); cross-cutting integration,
accessibility, CI and security evidence is in the
[integration record](INTEGRATION_2026_09_30.md). The objective remains the entire plan.

**Deployment update (October 2):** see the [current completion record](COMPLETION_2026_10_02.md)
for the LAN cutovers, their immutable identities, passing regression/CI checks,
live public search and the published 2026 Bogotá population layer. The latest
live snapshot is `sha-cce39fa1925dbe90b34f6637df71403c2465974d`; the identical
40-request LAN load gate and actual 375 px drawer/geo layout checks now pass.
The September 30
integration and first October 2 wave are historical baselines. Rows are not upgraded
to fully cluster-verified merely because their code is deployed. The original
status counts below remain the September 30 checkpoint; dated evidence updates
within individual rows retain explicit unclosed conditions.

## Status counts

| Section | Rows | Verified (local) | Deployed and verified on the LAN cluster | Partial | Missing (not started) | External gate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| R001–R080 | 80 | 14 | 0 | 59 | 0 | 7 |
| C101–C136 | 36 | 19 | 0 | 15 | 1 | 1 |
| S01–S46 | 46 | 4 | 0 | 40 | 0 | 2 |
| **Total** | **162** | **37** | **0** | **114** | **1** | **10** |

Changes since September 22 (24 Verified, 117 Partial, 11 Missing, 10 External gate):

- Missing → Verified: R025, R028, R030, S17.
- Missing → Partial: R022, R026, S16, S18, S40; S36 (correction: `/integrations`
  has existed since the [September 22 review checkpoint](IMPLEMENTATION_2026_09_22_REVIEW_INTEGRATIONS.md)).
- Partial → Verified: R027, R041, R043, R046, R069, C125, C134, S25, S26.
- No row was downgraded from Verified. Rows where this audit records a lower
  status than the source record claims:
  - S16 and S18 (record: verified locally);
  - R026 (record: verified for the link path);
  - R045 and R048 (record: verified for the upload path only);
  - R065, R070, R072 and C123 (record: verified for geo layers; the rows are
    registry-wide).

## Cross-cutting gaps

These gaps come from the dated records. They cap many rows at Partial:

- **Production identity/SSO.** No customer identity provider is configured.
  The OIDC code has only isolated signed-provider tests. September 22 browser
  checks inspected public entry points only. September 30 browser runs used
  local principals against local TLS APIs.
- **Deployment.** The October 2 LAN pilot runs snapshot `sha-cce39fa1…` with
  ClamAV, the local document store, sixteen geo layers and the document,
  investigation, draft-expiry and scheduled-watch sensors running. Webhook
  delivery stays stopped until an HTTPS receiver exists, and the counterparty
  portal stays unconfigured on the HTTP-only LAN. Pegasus, the single host for
  the data plane, has no battery: a mains interruption took it down on
  October 1.
- **Backups and recovery.** Off-host backup/restore is unaccepted (R077).
  Purged document bytes may survive in object-store versions or backups.
  Tenant document removal and [private-list entry removal](PRIVATE_LIST_ENTRY_RETENTION.md)
  are bounded paths; broader evidence and backup deletion remain open.
- **Accessibility.** Automated axe sweeps only (`/geo`, plus the integration
  sweep recorded in the [integration record](INTEGRATION_2026_09_30.md#accessibility-and-responsive-sweep)). Human WCAG 2.2 AA
  task review has not been done.
- **Real-customer acceptance.** There are no genuine customer quotations,
  opportunity cases, counterparty submissions, private lists, identity decisions,
  positive screening findings or feedback. The C136 usefulness study is not
  started.
- **Cost.** Usage is metered in units only: no price policy and no measured
  provider/model cost. Interactive single-case screening is now metered; pricing and measured provider cost remain unaccepted.
- **Delivery channels.** CPDI sends no e-mail. No webhook receiver is configured.
- **Regression baseline.** Records report three
  `tests/e2e/test_source_foundation_semantic_contracts.py` failures (retained data
  symlinked outside worktrees) and one `ops` oracle-pilot memory failure. All four
  are pre-existing. Commit `288b85c` says hosted CI on `main` has failed since
  September 22. Those historical failures were repaired. The October 2 full local and hosted CI runs pass; see the completion record for retained-data boundaries and exact counts.

## Status meanings

- **Verified**: the stated, bounded behavior has matching implementation,
  committed tests and a local acceptance run (retained receipt or a dated
  record's local run). This means *verified locally*. It does not imply
  deployment, customer-session acceptance, every source, or commercial launch
  approval. A row verified on the LAN cluster would say so in its evidence;
  none did at the September 30 checkpoint; later bounded LAN checks are dated
  explicitly and do not close each row's remaining conditions.
- **Partial**: some relevant implementation/evidence exists, but at least one
  explicit acceptance condition is absent, indirect, historical only, or untested.
- **Missing**: no executable product workflow satisfying the requirement was
  found (not started). An internal primitive or disabled tab is not the missing
  customer workflow.
- **External gate**: enabling the promised capability also needs source access,
  rights, source/statistical validation, authorized participants, or an operational
  acceptance decision. The engineering still required is stated explicitly.

Tests establish only their tested properties. Isolated fixtures do not
establish a genuine positive screening match, real source availability, customer
usefulness, an OIDC provider deployment, or delivered notifications.

## Audit checks performed

- Every `test_*` name cited in the eleven implementation records exists at
  `c0e7b1a`. Cited test files, Vitest names and web test files exist.
  Parametrized counts match the records. The geo suites have grown since their
  record: 13 and 9 tests against 12 and 6 recorded.
- The 26 focused Python test files of the six September 30 slices were re-run
  at `c0e7b1a`: 170 passed, 1 skipped. The skip is the operator-run real-clamd
  test. Web suites, the full Python regression and `ops/tests` were not re-run;
  their counts come from the records.
- Evidence gaps found:
  - `RecentWork.tsx`, the September 22 evidence for R003, was removed by the
    workspace slice.
  - The ignored receipts behind A, B, L, W and Y are absent from the integration
    worktree. They exist only in the original local checkout.
  - The September 30 local browser runs deleted their scratch state and kept no
    receipt files. Their evidence is the dated record plus re-runnable tests.
  - The geo record's acquisition table points to a final section that does not
    exist yet. It defers cluster refresh receipts to a release record that does
    not exist.

## Evidence index

References point to inspected code/tests or retained acceptance records. Local
receipts are ignored operational artifacts. They contain no credentials and must
not be promoted into customer production records or committed datasets.

| Ref | Evidence and precise scope |
| --- | --- |
| A | [September 11 record](IMPLEMENTATION_2026_09_11.md), [buyer contract](BUYER_DISCOVERY_CONTRACT.md), `artifacts/product-final-20260911/live-flow-receipt.json`: real bounded SECOP contract snapshot, save/replay/readback/reconciliation, conflicting retry denial; no cluster deployment. |
| B | [September 12 record](IMPLEMENTATION_2026_09_12.md), `artifacts/workflow-live/receipt.json`: real source shortlist, revisions 1–3, retained HTML/PDF/input/evidence artifacts and hashes, private no-store; receipt says `cluster_deployed:false`. |
| C | [P01 work contracts](../../packages/cpdi-contracts/src/cpdi_contracts/workflows.py), [P05 repository](../../packages/cpdi-app-state/src/cpdi_app_state/workflows.py), [work tests](../../packages/cpdi-app-state/tests/test_workflows.py), [API journey tests](../../tests/e2e/test_workflow_routes.py): owned cases, independent state dimensions, quote bases, transitions, revisions, tasks, leases and tenant checks. |
| D | [Workflow UI](../../apps/web/src/components/WorkflowWorkspace.tsx), [editor](../../apps/web/src/components/WorkflowEditor.tsx), [client](../../apps/web/src/workflows.ts), [client tests](../../apps/web/tests/workflows.test.ts): private library, editor, history, optimistic versions, operation recovery, hash-checked reports. |
| E | [Discovery runtime](../../ops/runtime/company_directory.py), [discovery UI](../../apps/web/src/components/CompanyDiscovery.tsx), [discovery tests](../../ops/tests/test_company_directory.py), [search-policy tests](../../apps/web/tests/company-search-policy.test.ts): bounded name/NIT candidates and explicit selection, not canonical identity adjudication. |
| F | [Organization runtime](../../ops/runtime/organization_reads.py), [organization UI](../../apps/web/src/components/OrganizationWorkbench.tsx), [source screening](../../packages/cpdi-source-web/src/cpdi_source_web/organization_screening.py), [screening tests](../../tests/e2e/test_multisource_organization_screening.py): source-local OFAC/UN checks and limits; historical no-name-candidate outcomes only, not positive-match review. |
| G | [Opportunity runtime](../../ops/runtime/opportunity_reads.py), [customer screen](../../apps/web/src/screens/CustomersScreen.tsx), [buyer inspector](../../apps/web/src/components/BuyerEvidence.tsx), [opportunity tests](../../tests/e2e/test_opportunity_reads.py), [frontend tests](../../apps/web/tests/opportunities.test.ts): three independently bounded stages, literal matching, query binding and evidence capture. |
| H | [Survey runtime](../../ops/runtime/survey_reads.py), [brief runtime](../../ops/runtime/survey_briefs.py), [brief UI](../../apps/web/src/components/SurveyMarketBrief.tsx), [survey tests](../../ops/tests/test_survey_reads.py), [household aggregate tests](../../tests/e2e/test_household_indicators.py): reviewed published cells, distinct denominators and source releases. |
| I | [Decision runtime](../../ops/runtime/decision_reads.py), [territory comparison](../../apps/web/src/components/DecisionTerritoryComparison.tsx), [mission UI](../../apps/web/src/components/DecisionMissionWorkbench.tsx), [runtime tests](../../tests/e2e/test_decision_read_runtime.py): approved bounded recipes and comparisons, not all market questions. |
| J | [P18 workflow reports](../../packages/cpdi-reports/src/cpdi_reports/workflows.py), [renderer](../../packages/cpdi-reports/src/cpdi_reports/renderer.py), [renderer tests](../../packages/cpdi-reports/tests/test_renderers.py), [claim tests](../../packages/cpdi-reports/tests/test_templates_and_claims.py): pinned templates, fetch-free rendering, immutable input, artifact verification and authorized download. |
| K | [Identity routes](../../apps/api/src/cpdi_api/identity_routes.py), [identity state](../../packages/cpdi-app-state/src/cpdi_app_state/identity.py), [identity API tests](../../apps/api/tests/test_identity_routes.py), [team UI](../../apps/web/src/components/MembershipSettings.tsx): customer identity/invitation/membership/session code; isolated signed OIDC-provider tests. **No actual customer provider or authenticated browser acceptance.** |
| L | [Repeated-work state](../../packages/cpdi-app-state/src/cpdi_app_state/repeated_work.py), [API execution](../../apps/api/src/cpdi_api/repeated_work_execution.py), [P21 execution](../../apps/dagster/src/cpdi_orchestration/repeated_work.py), [tests](../../packages/cpdi-app-state/tests/test_repeated_work.py), `artifacts/workflow-live/repeated-work-20260922.json`: portfolios, batches, manual watches and usage at `9f3799c`; one real two-row batch (duplicate shares revision 4, one usage entry). Unattended scheduling, real positive change and customer delivery unaccepted. |
| M | [Scenario contracts](../../packages/cpdi-contracts/src/cpdi_contracts/scenarios.py), [scenario UI](../../apps/web/src/components/ScenarioWorkspace.tsx), [report appendix](../../packages/cpdi-reports/src/cpdi_reports/scenarios.py), [contract tests](../../packages/cpdi-contracts/tests/test_scenarios.py), [browser contract tests](../../apps/web/tests/scenarios.test.ts): three formulas, retained scenario cases and recomputed reports in isolated tests. No genuine customer scenario journey. |
| N | [Source semantics](../../ops/runtime/source_semantics.py), [coverage runtime](../../ops/runtime/ontology_coverage.py), [source workbench](../../apps/web/src/components/SourceResourceWorkbench.tsx), [join tests](../../tests/e2e/test_source_foundation_join_validation.py), [semantic tests](../../tests/e2e/test_source_foundation_semantic_contracts.py): scoped registries, review receipts and coverage distinctions. |
| O | [P05 state](../../packages/cpdi-app-state/src/cpdi_app_state/state.py), [policy](../../packages/cpdi-app-state/src/cpdi_app_state/policy.py), [API security](../../apps/api/src/cpdi_api/security.py), [private BFF](../../api/cpdi-private.js), [proxy tests](../../apps/web/tests/private-proxy-function.test.mjs): authorization, audit, quarantine and session integration. |
| P | [Agent guardrails](../../packages/cpdi-agent/src/cpdi_agent/guardrails.py), [agent tests](../../packages/cpdi-agent/tests/test_guardrails.py), [query policy](../../packages/cpdi-query/src/cpdi_query/policy.py), [older investigation tools](../../apps/web/src/components/InvestigationWorkbench.tsx): bounded tool/query primitives; the browser-memory tools remain and are labelled temporary. Durable investigations are IN. |
| Q | [Load acceptance](../../ops/runtime/load_acceptance.py), [recovery drill](../../ops/runtime/recovery_drill.py), [load tests](../../ops/tests/test_load_acceptance.py), [recovery tests](../../ops/tests/test_recovery_drill.py), [delivery gates](DELIVERY.md): procedures and proposed targets, not live load/off-host recovery/customer UAT. |
| R | [Router](../../apps/web/src/router.tsx), [home](../../apps/web/src/screens/HomeScreen.tsx), [home work](../../apps/web/src/components/HomeWork.tsx), [command UI](../../apps/web/src/components/WorkspaceCommand.tsx), [inspector](../../apps/web/src/components/EvidenceInspector.tsx): actual product entry points. Proposed `/w/:w/...` paths are not implemented merely because equivalent widgets exist. |
| S | [P07 cleanup tests](../../packages/cpdi-ingest/tests/test_scratch_cleanup.py), [terminal recovery tests](../../tests/e2e/test_source_foundation_terminal_recovery.py), [source recovery tests](../../tests/e2e/test_source_foundation_recovery_current.py): bounded cleanup/reconciliation paths, not deletion of retained private evidence. |
| T | [API current contract](../../apps/api/openapi-current.json), [consumer current contract](../../apps/web-contract/openapi-current.json), [contract tests](../../apps/api/tests/test_contract.py), [frozen compatibility tests](../../apps/web-contract/tests/test_openapi_compatibility.py): each September 30 slice reports byte-identical regenerated snapshots, unchanged frozen R1 and additive migrations `p05_0020`–`p05_0027`. Rollback is untested. |
| U | [Policy contract](REVIEW_POLICY_CONTRACT.md), [policy tests](../../packages/cpdi-app-state/tests/test_policies.py), [policy regressions](../../packages/cpdi-app-state/tests/test_policy_review_regressions.py), [source-selection tests](../../tests/e2e/test_policy_source_selection.py), [policy client tests](../../apps/web/tests/policies.test.ts): immutable draft/publish/history, case binding, source/freshness enforcement and four-eyes review in isolation. |
| V | [Lifecycle contract](LIFECYCLE_AND_REPORT_SHARING.md), [state tests](../../packages/cpdi-app-state/tests/test_lifecycle.py), [share security tests](../../apps/api/tests/test_lifecycle_security_review.py): holds, restriction, expiry, offboarding, scoped report capability and post-read revocation. |
| W | [Scheduling contract](SCHEDULED_WORK.md), [policy/lifecycle checkpoint](IMPLEMENTATION_2026_09_22_POLICY_LIFECYCLE.md), `artifacts/workflow-live/policy-scheduled-20260922.json`: one real local sensor evaluation and job; no continuous daemon or cluster activation. |
| X | [Identity adjudication contract](IDENTITY_ADJUDICATION_CONTRACT.md), [state tests](../../packages/cpdi-app-state/tests/test_identity_mappings.py), [API journeys](../../apps/api/tests/test_identity_mapping_routes.py), [client tests](../../apps/web/tests/identity-mappings.test.ts): versioned accept/reject/dispute mappings, conflicts and re-review in isolation. |
| Y | [Review and integration checkpoint](IMPLEMENTATION_2026_09_22_REVIEW_INTEGRATIONS.md), [service accounts](SERVICE_ACCOUNTS.md), [customer webhooks](CUSTOMER_WEBHOOKS.md), [feedback](PRODUCT_FEEDBACK.md), [review queue](REVIEW_QUEUE.md), [integrations screen](../../apps/web/src/screens/IntegrationsScreen.tsx), `artifacts/workflow-live/review-integrations-20260922.json`: bounded implementation with local receipts. |
| Z | September 9 delivery (`PRODUCT_DELIVERY_2026_09_09.md`, removed; see git history), release `sha-158052c`: historical live public-BFF company discovery, organization-only OFAC/UN checks, twelve ECV/ENTIC brief cells and five decision recipes. Private-case persistence was explicitly not checked. Later cluster checks and their limits are in the [October 2 completion record](COMPLETION_2026_10_02.md). |
| WS | [Workspace record](IMPLEMENTATION_2026_09_30_WORKSPACE.md): [typed search](../../apps/api/src/cpdi_api/workspace_search.py), [drafts and library](../../packages/cpdi-app-state/src/cpdi_app_state/workspace.py), [library UI](../../apps/web/src/components/CaseLibrary.tsx), [S45](../../apps/web/src/screens/OpportunityScreen.tsx), [S46](../../apps/web/src/screens/ShortlistScreen.tsx); [draft/library tests](../../packages/cpdi-app-state/tests/test_workspace_drafts.py), [route tests](../../apps/api/tests/test_workspace_routes.py), [expiry orchestration tests](../../apps/dagster/tests/test_draft_expiry_orchestration.py), [comparison tests](../../apps/web/tests/shortlist-comparison.test.ts). Local browser run at 1440/375 px with a retained directory case. |
| OP | [Operations record](IMPLEMENTATION_2026_09_30_OPERATIONS.md): [usage](../../packages/cpdi-app-state/src/cpdi_app_state/usage.py), [source operations index](../../ops/runtime/source_operations.py), [usage screen](../../apps/web/src/components/UsageWorkspace.tsx), [support](../../apps/web/src/components/SupportWorkspace.tsx), [studio](../../apps/web/src/components/SourceOperationsWorkspace.tsx), [meaning review](../../apps/web/src/components/MeaningReviewWorkspace.tsx); [usage tests](../../packages/cpdi-app-state/tests/test_usage.py), [support tests](../../packages/cpdi-app-state/tests/test_support.py), [operations state tests](../../packages/cpdi-app-state/tests/test_source_operations.py), [route tests](../../apps/api/tests/test_operations_routes.py), [index tests](../../ops/tests/test_source_operations_index.py). Local browser run over empty P05 state. |
| PL | [Private lists record](IMPLEMENTATION_2026_09_30_PRIVATE_LISTS.md): [contracts](../../packages/cpdi-contracts/src/cpdi_contracts/private_lists.py), [repository](../../packages/cpdi-app-state/src/cpdi_app_state/private_lists.py), [screen](../../apps/web/src/screens/PrivateListsScreen.tsx); [state tests](../../packages/cpdi-app-state/tests/test_private_lists.py), [contract tests](../../packages/cpdi-contracts/tests/test_private_list_contract.py), [API tests](../../apps/api/tests/test_private_list_routes.py), [parity tests](../../tests/e2e/test_private_list_parity.py), [client tests](../../apps/web/tests/private-lists.test.ts). Local browser run with isolated test list text. |
| IN | [Investigations record](IMPLEMENTATION_2026_09_30_INVESTIGATIONS.md): [contracts](../../packages/cpdi-contracts/src/cpdi_contracts/investigations.py), [P05](../../packages/cpdi-app-state/src/cpdi_app_state/investigations.py), [screen](../../apps/web/src/screens/InvestigationScreen.tsx); [contract tests](../../packages/cpdi-contracts/tests/test_investigation_contract.py), [state tests](../../packages/cpdi-app-state/tests/test_investigations.py), [route tests](../../apps/api/tests/test_investigation_routes.py), [P21 tests](../../apps/dagster/tests/test_investigation_orchestration.py), [client tests](../../apps/web/tests/investigations.test.ts). Local runs against live official sources, including a `SIGKILL` restart. |
| DK | [Documents/KYB record](IMPLEMENTATION_2026_09_30_DOCUMENTS_KYB.md): [document](../../packages/cpdi-contracts/src/cpdi_contracts/documents.py), [KYB](../../packages/cpdi-contracts/src/cpdi_contracts/kyb.py) and [ownership](../../packages/cpdi-contracts/src/cpdi_contracts/ownership.py) contracts, [case tabs](../../apps/web/src/components/CaseDocumentsWorkspace.tsx), [templates](../../apps/web/src/components/KybTemplateWorkspace.tsx), [portal](../../apps/web/src/components/CounterpartyPortal.tsx); [contract tests](../../packages/cpdi-contracts/tests/test_documents_kyb_contracts.py), [document state tests](../../packages/cpdi-app-state/tests/test_documents.py), [KYB state tests](../../packages/cpdi-app-state/tests/test_kyb.py), [document routes](../../apps/api/tests/test_document_routes.py), [KYB routes](../../apps/api/tests/test_kyb_routes.py), [scanning](../../apps/api/tests/test_document_scanning.py), [runbook](../../ops/runbooks/DOCUMENT_SCANNING.md). Local browser run with a real local ClamAV daemon. |
| GE | [Geo record](IMPLEMENTATION_2026_09_30_GEO.md), [Geo Analytics](../GEO_ANALYTICS.md): [layer specs](../../packages/cpdi-geography/src/cpdi_geography/city_layers.py), [screen](../../apps/web/src/screens/GeoScreen.tsx); [spec/publication tests](../../packages/cpdi-geography/tests/test_city_layers.py), [P06 tests](../../packages/cpdi-lakehouse/tests/test_geo_layers.py), [route tests](../../apps/api/tests/test_geo_routes.py), [acquisition tests](../../ops/tests/test_geo_city.py). Real-data acquisition, derivation and serving measurements on the Mac; record final. |

## Requirements R001–R080

| ID | Status | Evidence / actual boundary | Required next proof or implementation |
| --- | --- | --- | --- |
| R001 | Partial | C/O deny other-tenant work. WS, PL, IN, DK and OP add cross-tenant denial tests for drafts, lists, investigations, documents/KYB and usage/support. October 2 bounded middleware audit at `ec113bb`: 275 protected operations reject missing, invalid and normally revoked credentials (825 requests). Real isolated browser revocation now clears every private Home section; late old-credential rejection cannot clear a newer session. | One all-route isolation audit across two real test tenants, including revoked membership/session, every export and operation ID. |
| R002 | Partial | K OIDC/invitation/session code with isolated signed-provider tests; Sep 30 runs used local principals. | Configure an actual provider; complete invitation, expiry, sign-in, role assignment, revocation and browser renewal. |
| R003 | Partial | WS Home has independent attention, task, decision, draft, snapshot-filtered change and recent-case sections; [persisted investigations](HOME_INVESTIGATIONS.md) adds five creation-ordered saved investigations per page with latest run, current-authorized deep links and exact run/plan binding. Actual isolated API/P05/BFF keyboard resume/reload, revocation, second-tenant and 375 px proof. Empty cases no longer hide other work. R5 live mobile drawer pointer/keyboard navigation passes. | [Four-owner unfinished-work feed](UNFINISHED_WORK.md) now covers persisted investigations, batches, scheduled occurrences and bound case reports with SQL access/filtering, stable cursors and exact destinations; isolated real API/BFF proof. Customer-session first-run/returning acceptance remains. |
| R004 | Partial | WS typed groups (companies, territories, supported questions, cases, sources) with fixed limits, per-group deadlines and honest unavailable states; public route never reads cases; route/web tests and local run. | Live public source groups now verified; customer-session acceptance remains; no cross-group ranking or document-text search. |
| R005 | Partial | WS server-side drafts (`p05_0025`) with versions, conflict display, restore/discard and no private text in browser storage; IN opaque investigation/run deep links survive reload. October 2 [repeated outputs and discovery](REPEATED_WORK_OUTPUTS_AND_DISCOVERY.md): the `/screening` and `/suppliers` candidate is carried as its executed query plus opaque identifier in closed URL params and resolves only inside that query's validated result, never by name; in-memory router reload/back/forward and closed-schema tests passed on Pegasus (`repeat-and-discovery-r6`). | Real customer session expiry/renewal and network-reconnect runs; a browser reload/back/share journey for the discovery selection (not run); the `/suppliers` comparison shortlist is still page state. |
| R006 | Partial | Sep 30 screens use Spanish labels and "Sin dato"/"Sin cotización" for missing values; M still exposes technical formula/unit identifiers. | Locale audit across dates/COP/scales/unknowns on every screen. |
| R007 | Verified | B/C prove owned scope/status, atomic save, restart/readback and immutable historical versions. | Re-run migration/restart on the integrated build through `p05_0027`. |
| R008 | Partial | C/O plus U/V/X immutable histories; Sep 30 adds audited drafts, list exports, document/KYB receipts, budget revisions and capability/meaning decisions. | One coverage check that every material action (role, export/share, policy, identity, document lifecycle) emits an attributable immutable event. |
| R009 | Partial | E ranked name/NIT lookup; A/B genuine selections; Z live discovery on the cluster (historical). October 2 [repeated outputs and discovery](REPEATED_WORK_OUTPUTS_AND_DISCOVERY.md): a labeled 71-query benchmark ran on Pegasus over the accepted 6cat revision `a4d5ccb2…` with literal registry names and directory-resolved NITs. Measured micro precision / recall at 20 moved from 1.00/0.50 to 1.00/1.00 for six NIT forms and from 1.00/0.14 to 1.00/1.00 for legal-form tokens. Accents and ambiguity stayed at 1.00/1.00, one-edit typos at 0.86/1.00 on suggestions, and out-of-scope names returned 0. General legal-form canonicalization and NIT-label parsing fixed the gaps, and labelled identifiers are no longer echoed unmasked (r5 baseline, r6 final). | RUES coverage of the benchmark (not installed on the validation host); genuine failure and spelling journeys under customer auth. |
| R010 | Partial | X versioned tenant-private accept/reject/dispute mappings, conflicts and re-review in isolation. | Browser adjudication and source-change journeys; authorized customer decisions. |
| R011 | Verified | A/B/E retain candidate source identity/revision and NIT/DV disposition; PL reuses the same check-digit disposition. No RUT verification asserted. | Integrated selected-ID handoff/reload check; namespaces for each new pack. |
| R012 | Partial | L private portfolios at `9f3799c` with a retained local portfolio/batch receipt. | Browser add/remove/tag/assign with restart and tenant isolation acceptance. |
| R013 | Partial | E/F company views show coverage and gaps; A directory-only acceptance. [Company procurement join](COMPANY_PROCUREMENT_JOIN.md) (Oct 2) adds directory-only, procurement-covered and ambiguous candidate overviews, and promoted financially covered, procurement-only, identity-only and unverified states. Each section states the exact missing evidence and one supported next action: consult or retry, change cohort, screen lists, start a review, reopen the exact-observation review, or request documents in its Solicitudes tab. No zero financials. Focused Pegasus Vitest model and render checks passed. | Browser, 375 px and keyboard runs of the new tabs; customer-session reopen and document-request journey; genuine customer acceptance. |
| R014 | External gate | N finance semantics; no accepted filing comparison. | Approved filing/currency/scale/restatement/period contracts and two genuine comparable filings. |
| R015 | External gate | G source-native procurement; N scoped join tests. Built Oct 2 ([COMPANY_PROCUREMENT_JOIN.md](COMPANY_PROCUREMENT_JOIN.md)): `secop2-company-provider-bridge/1` binds the exact join to the accepted directory candidate. It carries a revision- and schema-stable partition proof, a half-open signature cohort, and matched, unmatched and unresolved counts by reason. It also records cardinality and a registered-value total that is cross-checked and never called revenue; the Company 360 graph receipt now counts its unmatched rows. Focused Pegasus pytest passed with synthetic responses, including a retained source-foundation field-pin check. | A live SECOP II read; steward approval of the join contract; browser acceptance. Not deployed. |
| R016 | Partial | [Company relationship workspace](COMPANY_RELATIONSHIP_SELECTION.md) has isolated keyboard/browser acceptance. [Private assertions](PRIVATE_RELATIONSHIP_ASSERTIONS.md) add exact same-case document/directory bindings, independent review, immutable history and current-support withholding; bounded Pegasus state/API/client/type/build checks passed. The [directory-bound procurement join](COMPANY_PROCUREMENT_JOIN.md) gives each cohort contract a classification, source row and dates, and keeps ambiguous codes unresolved. | Private assertion actual-browser acceptance, public P15 promotion (the join is a read, not a graph promotion) and genuine source/customer journey remain. |
| R017 | Partial | U policy author/test/publish/history in isolation; PL lets a published policy select a private list. | Browser draft/recovery/publication/application and reviewer journeys; customer applicability approval. |
| R018 | Partial | F/C separate check states; PL keeps candidate, version-scoped no-match, unavailable and stale apart (`test_list_outcomes_are_never_a_clearance`); Z historical no-candidate checks. | Genuine positive/ambiguous public-source review plus outage/stale journeys through UI and report. |
| R019 | Verified | B/F retain source-specific list revisions, times, scope and interpretation; J reports preserve evidence; PL evidence carries list version, manifest and entry hashes. | Each additional source needs its own provenance validation; hash is integrity, not publisher authentication. |
| R020 | Partial | C scoped disposition and reopening; PL dispositions survive only unchanged list versions. | Supervisor escalation/reassignment queue and a genuine reviewed finding. |
| R021 | Partial | F reuse, C replay, L retry; OP counts reuse/retry/partial attempts without double billing; interactive screening now uses durable billed-once admission and same-key recovery. | Live subject/policy/revision/freshness acceptance for stale/partial sources; measured customer runs. |
| R022 | Partial | PL purpose-bound lists, safe import and versioned matching; watch/batch refresh now executes exact policy-selected private checks with atomic work/usage/receipt finalization and conservative completeness guards. | October 2 bounded entry purge now passes isolated state/API/BFF/browser/recovery checks ([record](PRIVATE_LIST_ENTRY_RETENTION.md)); live purge acceptance, backup/WAL/media copies, genuine customer list and deployed recurring recheck acceptance remain open. |
| R023 | External gate | F supports narrow OFAC/UN only. | Permitted PEP/judicial/disciplinary/fiscal/media access, adapters and matching acceptance per source. |
| R024 | Partial | C/U separate identity, finding, review and disposition; PL keeps match method, identifier conflict and policy requirement apart; no scoring. October 2 [decision lifecycle](DECISION_LIFECYCLE.md): a published policy selects one of two closed, versioned priority rules; the queue ranks each case by its pinned rule before paging (newest revision, then case ID), returns rule and tier per item and the page ordering, and P05/browser re-derive both. Isolated Pegasus source tests only (`decision-lifecycle-r*`). | Usability proof of the ordering; real-browser policy-to-queue journey. Source tests are not browser or live acceptance. |
| R025 | Verified | DK versioned templates with closed conditions and purpose/retention/attestation notices; requests freeze resolved requirements to the template hash; local draft → preview → publish → frozen request. An update is a new request on a later revision. | Customer-authored templates and legal review of notices (external); customer-session acceptance. |
| R026 | Partial | DK capability links: expiry ≤30 days, revocation, uniform failure, issued/opened/submitted/revoked receipts, replay-safe submission; tests and local run. | Delivery is not built: the analyst copies the link ("Envío por correo no configurado"). Build a delivery channel with receipts; real counterparty. |
| R027 | Verified | DK provenance types exclude official records; accepted and corroborated review leaves provenance unchanged; local run had a separate reviewer accept and corroborate a span-bound value. | Genuine customer reviewer use. |
| R028 | Verified | DK streaming intake (type/extension/magic agreement, 10 MiB cap), clamd quarantine, isolated PDF extraction with exact page spans, manual transcription, tenant isolation; real-clamd EICAR test reported passing locally (operator-run). | Production clamd (manifest not applied), object-store purge permission, P21 sensor enablement, R031 privacy review. |
| R029 | Verified | B/C tasks reject unreceipted closure; DK request issuance adds a linked task that closes only with the submission receipt (local run). | Customer-session acceptance. |
| R030 | Verified | DK ownership declarations: per-basis totals ≤100 %, undeclared remainder, incomplete chains, cycle rejection, `declared_not_registry_verified`, independent review; local 70/30 declaration. | Genuine declarations; natural-person data waits for the R031 review. |
| R031 | External gate | No general natural-person product; PL rejects natural-person identifiers; DK defers natural-person handling. | Approved purpose/legal basis/retention for any sensitive flow; rights handling. |
| R032 | Partial | V holds/restriction/offboarding; DK physically deletes tenant document bytes and private text, refuses under holds, keeps receipts; [private-list entry removal](PRIVATE_LIST_ENTRY_RETENTION.md) adds exact retired/expired list payload/key removal and minimal immutable receipts. [Submitted-document retention](SUBMITTED_DOCUMENT_RETENTION.md) adds exact expired/restricted KYB file and all-version private text removal, leased physical completion, lost-response recovery and a pinned restore inventory. | Deletion for reports, indexes, caches and backups; genuine customer retention acceptance. |
| R033 | Partial | H/I explicit territory selection; GE city layers; [SDP2026 urban UPZ population](../geo/SDP_UPZ_POPULATION_2026.md); [retained city/department briefs](RETAINED_GEO_BRIEFS.md) bind exact selections, period/filter and source bytes through normal cases. October 2 [market answerability](MARKET_QUESTION_ANSWERABILITY.md): investigation plans take an explicit population, buyer channel and buyer industry and pin a channel × evidence-class answer. Steps that the channel cannot answer become explicit `channel_incompatible` subquestions. Pegasus source tests only. October 2 [DANE profile packs](DANE_PROFILE_BRIEFS.md) bind explicit department/municipality, group, field, period and dimension choices to the retained projection; real P14→API→P05 saves pass on Pegasus (source only). | Browser journey of the planner answer and the DANE pack; live retained-brief/customer acceptance; per-pack required geography/period inputs beyond the existing territory rules. |
| R034 | Partial | H/I compare only approved compatible dimensions. [DANE profile packs](DANE_PROFILE_BRIEFS.md): one P01 A-minus-B owner with exact decimals over the real GDP, activity, population, CENU, poverty, municipal value-added and city IPC projections; capital/national context never differenced; parent-share and CENU-basis refusals; Pegasus pair-matrix tests pass. | Survey incompatibility rules; accepted reports and customer review of the DANE matrix. |
| R035 | Partial | I retained projections; Z five recipes live on the cluster (historical); GE census labelled 2018. City and department adapters retain exact reviewed grains/units and render normal HTML/PDF in isolation. The [DANE profile adapter](DANE_PROFILE_BRIEFS.md) retains all thirteen reviewed projections with exact definition/extension hashes, units, periods and missingness; its HTML report section and selected-field group pass on Pegasus. | Exact current release/cell/grain for remaining advertised metrics; live saved-brief report acceptance; DANE pack PDF (native libraries missing on Pegasus); original DANE workbooks are not retained. |
| R036 | Partial | H reviewed cells; Z twelve brief cells live on the cluster (historical). | Per-topic question/cohort acceptance with locators, denominators and uncertainty. |
| R037 | Partial | H/I pack labels keep agriculture/tourism/procurement distinctions. | Real sector pack journeys and exports for each stated distinction. |
| R038 | Partial | H/I/M label limits; GE labels census year, units and method notes and keeps schematic heights out of statistics. DANE packs carry six mandatory limitations, per-group warnings, recorded provenance and the absent-workbook limit into preview, saved case and HTML report (Pegasus tests). | Inspect every claim/export on the integrated build. |
| R039 | Partial | M formulas and one-input sensitivity; October 2 isolated API/BFF/browser verified 44-litre calculation, 88/22 sensitivity, input invalidation, lost-save recovery and exact report/PDF after restart ([record](COMPLETION_2026_10_02.md)). [Retained editing/comparison](RETAINED_SCENARIOS.md) adds exact revisions and explicit changed-input provenance review with recovery. | Genuine customer scenario/input validity acceptance; remaining templates need browser journeys. |
| R040 | External gate | H rejects microdata promotion; household estimation disabled. | Microdata rights, weights/design/privacy/uncertainty; forecast backtesting. |
| R041 | Verified | IN closed six-capability registry; topic rules only propose capabilities; parameters come only from validated scope; unsupported parts kept with reasons; hash-sealed approved plan; live local previews. | Keyword rules miss some phrasings (fail closed); widen only by reviewed rules. |
| R042 | Partial | IN per-step/whole-run limits; OP fail-closed pre-run quotas; batch preparation now requires a bound admission preview before confirmation. | Measured provider/model cost and pause-on-budget; integrated customer acceptance. |
| R043 | Verified | IN leased per-step runs: local `SIGKILL` kept the completed step, reclaimed the expired lease as attempt 2 and did not re-run step 1; cancel/resume; progress from persisted rows. Batch leases (L) have isolated tests only. | Daemon-driven runs (sensor ships stopped) and a real batch worker-crash run on the target environment. |
| R044 | Partial | IN/GE shared selection; [company relationships](COMPANY_RELATIONSHIP_SELECTION.md) now synchronize table/graph/timeline/inspector with filter/company invalidation and current receipts; isolated browser passed. | Human keyboard/screen-reader task review and real customer/source journey. |
| R045 | Partial | P/J guards; DK renders uploaded text inert and keeps tenant documents from agent tools; IN never passes question text to tools. | Adversarial document/metadata injection suite for investigation and source paths. |
| R046 | Verified | IN server and browser claim verification remove unsupported numbers/entities/dates/relations and mark subquestions *sin respuesta*; conclusion always `human_review_required`; live summaries: 17 verified, 0 removed. | Claims are templated; verification proves exact support, not source truth. |
| R047 | Partial | A/C private specs and M assumptions stay in tenant work; DK documents are tenant-scoped but do not feed analysis. | Secure file/CRM inputs into approved analysis with tenant cache isolation. |
| R048 | Partial | A/S cleanup; DK removes upload/processing scratch on success, rejection, disconnect and lease expiry; GE discards staging from a killed refresh. | Session, batch, watch and scenario/report terminal paths; abrupt kill under production bounds. |
| R049 | Verified | A/B/C immutable source evidence by IDs and hashes; IN attaches sealed observations as case evidence with hash readback. | Same pipeline for M scenario evidence and later producers. |
| R050 | Partial | C decision reason, scope re-review, independent approval and missing-evidence blocks. October 2 [decision lifecycle](DECISION_LIFECYCLE.md): bounded structured alternatives (retained free text verifies byte for byte and is only carried forward), owner/assignee before/after audit with case history, and lapsed dated approvals recorded as expired with an owned follow-up task through the ordinary writer by the stopped-by-default `decision_expiry_sensor`; escalation and reassignment are in [REVIEW_ESCALATIONS](REVIEW_ESCALATIONS.md). Isolated Pegasus source tests only (`decision-lifecycle-r*`). | Sensor started and observed on the cluster; real-browser decision journey; genuine multi-reviewer outcome. |
| R051 | Verified | B/J retained HTML/PDF/input files, authenticated download and restart; queued is distinct from ready. | Re-run on the integrated worker path for each new report section. |
| R052 | Partial | C/J immutable versions; exact-revision source-impact flags in case/report views; [retained two-report comparison](RETAINED_REPORT_VIEWS.md) reads original artifact bytes and current authorization. | Genuine source-correction/browser acceptance; supersession requires explicit lineage and is never inferred. |
| R053 | Partial | V exact-version shares; [selected-field derivatives](RETAINED_REPORT_VIEWS.md) render independent JSON/HTML/PDF artifacts, immutable selection/parent receipts and exact derivative-scoped shares. | Configured HTTPS recipient journey and real-customer review of disclosure scope; no downloaded-copy recall. |
| R054 | Partial | C/D/Y owners, assignments, ranked queue and acknowledgements; WS draft conflicts against newer revisions. October 2: every owner/assignee change through the workflow writer (edits, escalation reassignment, bulk assignment) is audited with before/after values and shown in history ([decision lifecycle](DECISION_LIFECYCLE.md)); isolated source tests only. | Concurrent reviewer browser acceptance; delivered version-bound notifications (none are sent). |
| R055 | Partial | WS complete-library SQL filters (subject, kind, owner, assignee, review, disposition, freshness, dates) before snapshot-bound cursor paging; legacy bookmarks redirect. R4 adds explicit revision-bound bulk owner assignment with atomic preview/receipt and isolated actual API/browser acceptance. | Plain cases changed during paging leave the snapshot; large-library performance and genuine customer bulk acceptance remain unmeasured. |
| R056 | Partial | A/B/D idempotency; every Sep 30 mutating command uses digest-bound receipts and operation reconciliation. | Integrated network-loss acceptance across commands; deliveries unaccepted. |
| R057 | Partial | PL safe import; batch preparation now validates bounded files, rejects formula/control inputs, requires explicit mapping and binds admission preview before creation; isolated realHTTP/API/BFF/SQLite browser run. | Genuine customer file and exceptional-state acceptance. |
| R058 | Partial | L per-item state/leases/cancel. October 2 [repeated outputs and discovery](REPEATED_WORK_OUTPUTS_AND_DISCOVERY.md): an audited per-row CSV/JSON export of one exact batch version (`batches.export`) keeps failed, cancelled, duplicate and pending rows and per-state counts. It refuses any other version (409) and anything above 100 rows or 2 MB (413), never truncating. Text cells are formula-neutralized, and the BFF and client verify the attachment hash and binding. State, API, tenant-isolation, BFF and client tests passed on Pegasus (`repeat-and-discovery-r6`). | Real partial failure/restart/cancel run with retained rows; browser export download (not run). |
| R059 | Partial | W one real local sensor/job run; OP gate-refused scheduled runs fail dispatch and show the watch overdue. | Deploy and run the scheduler continuously; lease/crash and freshness acceptance. |
| R060 | Partial | C refresh reopens cases; L comparisons; PL new list versions reopen dependent cases. | Live meaningful source-change receipt; complete-revision removal guards. |
| R061 | Partial | C/L change tasks; [immutable change history](CHANGE_INBOX.md) adds exact historical evidence, recurrence receipts, filtered snapshot paging and current access checks. Isolated actual API/BFF browser acknowledge/reopen/reload verified, including 375px history. Meaningful watch occurrence/version/hash binding and exact delivery readback: [WATCH_CHANGE_WEBHOOKS](WATCH_CHANGE_WEBHOOKS.md); no live receiver acceptance. | Acceptance after real scheduled runs and authorized delivery. |
| R062 | Partial | Y signed thin events, outbox, DNS/TLS constraints, bounded retries, dead letters, revocation. Meaningful watch occurrence/version/hash binding and exact delivery readback: [WATCH_CHANGE_WEBHOOKS](WATCH_CHANGE_WEBHOOKS.md); no live receiver acceptance. | Authorized customer endpoint and actual receiver receipt. |
| R063 | Partial | Y scoped expiring service accounts; OP per-credential monthly quotas. | Actual customer-system and authenticated browser acceptance. |
| R064 | External gate | No CRM/ERP/document connector workflow. | Reviewed connector contracts, mapping preview, revoke/resync; authorized provider. |
| R065 | Partial | N distinctions; GE accounts each geo revision (retained, unparseable, wrong type, collapsed, outside envelope). | Registry-wide identity/accounting check and field-level lineage UI. |
| R066 | Partial | OP studio shows access, structure, meaning and serving gates with quarantine/withdraw/restore; nothing auto-promotes. | Onboarding/promotion UI for a new source; one live promotion and withdrawal. October 2 [manual controls](GEO_SOURCE_CONTROLS.md) include all 16 geo layers, exact case impact and positive retained restore proof; live control acceptance and automatic geo producers remain open. |
| R067 | Partial | H/I/N pinned units/grain; OP meaning decisions bound to contract hashes, stale on change. | Full used-field/crosswalk/version coverage per pack. |
| R068 | Partial | N exact join tests; OP shows join proofs as stated by contracts. | Runtime partition/cardinality/duplicate/temporal validation for each enabled join. |
| R069 | Verified | GE reviewed layer specs bind typed profiles; four more cities enrich the census view through specs; identifiers checked before SQL and values bound; IN closed capability registry. October 2 non-geo market pack: the closed [DANE profile registry](DANE_PROFILE_BRIEFS.md) pins thirteen definitions and ontology extensions and reconciles all 31,562 retained row occurrences (Pegasus). | DANE pack browser and deployed acceptance. |
| R070 | Partial | G/F budgets; OP freshness/budget gates with no stale fallback; GE refresh aborts on drift or deadline without touching the published revision (local). [Durable Geo outcomes](GEO_REFRESH_OUTCOMES.md) distinguish admitted/interrupted/failed attempts from accepted editions; actual process-kill/no-fetch reconciliation and isolated real API/BFF/browser checks pass. | Source-by-source live refresh/backoff/rights failure matrix with scheduled execution. |
| R071 | Partial | Exact-revision source-impact flags in case/report views; [automatic SECOP schema quarantine](AUTOMATIC_SOURCE_QUARANTINE.md) retains verified drift incidents and requires fresh schema proof/exact incident scope for privileged restore; an explicit Supersociedades schema probe has immutable admission/recovery and directory quarantine, with the secretless automatic refresh boundary unchanged. | Other source producers and semantic drift detection; delivered notifications; live exceptional-state acceptance. |
| R072 | Partial | N coverage distinctions; GE lists damaged/retired revisions with reasons. | Audit displayed counters against the final registry; live-accepted workflow counter. |
| R073 | Partial | Per-slice 375 px overflow checks; GE axe WCAG 2.2 A/AA sweep of `/geo`; 24-route sweep at four widths, signed out and as an operator, with fixes and a clean re-run ([integration record](INTEGRATION_2026_09_30.md#accessibility-and-responsive-sweep)). | Human WCAG 2.2 AA task review; screen-reader checks. |
| R074 | Partial | LAN baseline/post-release32request runs at concurrency2 with readiness/catalog/census/facility p95 bounds passed; failures and raw measurements retained in completion record. | Wider workflow concurrency/resource/cost envelopes; not production capacity acceptance. |
| R075 | Partial | OP immutable attempt ledger and rollups; interactive screening now reserves quota and atomically bills completed/partial/reused outcomes once, with lease/reconcile/cancel recovery. | Deployed live customer runs and measured pricing policy. |
| R076 | Partial | O/K guards; DK capability tokens stored as verifiers with `__Host-` session cookies; portal gateway rejects bearers. | Provider session/CSRF/revocation/log checks; scan disposition for integrated images. |
| R077 | External gate | Records separate production from local. GE: two layer families lack confirmed licences. DK: production scanner and backups are open. | Source rights/privacy disposition, incident/support owner, off-host restore acceptance. |
| R078 | Partial | Y evidence-bound feedback; OP support requests bind trace IDs/cases and may cite feedback. | Genuine customer feedback; representative relevance evaluation. |
| R079 | Partial | A/B frozen R1; T additive migrations and regenerated snapshots. | Rollback with retained-state restore; bookmark/report backward checks on the integrated build. |
| R080 | Partial | A/B genuine local journeys; IN live-source local journeys; PL/DK/WS used isolated test inputs. | Planned customer journeys with genuine inputs, deployed evidence and human gates. |

## Additive requirements C101–C136

| ID | Status | Evidence / actual boundary | Required next proof or implementation |
| --- | --- | --- | --- |
| C101 | Partial | G separates goods/service intent from public phrase. October 2: a hash-pinned [CIIU Rev. 4 A.C. 2022 crosswalk](MARKET_QUESTION_ANSWERABILITY.md) parsed from DANE's published structure. Reviewed relations (official hierarchy, DANE GDP activity groups, RNT/EVA pack scopes) select a sector pack. UNSPSC segments and roadmap packs are pending suggestions that are never applied. The declaration resolves locally and never enters a public query. Pegasus source tests only. | External steward review of the pending relations; overlapping goods/service real acceptance; browser acceptance of the industry view. |
| C102 | Partial | G limits execution to procurement and explicit source capabilities. October 2: a closed channel × evidence-class [answerability matrix](MARKET_QUESTION_ANSWERABILITY.md) covers all 21 cells in tests. Procurement is answerable only for public institutions and prohibited for households and private businesses. Households route to the exact published-consumer families; private businesses get an explicit "not answerable with current sources" answer. SECOP execution still refuses non-public channels. Pegasus source/API/BFF/SSR tests only. | Real browser and deployed acceptance of `/customers` answerability; customer-validated channel questions. |
| C103 | Verified | A/G explicit stage/year and stage-specific date basis. | Preserve in saved/repeated/export paths. |
| C104 | Verified | A/G controlled literal phrase, selected fields and matching explanation; IN rejects URLs/wildcards in SECOP scope. | Reviewed classification expansion needs its own approval. |
| C105 | Verified | A/G separate plans/processes/contracts, no combined amounts. | Keep separation in report/batch/market composition. |
| C106 | Verified | A/G query-hash/scope validation; WS search discards late responses for edited queries. | Repeat on scenario and repeated-work screens. |
| C107 | Verified | A/G visible count/truncation; IN marks a truncated 50-contract read as partial. | Each new producer exposes its own caps. |
| C108 | Verified | A/C/G keep native buyer identity separate from canonical company. | No name-based joining in new packs. |
| C109 | Partial | G avoids open-tender assertions. | Documented actionability assessment and renewal hypothesis with dates/evidence. |
| C110 | Partial | G literal relevance; WS S45 shows published records as unverified requirements. | October 2 [citation-bound fit](COMMERCIAL_ASSESSMENTS.md) now binds exact source text or clean document pages, with reassessment reopening and isolated browser recovery. Genuine customer specification/qualification acceptance remains open. |
| C111 | External gate | No mixed-basket unit prices. | Accepted item/quantity/unit/delivery/tax source contract. |
| C112 | Verified | B/C durable private owner/stage/next task/rationale with restart/readback; WS stable S45 page. | Customer-role UI regression. |
| C113 | Verified | A/B/E supplier lookup asserts no capacity or quote. | Separate capability discovery only with an accepted source. |
| C114 | Verified | B/C explicit up-to-ten shortlist; WS S46 compares only explicit selections. | Browser selection/reload under a customer session. |
| C115 | Partial | C basis validity tests; WS S46 server-only ranking refuses incompatible/missing/expired bases (unit fixtures). | Genuine customer quotations through UI and report. |
| C116 | Partial | [Private assertions](PRIVATE_RELATIONSHIP_ASSERTIONS.md) implement finite dated company/company-site-project-brand declarations without canonical merge or inferred ownership; bounded Pegasus state/API/client proof. | Actual browser proof and genuine reviewed customer evidence remain. |
| C117 | Partial | C stores certificate holder/scope/expiry; WS S46 shows certificate evidence rows. | October 2 [certificate assessment](COMMERCIAL_ASSESSMENTS.md) adds issuer/holder/site/product dimensions, dates, exact citations and current-availability checks. Genuine issuer/certificate validation and customer acceptance remain open. |
| C118 | Verified | B/C review context and scope reset; U pinned policy publication. | Browser policy journeys under R017. |
| C119 | Verified | C independent dimensions; PL lists are `customer_record` evidence; DK keeps origin/processing/review/corroboration separate. | — |
| C120 | Verified | C mandatory gaps block approval; PL stale/superseded lists block approval. | Configured-policy reviewer journey with new sources. |
| C121 | Verified | B/J exportable needs-information without clearance. | Preserve in new producers. |
| C122 | Partial | N classification registries and join tests. October 2: the [industry crosswalk](MARKET_QUESTION_ANSWERABILITY.md) records scheme/version, relation type, review status and evidence. Pending and related relations select nothing, and no class inherits an exact join. | Versioned reviewed correspondences for each advertised calculation (UNSPSC/CPC/COICOP/HS); steward approval of pending CIIU relations. |
| C123 | Partial | H/I/M value classes; GE labels geo metric classes, units and denominators. | Metric-wide class/denominator inspection outside geo. |
| C124 | Partial | M decimal units/origin/validity; synthetic paint assumptions passed save/report/download/restart with unchanged retained hashes. [Retained comparison](RETAINED_SCENARIOS.md) adds changed-input acknowledgement and incompatible-basis refusal while preserving historical reports. | Genuine source/input validity acceptance; declarations and fixture hashes are not source authentication. |
| C125 | Verified | IN planner loads only applicable capabilities; unconfigured readers explicit (`test_unconfigured_readers_are_explicit_and_cross_tenant_reads_denied`); live local plans. | Other packs need reviewed adapters before planning includes them. |
| C126 | Verified | A/C separate private terms from public cache; WS/PL/IN/DK cross-tenant denial; lists absent from public BFF. | Final all-route isolation audit (R001). |
| C127 | Partial | A/S cleanup; DK, IN and GE terminal/restart paths tested. | Success/error/cancel/crash receipts for every remaining producer. |
| C128 | Partial | OP fail-closed gates on shared readers/repeated work; exact-case/report source-impact; verified SECOP required-schema drift creates immutable quarantine incidents; manual fixed Supersociedades probes add exact directory incidents, bounded admission and current-authority recovery. | Other producer/semantic auto-detection; geo/territory reader gates and live acceptance. |
| C129 | Partial | C refresh tasks; PL list changes reopen cases with a follow-up task. Meaningful watch occurrence/version/hash binding and exact delivery readback: [WATCH_CHANGE_WEBHOOKS](WATCH_CHANGE_WEBHOOKS.md); no live receiver acceptance. | Scheduled source/policy change inbox acknowledgement. |
| C130 | Partial | OP attempt budgets bound retries/fanout; IN per-run counters; no paid provider. | Measured resource/cost and pricing policy. |
| C131 | Verified | A/B/J exports bind scope/cutoff/identity/evidence/missingness. | Scenario/repeated/investigation report round trip. |
| C132 | Verified | B/J distinct request/render/retention/download states across restart. | Integrated worker verification. |
| C133 | Verified | A/B/R real sources and empty home; Sep 30 records created no product records. | Audit seed paths before deployment. |
| C134 | Verified | GE hash-bound reviewed layer specs; changed specs retire revisions; unknown layers/filters and schema drift rejected before SQL or paging. | Rights confirmation before adding unlicensed layers. |
| C135 | Partial | A/B frozen R1; T additive. | Rollback and bookmarked-route backward acceptance. |
| C136 | Missing | Proposed targets only; no participant/task relevance study. | Measure relevance, missingness, completion, latency and cost on real scenarios. |

## Screen-by-screen implementation and acceptance

The plan's routes are proposals. Existing aliases are acceptable when the entire
specified interaction works and old bookmarks survive. A screen composed inside
another route still needs the same permissions, persisted output, keyboard/mobile
flow, loading/empty/error/partial/stale/interrupted states and actual evidence.

| ID | Status | Current surface/evidence | Work needed for specified screen acceptance |
| --- | --- | --- | --- |
| S01 | Partial | `/` (R) with supported entrances; WS shows only supported first actions in an empty workspace. | Customer-session entry-to-task acceptance across roles. |
| S02 | Partial | K CustomerAccess and membership foundations. | Organization/role/purpose setup with actual OIDC and invite expiry/denial. |
| S03 | Partial | WS Home sections plus `/review-queue` (Y), snapshot-filtered changes and [bounded persisted investigations/latest runs](HOME_INVESTIGATIONS.md), with independent loading/failure/empty states and actual isolated run resumption/readback. R5 live drawer pointer/keyboard navigation passes at 375 px. | [Unfinished-work overview](UNFINISHED_WORK.md) implemented for four documented execution owners, excluding temporary agents/admin jobs; exact terminal destinations and isolated API/BFF/mobile proof. Customer-session returning/empty acceptance remains. |
| S04 | Partial | WS `⌘K` palette plus [dedicated `/search` page](DEDICATED_WORKSPACE_SEARCH.md), shared typed groups/deep links, session-scoped result invalidation and isolated keyboard/browser checks. | Configured customer-session and human accessibility acceptance; live public groups, keyboard navigation and actual 375px layout are verified in the October 2 browser receipt. |
| S05 | Partial | `/screening`, `/suppliers`, E; Z historical live discovery. October 2 [repeated outputs and discovery](REPEATED_WORK_OUTPUTS_AND_DISCOVERY.md): the selected candidate survives reload/back/forward as closed URL state, and NIT searches on `/suppliers` are no longer rejected as invalid responses. The R009 labeled name/NIT/accent/legal-form/ambiguity/typo/out-of-scope benchmark passes on Pegasus over the retained 6cat directory (source test, not a browser run). | The same representative set under customer auth in a browser, including source-failure states and RUES. |
| S06 | Partial | `/identity` (X). | Browser role/tenant denial, competing mappings and re-review receipts. |
| S07 | Partial | `/screening` profile tabs, E/F. Oct 2: a directory candidate opens Resumen, Contratación, Supersociedades, Verificar listas and Revisión. The overview states are directory-only, covered and ambiguous. Exact-observation reviews can be started, reopened or used to request documents. Promoted states drop zero stats. Focused Pegasus Vitest passed ([COMPANY_PROCUREMENT_JOIN.md](COMPANY_PROCUREMENT_JOIN.md)). | Browser, 375 px and customer-session journey; human accessibility review. |
| S08 | Partial | U policy-selected checks; PL "Lista privada del cliente" check with version wording. | Authenticated policy/check journey and per-source live exceptional states. |
| S09 | Partial | C/D review fields and `/review-queue`. October 2: workspace-bound `/w/:w/findings/:case` view of each candidate finding (subject, source outcome, retained candidates, rationale, reviewer, permission-aware actions, shared evidence inspector), linked from the queue; escalation tasks per [REVIEW_ESCALATIONS](REVIEW_ESCALATIONS.md). Vitest/server-render only. | Real-browser finding journey at 375 px with keyboard; escalation browser journey; genuine reviewed finding. |
| S10 | External gate | Company financial tab, N finance primitives. | Approved comparable filings and basis selector. |
| S11 | External gate | Procurement tab, G buyer records. Oct 2: the directory company's Contratación tab shows the exact join with its partition receipts, cohort and date basis, and counts by reason in a text table. It shows ordinal accounts and a "valor registrado de contratos" that is withheld unless verifiable and never labeled revenue. The promoted tab points to it ([COMPANY_PROCUREMENT_JOIN.md](COMPANY_PROCUREMENT_JOIN.md)). | A live SECOP II read, steward approval of the join contract, and browser acceptance. |
| S12 | Partial | Public company selection has isolated browser proof; new [private assertion section](PRIVATE_RELATIONSHIP_ASSERTIONS.md) shares one finite table/graph/timeline/inspector selection and exact receipt recovery; focused Pegasus checks passed. | Private section browser/mobile/recovery proof, genuine approved source edges and customer/human accessibility acceptance. |
| S13 | Partial | `/work` portfolios (L); `/lists` private lists (PL). October 2 [repeated outputs and discovery](REPEATED_WORK_OUTPUTS_AND_DISCOVERY.md): the bounded `portfolios.watches` coverage read gives each saved row a Monitoreo state. "Vigilar" creates the normal watch for that exact case through `POST /v1/watches`, using the case's retained policy and the idempotent recovery marker, and never creates a duplicate it can see. API, isolation and client tests passed on Pegasus (`repeat-and-discovery-r6`). | Portfolio add/remove/tag/assign/due/watch customer-session acceptance; 375 px/keyboard check of the new column (not run). |
| S14 | Partial | Safe bounded file intake, explicit mapping, preserved row correspondence, admission preview and confirm; actual isolated API/BFF/SQLite browser acceptance. | Genuine customer files, configured customer session and provider cost measurement. |
| S15 | Partial | `/work` item state; L one-success/one-duplicate batch. October 2 [repeated outputs and discovery](REPEATED_WORK_OUTPUTS_AND_DISCOVERY.md): the batch panel exports every row of the displayed version as verified CSV/JSON; the export is source-tested with succeeded, failed, cancelled and duplicate rows. | Partial-failure/cancel/retry/worker-crash acceptance and a browser export download. |
| S16 | Partial | DK `/kyb-templates`: notices, closed conditions, draft → preview → publish, history; request issue is a separate confirmed action. Checked at desktop width only. | 375 px/keyboard task flow (not checked per record); customer-session acceptance. |
| S17 | Verified | DK `/submit` minimal shell: notices, conditional fields, ownership table, quarantined uploads, server draft, attestation, receipt; revoked/expired/submitted links fail with one message; 375 px checked. | Real counterparty; serverless gateway body limit (~4.5 MB) is below the 10 MiB cap; portal unconfigured on the HTTP-only LAN. |
| S18 | Partial | DK case tabs Documentos, Solicitudes, Propiedad: quarantine, extraction, exact span or manual value, separate dimensions, deletion receipt. October 2 isolated API/BFF checks additionally cover immutable extraction correction history, exact lost-response recovery and keyboard history at 375 px without horizontal overflow; submitted-document retention additionally passes actual API/P05/P03/BFF lost-response and 375 px acceptance. These follow-ups are not in R6. | Configured customer workflow acceptance; broader report/evidence retention. |
| S19 | Partial | `/markets`, H/I recipes and territory selectors; bounded city/department save adapters with exact preview and normal workflow recovery; DANE profile panel with explicit group/field/period/dimension choices, preview invalidation and ordinary pending-save recovery (client tests on Pegasus). October 2: the investigation planner takes population, buyer channel and industry and shows the pinned channel answer, evidence cells and industry effects. `/markets?consumer_family=` preselects a survey family. SSR and source tests only. | Real browser/375 px/keyboard journey of the planner answer and the DANE panel; genuine customer saved-brief journey. |
| S20 | Partial | `/markets` territory panels; GE `/geo` city layers; typed immutable case briefs with current exact-revision source-impact annotation; saved DANE packs render from the pinned revision with `dane_profiles` impact recognition. | Current cell evidence for remaining metrics; live retained-brief acceptance. |
| S21 | Partial | TerritoryComparison and DecisionTerritoryComparison; compatible retained city/department pairs, explicit missing/ambiguous groups, actual isolated HTML/PDF and mobile lost-response recovery. DANE department and municipality pairs save and replay through the real API/P05 on Pegasus. | Two genuine compatible territories with customer-reviewed retained report; DANE pair browser/mobile journey; no synthetic fixture counts as that proof. |
| S22 | Partial | SurveyExplorer and brief cells (H); Z historical live brief. | Every supported topic/cohort/interval journey. |
| S23 | Partial | I recipes with sector contexts. | Supported sector briefs with retained output. |
| S24 | Partial | `/scenarios` (M); isolated preview, save, report/download and restart/reopen pass. [Exact retained editing/comparison](RETAINED_SCENARIOS.md) adds normal command recovery, named focusable tables and a report-disabled explanation. Actual 375 px document width passes; full mobile visual acceptance is not claimed. | Genuine customer acceptance; no observed-demand or forecast validation claim. |
| S25 | Verified | IN planner and plan review: supported/unsupported subquestions, per-step and whole-run limits, immutable approval; local 1024/375 px. | Customer-session acceptance. |
| S26 | Verified | IN run strip, interrupted-lease notice, cancel/resume, verified answer, synchronized table/timeline/map/graph, case attachment, deep link after reload. | Daemon-driven progress (local runs used signed calls); customer-session acceptance. |
| S27 | Partial | WS `/cases` library and drafts. | As R055; customer-role acceptance. |
| S28 | Partial | C/D case editor; WS drafts and conflicts; DK case tabs (the 375 px tab overflow was fixed September 30). October 2: structured alternatives editor with read-only retained text, owner-change and expiry entries in history, expiry notice on the case ([decision lifecycle](DECISION_LIFECYCLE.md)). Vitest/server-render and source tests only. | Real-browser alternatives/reassignment/expiry journey; live sensor run. |
| S29 | Partial | Case reports tab compares two exact retained inputs, shows revision-bound source-impact flags, previews selected fields and recovers derivative creation; V shares distinguish originals/extracts. | Genuine customer/browser accessibility and source-correction acceptance; no fabricated superseded lineage. |
| S30 | Partial | L/W watches with one real local sensor/job run. | Deployed continuous scheduler; exceptional-state browser acceptance. |
| S31 | Partial | [Change inbox/detail](CHANGE_INBOX.md) filters current review state before pagination and retains before/after evidence, assignment and acknowledgement/reopen history. Stable workspace-bound `/w/:w/changes/:id` supports direct URL/reload/recovery; actual isolated browser keyboard, 375px, missing/revoked access and signout checks passed. Meaningful watch occurrence/version/hash binding and exact delivery readback: [WATCH_CHANGE_WEBHOOKS](WATCH_CHANGE_WEBHOOKS.md); no live receiver acceptance. | Genuine scheduled source-change acceptance and authorized receiver receipts. |
| S32 | Partial | `/sources`, N workbench. | Exact coverage counters after new packs. |
| S33 | Partial | R inspector and source details. | Field lineage/license/freshness view for all claim types. |
| S34 | Partial | OP `/source-operations`: capability table, gate badges, runs, contracts, impact and decisions. R6 includes manual controls for the closed geo capability registry. The subsequent local [integrity quarantine](GEO_INTEGRITY_QUARANTINE.md) slice verifies stable file-hash incidents and guarded restore in the real isolated API/BFF/browser. [Durable Geo outcomes](GEO_REFRESH_OUTCOMES.md) add bounded attempt history and explicit interrupted-publication reconciliation, with selected-view reload and revocation acceptance. | Registry-wide onboarding/promotion, broader drift producers and data-generation rollback. |
| S35 | Partial | OP `/meaning-review`: 33 contracts as facets, hash-bound approve/reject, stale on change, impact preview. | Runtime partition re-validation; decisions by real stewards. |
| S36 | Partial | Y `/integrations` (service accounts, webhook subscriptions, attempt history); OP credential quotas. Meaningful watch occurrence/version/hash binding and exact delivery readback: [WATCH_CHANGE_WEBHOOKS](WATCH_CHANGE_WEBHOOKS.md); no live receiver acceptance. | CRM/ERP mapping; authorized receiver and customer-system acceptance. |
| S37 | Partial | `/team` (K). | Real invitations, role lifecycle and revoked-access tests under OIDC. |
| S38 | Partial | U PolicyWorkspace; PL active lists offered as a check source. | Author/reader browser roles, publish conflict, application and review journeys. |
| S39 | Partial | OP `/usage`: totals, attempt ledger, budgets/history, admin limit form, admission preview (local). | Measured customer runs; no provider cost or price configured. |
| S40 | Partial | OP `/support`: customer-safe status, failures with trace IDs, support requests, affected work; a real local 503 bound to a request. | Incident communication, support process, receipt retention job, customer acceptance. |
| S41 | Partial | `/customers`, A/G actual SECOP query and drawer. | Offering/channel/industry scope and all three stages under a customer session. |
| S42 | Partial | `/suppliers`, E/B explicit shortlist. | October 2 [commercial assessment](COMMERCIAL_ASSESSMENTS.md) adds citation-bound fit/certificate evidence to the selected shortlist, with isolated browser reload/recovery. Genuine supplier/customer acceptance remains open. |
| S43 | Partial | G scope fields and explicit year/stage/phrase. October 2: `/customers` shows the selected channel's answer and seven evidence cells with routes. The declared industry is resolved locally: reviewed pack, DANE activity group, pending roadmap packs and unapplied UNSPSC suggestions. Edits invalidate results as before. SSR/source tests only. | Real browser/375 px/keyboard acceptance of the answer panel; saved/repeated separation. |
| S44 | Verified | A/G row drawer, native IDs/status/dates/receipt, allowlisted URL, keyboard close/focus return. | Reverify viewport/keyboard on the integrated build. |
| S45 | Partial | WS `/cases/$caseId/opportunity`: owner, stage track, private spec, unverified published requirements, fit, missing evidence, tasks, decision. | October 2 isolated real API/BFF browser now exercises cited fit, lost-response recovery and qualification reopening ([record](COMMERCIAL_ASSESSMENTS.md)); no genuine customer opportunity acceptance. |
| S46 | Partial | WS `/cases/$caseId/shortlist`: side-by-side candidates, "Sin cotización" never zero, server-only ranking, selected-only handoff; local run at 375 px. | Genuine quotations; compatible/incompatible rendering proven only by fixtures. |

## Concrete remaining work and external decisions

1. The R5 LAN release passed paired recovery preflight, `p04_0003` and
   `p05_0032`–`p05_0033`, the unchanged load plan and live mobile layout.
   Subsequent directory probes, meaningful-change webhook binding and scheduler
   interruption recovery still require their own integrated release and live
   acceptance. Deploying code does not itself accept every private workflow.
2. Configure a customer identity provider. Repeat each slice's browser journey
   under customer sessions.
3. Close the remaining product gaps named in each row. New-source onboarding,
   broader drift producers, customer-session unfinished-work acceptance, physical purge beyond
   documents and real worker/crash acceptance still need work. Interactive
   screening metering, batch admission, affected status, a dedicated search page,
   retained report views, source quarantine and bulk assignment now have scoped
   implementation and acceptance records; retain the unclosed conditions in
   their rows. Directory generation promotion/recovery is integrated locally
   and requires the paired release. Delivery and CRM/ERP need reviewed provider
   contracts as well as working product code.
4. External inputs remain gates:
   - genuine quotations, opportunities, counterparty submissions, lists, identity
     decisions and positive screening findings;
   - licences for the unlicensed geo layers;
   - legal review of KYB notices and the R031 privacy review;
   - an authorized webhook receiver;
   - a pricing policy.
5. Release gates: human WCAG 2.2 AA review, measured load, off-host
   backup/restore (including purged document objects), secrets/supply-chain scans
   of the integrated images, a hosted CI run of the integration, and the C136
   usefulness study.

The audit did not find evidence establishing all requirements or screens. The
full objective remains active. Update this document as evidence changes. It is
not permission to stop at the accepted subset.

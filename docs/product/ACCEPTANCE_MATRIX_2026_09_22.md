# Full product acceptance matrix — September 22, 2026

> Superseded by the [September 30 acceptance matrix](ACCEPTANCE_MATRIX_2026_09_30.md).

This is an implementation audit of **all 116 requirements and all 46 screens** in
[REQUIREMENTS.md](REQUIREMENTS.md), [SCREENS.md](SCREENS.md) and
[FINAL_PRODUCT_PLAN.md](FINAL_PRODUCT_PLAN.md). The objective remains the entire
plan. Phase labels and a useful subset do not waive unfinished requirements.

The preceding committed baseline is `a6b4bfb`, documented in the
[policy, scheduling and lifecycle record](IMPLEMENTATION_2026_09_22_POLICY_LIFECYCLE.md).
The next integrated checkpoint adds identity adjudication, service accounts,
webhooks, evidence-bound feedback and the assigned review queue; its exact tests,
local receipts and remaining limits are recorded in
[review and integration implementation](IMPLEMENTATION_2026_09_22_REVIEW_INTEGRATIONS.md).
This matrix is a checkpoint, not a production release certificate. Passing an
isolated scenario does not establish customer acceptance of an entire row.

Status meanings:

- **Verified**: the stated, bounded behavior has a retained acceptance receipt
  and matching implementation. The evidence column states the boundary; this
  does not imply current deployment, every source, or commercial launch approval.
- **Partial**: some relevant implementation/evidence exists, but at least one
  explicit acceptance condition is absent, indirect, historical only, or untested.
- **Missing**: no executable product workflow satisfying the requirement was
  found in the inspected routes and relevant packages. An internal primitive or
  disabled tab is not the missing customer workflow.
- **External gate**: enabling the promised capability also needs source access,
  rights, source/statistical validation, authorized participants, or an operational
  acceptance decision. The engineering still required is stated explicitly.

Tests establish only their tested properties. In particular, isolated fixtures
do not establish a genuine positive screening match, real source availability,
customer usefulness, an OIDC provider deployment, or delivered notifications.

## Evidence index

References below point to inspected code/tests or retained acceptance records.
The local receipts are ignored operational artifacts; they contain no credentials
and must not be promoted into customer production records or committed datasets.

| Ref | Evidence and precise scope |
| --- | --- |
| A | [September 11 record](IMPLEMENTATION_2026_09_11.md), [buyer contract](BUYER_DISCOVERY_CONTRACT.md), `artifacts/product-final-20260911/live-flow-receipt.json`: real bounded SECOP contract snapshot, save/replay/readback/reconciliation, conflicting retry denial; no cluster deployment. |
| B | [September 12 record](IMPLEMENTATION_2026_09_12.md), `artifacts/workflow-live/receipt.json`: real source shortlist, revisions 1–3, retained HTML/PDF/input/evidence artifacts and hashes, private no-store; receipt explicitly says `cluster_deployed:false`. Browser/restart details are in the dated record, not re-executed by this audit. |
| C | [P01 work contracts](../../packages/cpdi-contracts/src/cpdi_contracts/workflows.py), [P05 repository](../../packages/cpdi-app-state/src/cpdi_app_state/workflows.py), [work tests](../../packages/cpdi-app-state/tests/test_workflows.py), [API journey tests](../../tests/e2e/test_workflow_routes.py): owned cases, independent state dimensions, quote bases, transitions, revisions, tasks, leases and tenant checks. |
| D | [Workflow UI](../../apps/web/src/components/WorkflowWorkspace.tsx), [editor](../../apps/web/src/components/WorkflowEditor.tsx), [client](../../apps/web/src/workflows.ts), [client tests](../../apps/web/tests/workflows.test.ts): private library, editor, history, optimistic versions, operation recovery, hash-checked reports. |
| E | [Discovery runtime](../../ops/runtime/company_directory.py), [discovery UI](../../apps/web/src/components/CompanyDiscovery.tsx), [discovery tests](../../ops/tests/test_company_directory.py), [search-policy tests](../../apps/web/tests/company-search-policy.test.ts): bounded name/NIT candidates and explicit selection, not canonical identity adjudication. |
| F | [Organization runtime](../../ops/runtime/organization_reads.py), [organization UI](../../apps/web/src/components/OrganizationWorkbench.tsx), [source screening](../../packages/cpdi-source-web/src/cpdi_source_web/organization_screening.py), [screening tests](../../tests/e2e/test_multisource_organization_screening.py): source-local OFAC/UN checks and limits. Historical `artifacts/releases/product-search-brief-20260909/snapshot-v2/product-workflows-acceptance.json` records two no-name-candidate outcomes, not positive-match review. |
| G | [Opportunity runtime](../../ops/runtime/opportunity_reads.py), [customer screen](../../apps/web/src/screens/CustomersScreen.tsx), [buyer inspector](../../apps/web/src/components/BuyerEvidence.tsx), [opportunity tests](../../tests/e2e/test_opportunity_reads.py), [frontend tests](../../apps/web/tests/opportunities.test.ts): three independently bounded stages, literal matching, query binding and evidence capture. |
| H | [Survey runtime](../../ops/runtime/survey_reads.py), [brief runtime](../../ops/runtime/survey_briefs.py), [brief UI](../../apps/web/src/components/SurveyMarketBrief.tsx), [survey tests](../../ops/tests/test_survey_reads.py), [household aggregate tests](../../tests/e2e/test_household_indicators.py): reviewed published cells, distinct denominators and source releases; not arbitrary microdata estimates. |
| I | [Decision runtime](../../ops/runtime/decision_reads.py), [territory comparison](../../apps/web/src/components/DecisionTerritoryComparison.tsx), [mission UI](../../apps/web/src/components/DecisionMissionWorkbench.tsx), [runtime tests](../../tests/e2e/test_decision_read_runtime.py): approved bounded recipes and comparisons, not all market questions. |
| J | [P18 workflow reports](../../packages/cpdi-reports/src/cpdi_reports/workflows.py), [renderer](../../packages/cpdi-reports/src/cpdi_reports/renderer.py), [renderer tests](../../packages/cpdi-reports/tests/test_renderers.py), [claim tests](../../packages/cpdi-reports/tests/test_templates_and_claims.py): pinned templates, fetch-free rendering, immutable input, P03 artifact verification and authorized download. |
| K | [Identity routes](../../apps/api/src/cpdi_api/identity_routes.py), [identity state](../../packages/cpdi-app-state/src/cpdi_app_state/identity.py), [identity API tests](../../apps/api/tests/test_identity_routes.py), [team UI](../../apps/web/src/components/MembershipSettings.tsx): customer identity/invitation/membership/session code at `9f3799c`; isolated signed OIDC-provider tests and integration regression are documented in the September 22 record. **Actual customer provider and authenticated browser acceptance remain outstanding.** |
| L | [Repeated-work state](../../packages/cpdi-app-state/src/cpdi_app_state/repeated_work.py), [contracts](../../packages/cpdi-contracts/src/cpdi_contracts/repeated_work.py), [API execution](../../apps/api/src/cpdi_api/repeated_work_execution.py), [P21 execution](../../apps/dagster/src/cpdi_orchestration/repeated_work.py), [tests](../../packages/cpdi-app-state/tests/test_repeated_work.py): `9f3799c` portfolio/batch/manual-watch/usage implementation. Inspected `artifacts/workflow-live/repeated-work-20260922.json` proves actual source execution, a duplicate row sharing revision 4 and one usage entry. September 22 record documents manual watch/restart. **Unattended scheduling, real positive change and customer delivery are not accepted by those receipts.** |
| M | [Scenario contracts](../../packages/cpdi-contracts/src/cpdi_contracts/scenarios.py), [scenario UI](../../apps/web/src/components/ScenarioWorkspace.tsx), [report appendix](../../packages/cpdi-reports/src/cpdi_reports/scenarios.py), [contract tests](../../packages/cpdi-contracts/tests/test_scenarios.py), [browser contract tests](../../apps/web/tests/scenarios.test.ts): `9f3799c` three formulas and retained scenario cases/recomputed reports. Focused contract/frontend and actual isolated API state tests establish replay/hash/readback/conflict/scope guards. **A genuine authorized customer scenario plus authenticated browser/restart/report journey remains outstanding.** |
| N | [Source semantics](../../ops/runtime/source_semantics.py), [coverage runtime](../../ops/runtime/ontology_coverage.py), [source workbench](../../apps/web/src/components/SourceResourceWorkbench.tsx), [join tests](../../tests/e2e/test_source_foundation_join_validation.py), [semantic tests](../../tests/e2e/test_source_foundation_semantic_contracts.py): scoped registries, review receipts and coverage distinctions; not a complete operator promotion UI. |
| O | [P05 state](../../packages/cpdi-app-state/src/cpdi_app_state/state.py), [policy](../../packages/cpdi-app-state/src/cpdi_app_state/policy.py), [API security](../../apps/api/src/cpdi_api/security.py), [private BFF](../../api/cpdi-private.js), [proxy tests](../../apps/web/tests/private-proxy-function.test.mjs): existing authorization/audit/quarantine and in-progress session integration. Quarantine is not deletion, legal hold or complete offboarding. |
| P | [Agent guardrails](../../packages/cpdi-agent/src/cpdi_agent/guardrails.py), [agent tests](../../packages/cpdi-agent/tests/test_guardrails.py), [query policy](../../packages/cpdi-query/src/cpdi_query/policy.py), [investigation UI](../../apps/web/src/components/InvestigationWorkbench.tsx): bounded tool/query primitives; current investigation workbench declares itself transient, not a resumable durable investigation. |
| Q | [Load acceptance](../../ops/runtime/load_acceptance.py), [recovery drill](../../ops/runtime/recovery_drill.py), [load tests](../../ops/tests/test_load_acceptance.py), [recovery tests](../../ops/tests/test_recovery_drill.py), [delivery gates](DELIVERY.md): executable procedures and proposed targets; not evidence that final integrated release passed live load/off-host recovery/customer UAT. |
| R | [Router](../../apps/web/src/router.tsx), [home](../../apps/web/src/screens/HomeScreen.tsx), [command UI](../../apps/web/src/components/WorkspaceCommand.tsx), [inspector](../../apps/web/src/components/EvidenceInspector.tsx): actual product entry points. Proposed `/w/:w/...` paths in the plan are not implemented merely because equivalent widgets exist. |
| S | [P07 cleanup tests](../../packages/cpdi-ingest/tests/test_scratch_cleanup.py), [terminal recovery tests](../../tests/e2e/test_source_foundation_terminal_recovery.py), [source recovery tests](../../tests/e2e/test_source_foundation_recovery_current.py): bounded cleanup/reconciliation paths, not deletion of retained private evidence. |
| T | [API current contract](../../apps/api/openapi-current.json), [consumer current contract](../../apps/web-contract/openapi-current.json), [contract tests](../../apps/api/tests/test_contract.py), [frozen compatibility tests](../../apps/web-contract/tests/test_openapi_compatibility.py), additive P05 migrations: final snapshots and full regression must be rerun after all concurrent edits. |
| U | [Policy contract](REVIEW_POLICY_CONTRACT.md), [policy repository tests](../../packages/cpdi-app-state/tests/test_policies.py), [policy integration regressions](../../packages/cpdi-app-state/tests/test_policy_review_regressions.py), [source-selection tests](../../tests/e2e/test_policy_source_selection.py), [policy client tests](../../apps/web/tests/policies.test.ts): immutable draft/publish/history, tenant/role/idempotency denial, exact case binding, required/source/freshness enforcement, bounded four-eyes review and selected-reader execution tested in isolation. Browser/customer policy acceptance remains outstanding. |
| V | [Lifecycle contract](LIFECYCLE_AND_REPORT_SHARING.md), [state tests](../../packages/cpdi-app-state/tests/test_lifecycle.py), [independent share security tests](../../apps/api/tests/test_lifecycle_security_review.py): holds, restriction, expiry, offboarding, scoped report capability and post-read revocation. Retained physical deletion is explicitly disabled. |
| W | [Scheduling contract](SCHEDULED_WORK.md), [second checkpoint](IMPLEMENTATION_2026_09_22_POLICY_LIFECYCLE.md), ignored actual local sensor/job receipt `artifacts/workflow-live/policy-scheduled-20260922.json`: bounded signed execution with real adapters, retained policy/source versions and completed replay. Continuous daemon/cluster activation remains unaccepted. |
| X | [Identity adjudication contract](IDENTITY_ADJUDICATION_CONTRACT.md), [state and refresh regressions](../../packages/cpdi-app-state/tests/test_identity_mappings.py), [API journeys](../../apps/api/tests/test_identity_mapping_routes.py), [client tests](../../apps/web/tests/identity-mappings.test.ts): exact retained observations, tenant/role/lifecycle denial, immutable accept/reject/dispute history, conflicts, source refresh/re-review and old-screening invalidation tested in isolation. Actual customer identity decisions and browser acceptance remain outstanding. |
| Y | [Review and integration checkpoint](IMPLEMENTATION_2026_09_22_REVIEW_INTEGRATIONS.md), [service accounts](SERVICE_ACCOUNTS.md), [customer webhooks](CUSTOMER_WEBHOOKS.md), [feedback](PRODUCT_FEEDBACK.md), [review queue](REVIEW_QUEUE.md): bounded implementation and isolated checks, with exact local receipts and external limitations in the checkpoint record. |

## Requirements R001–R080

| ID | Status | Evidence / actual boundary | Required next proof or implementation |
| --- | --- | --- | --- |
| R001 | Partial | C/O deny other-tenant work and bound report access; new K/L/M routes unaccepted. | Test every new private read/write/export, revoked membership/session, report and operation ID across two real test tenants; documents/integrations need the same policy. |
| R002 | Partial | K adds standards-based customer identity/invitation/session code; baseline B still used operator credentials. | Configure an actual provider; complete invitation, expiry, sign-in, role assignment, revocation and browser renewal. No shared admin-token substitute. |
| R003 | Partial | R home now includes [RecentWork](../../apps/web/src/components/RecentWork.tsx), limited to ten authorized recent cases with owner/reviewer labels; stale unavailable-shortlist copy was corrected. | Complete assigned task/review queues and runs/changes, then actual first/returning-user acceptance; recent-case labels do not establish a review queue. |
| R004 | Partial | R command dialog routes company/source searches and destinations. | Return permission-filtered typed company, territory, supported-question, case and metadata result groups; navigation links alone do not satisfy search. |
| R005 | Partial | D keeps accepted work/recovery keys; customer scope invalidates stale results. | Durable recoverable drafts and selected subject across refresh, expired session, back and reconnect; test unsaved edits and auth renewal. |
| R006 | Partial | D/G/H use Spanish labels and source originals. M still exposes technical formula/unit identifiers in some result details. | Locale audit across dates/COP/scales/unknowns and every new screen, with understandable business labels. |
| R007 | Verified | B/C prove owned scope/status, atomic save, restart/readback and immutable historical versions for existing work kinds. | Re-run migration/restart on final K/L/M integration; this receipt does not validate new kinds automatically. |
| R008 | Partial | C/O audit workflow decisions, revisions and report-access attempts. | Complete immutable event coverage for identity resolutions, policy publication, invitation/role/export/share/document lifecycle and actor attribution. |
| R009 | Partial | E has general ranked name/NIT lookup and tested normalization/ambiguity; A/B genuine directory selections. | Representative labeled relevance/ambiguity benchmark, genuine failure and spelling journeys, current selected directory releases. |
| R010 | Partial | X implements versioned tenant-private accept/reject/dispute mappings, retained conflicts, explicit source refresh/re-review, role/lifecycle enforcement and immutable source bindings. No canonical merge or official verification is inferred. | Actual browser adjudication and source-change journeys; authorized customer evidence/decision acceptance. |
| R011 | Verified | A/B/E retain source candidate identity/revision and NIT/DV disposition; no RUT verification assertion. | Current integrated selected-ID handoff/reload checks; source-specific namespaces for each additional pack. |
| R012 | Partial | L portfolio ownership/membership code is in progress; C shortlists are narrower. | Persist add/remove/tag/assign, tenant isolation and actual portfolio UI/restart acceptance. |
| R013 | Partial | E/F company/profile views show source coverage and gaps; A directory-only acceptance. | Actual financially covered and ambiguous profiles, supported next actions, persistent review reopen across each variant. |
| R014 | External gate | N contains finance semantics/tests; company financial tabs do not prove accepted full filing comparison. | Approved filing/currency/scale/restatement/period contracts, source-specific ratio implementation and two genuine comparable filings. |
| R015 | External gate | G is source-native procurement; N has scoped procurement join tests. | Exact party-role/partition join proof and unmatched/cardinality receipts before company procurement totals/charts. No inferred revenue/payment. |
| R016 | Partial | RelationshipGraph and N relationship primitives exist. | Complete dated typed directional edge review plus synchronized graph/table/timeline and edge evidence; company/site/brand/project relations remain separate. |
| R017 | Partial | U implements immutable tenant policy author/test/publish/history, pre-execution source/freshness rules, exact retained case snapshot and independent approval enforcement; focused tests pass. | Actual browser draft/recovery/publication/application and reviewer journeys; customer policy applicability approval. Other subject workflows remain unsupported. |
| R018 | Partial | F/C preserve independent check states; historical no-match receipts exist. | Genuine lawful positive-match/ambiguous review plus outage/stale/partial journeys across integrated UI/report; never an overall green clearance. |
| R019 | Verified | B/F retain source-specific list revisions, times, scope and original interpretation; J report preserves evidence. | Additional sources each need independent provenance validation; hash is integrity, not publisher authentication. |
| R020 | Partial | C records scoped disposition, rationale, reviewer and changed-evidence reopening. | Supervisor escalation/reassignment queue and genuine reviewed finding; prove dismissal cannot whitelist other revisions/subjects. |
| R021 | Partial | F reuses bounded successful source snapshots; C operation replay; L repeated-work retry under construction. | Explicit subject/policy/revision/freshness reuse acceptance and failure-only retry accounting, including stale/partial sources. |
| R022 | Missing | No tenant-private list import/matching/removal workflow found in O/L. | Purpose-bound private-list contracts, safe import, matching, expiry/removal and isolation tests. |
| R023 | External gate | F supports narrow OFAC/UN; other providers are not established. | Acquire permitted source-specific PEP/judicial/disciplinary/fiscal/media access, adapters and matching acceptance independently; do not advertise absent providers. |
| R024 | Partial | C/U separate identity, source finding, review and business disposition; policy retains an explicit deterministic priority ordering without a probability. | Full review-queue priority application and usability proof that users distinguish these dimensions; no unvalidated scoring acceptance claim. |
| R025 | Missing | C check entry and task text are not conditional KYB templates. | Purpose notices, versioned conditional fields/documents, submitted-version immutability and update flow. |
| R026 | Missing | K team invitations are not external counterparty evidence requests. | Authorized request recipient/purpose/expiry, actual send/delivery receipts, revocation and replay-safe submissions. External delivery setup also required. |
| R027 | Partial | C preserves source/declaration, processing, corroboration and review dimensions. | Apply the same separation to actual uploaded/extracted/submitted evidence and test reviewed declarations remain declarations. |
| R028 | Missing | No customer document intake/scan/page-evidence workflow found in current routes. | Tenant object intake, allowlists/size/scan quarantine, extraction locators, manual review and deletion; malware-scanner operation/privacy gate. |
| R029 | Verified | B/C tasks retain owner/due/receipt and reject unreceipted closure; unsupported external document request is not fabricated. | New document collection must integrate these tasks only after R026/R028 pass. |
| R030 | Missing | Relationship primitives and free-text notes do not implement declared ownership totals/chains. | Dated declarations, percentage/basis validation, incomplete-chain display and corroboration evidence; do not claim private RUB access. |
| R031 | External gate | No general natural-person background product claimed; O purpose/permission primitives exist. | Approved purpose/legal basis/retention for any enabled sensitive flow, granular controls and actual rights handling. |
| R032 | Partial | V implements holds, retention deadlines, normal-access restriction, bounded deletion planning and offboarding; isolated revocation and post-read access tests pass. | Retained object/index/cache deletion and correction lineage are still required. No physical evidence deletion is claimed. |
| R033 | Partial | H/I explicit territory selection and question packs; no automatic alphabetic territory. | Complete answerability/required-input builder plus saved territory-question journeys and national/municipal rejection in all paths. |
| R034 | Partial | H/I compare only approved compatible dimensions and show limits. | Full required GDP/value-added/IPC/labor/survey incompatibility matrix with actual accepted published sources and reports. |
| R035 | Partial | I uses retained economic/population/labor/poverty/business projections. | Each advertised metric requires exact current release/cell/grain/missingness; broader saved territorial report acceptance remains. |
| R036 | Partial | H exposes reviewed published consumer/culture/reading/time/digital cells. | Actual question/cohort acceptance for each claimed topic, resolvable locators, conditional denominator and missing uncertainty display. |
| R037 | Partial | H/I pack labels preserve agriculture/tourism/procurement distinctions. | Real source-backed sector pack journeys and exports covering crop-vs-demand, RNT cohort-vs-stock, SIPSA historical prices and product-vs-buyer sector. |
| R038 | Partial | H/I label national/domain limits; M makes proxy origin explicit. | Inspect every claim/export after integration; no national backfill under municipal labels and no aggregate-to-person inference. |
| R039 | Partial | M typed paint/laundry/delivered-cost formulas and one-input sensitivity tests pass; private UI/API/save unaccepted. | Actual declared scenario input → server calculation → retained case/report → restart; blank/unit/denominator rejection and editable comparison. |
| R040 | External gate | H rejects microdata promotion; M household estimator is explicitly non-executable without statistical acceptance. | Approved microdata rights/revision, item-to-household aggregation, weights/design/recall/privacy/uncertainty; forecast backtesting before any forecast activation. |
| R041 | Partial | I/P bind known recipes/tools; metadata does not authorize arbitrary SQL. | Complete question-to-bounded-plan preview with unsupported subquestions retained and saved approved plan. |
| R042 | Partial | G/P enforce source/row/byte/time bounds; L adds bounded batch scope. | User-visible whole-run limits/cost preview and predictable pause/stop with measured provider/model cost estimates. |
| R043 | Partial | P has execution primitives; L adds persisted per-item leases/state. Existing investigation UI is transient. | Real worker restart/cancel/reconnect preserving stages and completed observations; durable investigation workbench as well as batches. |
| R044 | Partial | R inspector, graph and maps exist separately. | One evidence-selection identity synchronized across scoped table/timeline/map/graph; prove filtered-out selection clears correctly. |
| R045 | Partial | P tool guards/allowlists and J fetch-free rendering reject untrusted executable content. | Integrated document/source/agent injection acceptance, no tool/host/policy escalation, no secret exfiltration; new upload path not yet available. |
| R046 | Partial | P typed claim guardrails and J report verification exist. | Accepted machine-written investigation claims with exact locators and removal/unanswered handling for unsupported numbers/entities/relations. |
| R047 | Partial | A/C private specifications and M assumptions stay in tenant work; public queries are separate. | Actual secure file/CRM inputs through reviewed integration, tenant cache isolation and export/retention acceptance. |
| R048 | Partial | A/S bounded scratch/restart cleanup is tested; C retains evidence separately. | All new session, batch, watch, scenario/report and upload terminal/restart paths; abrupt-kill reconciliation under production resource bounds. |
| R049 | Verified | A/B/C structured immutable source evidence resolves by selected IDs and hashes; comments remain separate. | Verify M scenario evidence and new producers through the same retention/authorization pipeline. |
| R050 | Partial | C enforces decision reason, scope re-review, independent approval and missing-evidence blocks. | Full alternatives/expiry/escalation/reassignment behavior and policy registry integration; genuine multi-reviewer outcome acceptance. |
| R051 | Verified | B/J retained HTML/PDF/input/reference files, authenticated download and restart evidence; queued is distinct from ready. | Re-run final release producer/worker path and each new report section; not a general release approval. |
| R052 | Partial | C/J bind immutable case/report versions and retain old conclusions. | Explicit affected/superseded report flags and browser comparison after source correction, including lawful unavailable/redacted history. |
| R053 | Partial | V pins managed PDF/HTML shares to exact report/case revisions and hashes; expiry, revocation, grantor changes and cross-tenant/capability isolation pass automated tests. | Field-level redacted exports and actual configured HTTPS receiver/browser journey; offline copies cannot be recalled. |
| R054 | Partial | C/D and Y provide owners, task assignments, optimistic revisions, a fully ranked tenant queue, snapshot pagination and actor/revision/attention-bound acknowledgements. | Actual concurrent reviewer/browser acceptance and delivered version-bound notifications. |
| R055 | Partial | C/D cursor-backed searchable kind-filtered library replaces a fixed first page. | All required subject/owner/review/freshness filters, stable full-library pagination acceptance and case deep-link behavior. |
| R056 | Partial | A/B/D prove work idempotency/reconciliation; J has report request binding. | Apply and test uncertain outcomes consistently for K/L/M, deliveries, charges and new uploads; proven denial versus unknown commit remain distinct. |
| R057 | Partial | L preview retains row IDs, duplicate/error scope and bounded policy intent; unaccepted. | Safe file/column mapping and private exact preview UI, formula injection/unsafe file checks, genuine input confirmation. |
| R058 | Partial | L per-item state/leases/retry/cancel under development. | Integrated worker partial failure/restart/cancel proof, retained original rows and completed items, actual bounded export. |
| R059 | Partial | W adds actual Dagster sensor/job, signed private listener and creator/owner revalidation. One real local sensor evaluation/job persisted source revisions and was paused afterward. | Deploy and activate continuous daemon scheduling, then live lease/crash recovery and freshness acceptance in the target environment. |
| R060 | Partial | C explicit source refresh reopens cases; L before/after comparisons in progress. | Live meaningful source-change receipt, comparable complete-revision removal guards and separate policy/source outage handling. |
| R061 | Partial | C deduplicates change tasks; L adds change commands/history. | Complete change inbox assign/acknowledge/reopen journey and unchanged-data suppression after actual scheduled runs. |
| R062 | Partial | Y implements scoped allowlisted subscriptions, signed thin events, atomic outbox, DNS/TLS constraints, bounded P21 delivery/retries/dead letters, revocation and attempt history. | Authorized customer endpoint configuration and actual receiver receipt; no external delivery was performed. |
| R063 | Partial | Y provides scoped expiring service accounts through the same API, one-time secret issuance, immediate revocation and permission-drift/issuer checks. | Actual customer-system and authenticated browser acceptance; per-credential quotas remain unfinished. |
| R064 | External gate | No complete CRM/ERP/document connector authorization/mapping/resync workflow found. | Implement reviewed connector contracts/private storage, mapping preview and revoke/resync; actual authorized provider and permitted customer records required. |
| R065 | Partial | N distinguishes source/resource/distribution/revision/capability; historical coverage receipt explicitly incomplete. | Full current registry identity/accounting check and UI lineage through field-level detail; no count-based universal readiness claim. |
| R066 | Partial | N has source lifecycle/review/promotion primitives and scoped gates. | Actual operator onboarding UI/run evidence and one complete new-source promotion/withdrawal with access, semantics and live product acceptance. |
| R067 | Partial | H/I/N pin approved units/grain/period/domain for supported projections. | Full used-field/crosswalk/version coverage and changed-taxonomy impact rejection for each additional pack. |
| R068 | Partial | N exact join-validation tests exist. | Prove runtime partition cardinality/collisions/duplicates/unmatched/temporal validity for every enabled new join; no universal NIT/DIVIPOLA approval. |
| R069 | Partial | I/N closed typed views bind capabilities; unknown schemas/renderers are rejected. | One newly reviewed pack through configuration and real UI without metadata code execution; final current contract coverage. |
| R070 | Partial | G/F source budgets, bounded reuse and fail-closed validation exist. | Source-by-source current refresh/backoff/rights/schema/meaning and last-known-good failure matrix, including scheduled execution. |
| R071 | Partial | N quarantines semantic failures and protects accepted snapshots. | Full downstream capability/report impact graph, affected-report notification and withdrawal/recovery UI while preserving unaffected work. |
| R072 | Partial | N source coverage exposes known/executable/accepted distinctions and incomplete gaps. | Audit all displayed counters against final registry and accepted journey inventory; no panel implies complete national coverage. |
| R073 | Partial | A/B keyboard drawer/focus and a narrow layout were inspected; libraries alone do not prove accessibility. | Final 1440/1024/768/375 task flows, zoom/contrast/focus/table equivalents, automated checks and human WCAG 2.2 AA task review. |
| R074 | Partial | Q has load procedures and proposed p95/resource targets. | Measure final cold/warm paths and concurrency/resource envelopes on actual serving environment; publish only measured scope. |
| R075 | Partial | L introduces completed/reused/failed work receipts and usage policy, unaccepted. | Persist consumption exactly once, retry/cancel/partial accounting, source/model costs and customer usage/budget UI with measured runs. |
| R076 | Partial | O existing secret/transport guards; K removes customer bearer-paste dependency in new code. | Actual provider session/CSRF/revocation/log checks, dependency/image disposition and final least-privilege deployment; operator-token history is not customer login acceptance. |
| R077 | External gate | Q and dated records explicitly separate production release from local implementation. | Source commercial rights/privacy disposition, rights-request workflow, incident/support owner and actual off-host restore acceptance before customer-production claims. |
| R078 | Partial | Y persists exact case/evidence/version-bound feedback and reasoned triage, with tenant/role/lifecycle guards and interrupted-save recovery. | Genuine customer feedback and representative relevance evaluation; feedback never auto-corrects or approves evidence. |
| R079 | Partial | A/B preserved frozen R1 and migration history; T integration actively changing. | Final additive OpenAPI parity, backward readers/bookmarks/reports, migration and rollback with retained-state restore, no raw data in Git. |
| R080 | Partial | A/B contain genuine scoped local journeys; X/W/new F journeys remain unfinished. | Complete each planned customer journey and exception set; human usability/coverage/cost/load gates and deployed evidence cannot be replaced with test counts. |

## Additive requirements C101–C136

| ID | Status | Evidence / actual boundary | Required next proof or implementation |
| --- | --- | --- | --- |
| C101 | Partial | G separates goods/service intent from public phrase. | Explicit versioned buyer-industry input/crosswalk and overlapping goods/service real acceptance; do not infer industry from offering. |
| C102 | Partial | G restricts initial execution to public procurement and explicit national/department source capabilities. | All-channel answerability with household/private channel rejection or independently accepted alternative sources; scope must never relabel procurement as household demand. |
| C103 | Verified | A/G explicit stage/year and stage-specific date basis. | Preserve in new saved/repeated/export paths and verify current UI. |
| C104 | Verified | A/G controlled literal phrase, selected fields, bounded projection and matching explanation. | Reviewed classification expansion requires its own correspondence approval. |
| C105 | Verified | A/G separate plans/processes/contracts with no combined amounts/lifecycle inference. | Keep separation in report/batch/market composition. |
| C106 | Verified | A/G query-hash/scope validation, edit invalidation and stale response tests. | Repeat for new scenario/auth/repeated screens rather than inheriting customer-screen acceptance. |
| C107 | Verified | A/G returned count/truncation/sentinel boundaries visible; receipt is explicitly truncated. | Additional producers must expose their own caps/pagination without fabricated totals. |
| C108 | Verified | A/C/G preserve source row/native buyer identity separately from canonical company. | Continue explicit candidate handoff; no name-based joining in broader pack work. |
| C109 | Partial | G avoids open-tender assertion and displays source status/date. | Separate documented actionability assessment/rules and renewal hypothesis with current dates/evidence; absence of a false claim is not a completed assessment feature. |
| C110 | Partial | G literal keyword relevance and C fit/receipt fields. | Exact specification-to-text/document evidence selection, requirements review and missing-fit tasks; no keyword-only qualification. |
| C111 | External gate | G does not manufacture mixed-basket unit prices; C quotes require compatible units. | Accepted item/quantity/unit/delivery/tax source contract and genuine item-level price calculation; missing item data must keep feature unavailable. |
| C112 | Verified | B/C durable private owner/stage/next task/rationale with transitions, win receipt and restart/readback. | Final customer-role UI regression and original source immutability. |
| C113 | Verified | A/B/E supplier name/NIT search clearly does not assert product capacity or actual quote. | Separate capability-discovery mode only when its evidence source is accepted. |
| C114 | Verified | B/C explicit up-to-ten candidate shortlist persists; no automatic first-result merge. | Current browser selection/reload under new customer session. |
| C115 | Partial | C compares exact currency/quantity/unit/tax/delivery/incoterm with validity tests. | Actual authorized customer quotations and comparable/incompatible UI/report journeys; isolated quotation fixtures are not a live commercial acceptance. |
| C116 | Partial | N relation primitives preserve types; E avoids implicit location/name merges. | Full company/site/project/brand dated review model and actual edge/table acceptance. |
| C117 | Partial | C stores holder, scope, expiry, receipt and delivery/capability gaps. | Issuer/activity/site/product source validation and certificate-expiry effect; accreditation cannot certify a supplier by implication. |
| C118 | Verified | B/C relationship/activity/jurisdiction/policy version required for approval; scope changes reset review. U adds pinned publication and jurisdiction enforcement under isolated tests. | Accept integrated policy browser journeys under R017 without rewriting old work. |
| C119 | Verified | C separate provenance/processing/identity/review/disposition dimensions; declarations remain customer records. | New documents/extraction must satisfy the same invariants before activation. |
| C120 | Verified | C missing mandatory current reviewed evidence prevents unconditional approval; F failed source is not no-match. | Full configured-policy and independent reviewer actual journey, including new sources. |
| C121 | Verified | B/J needs-information is accountable and exportable with missing checks and no clearance claim. | Preserve in all new case/report producers. |
| C122 | Partial | N classification/semantic registries and exact join tests exist. | Versioned reviewed UNSPSC/CIIU/CPC/COICOP/HS/DIVIPOLA correspondences for each advertised calculation; broad/related cannot authorize monetary allocation. |
| C123 | Partial | H/I separate published/context measures; C customer records; M scenario evidence class. | Metric-wide original unit/denominator/class inspection plus licensed-value boundary if a provider is enabled. |
| C124 | Partial | M decimal units/origins/validity/formulas/sensitivity tests pass. | Integrated private source/input/save/report/restart and editable scenario comparison; no assumed household statistical validation. |
| C125 | Partial | G one stage per request; I closed capability recipes. | General intent/capability applicability planning across packs; bounded fanout and live proof for each enabled decision. |
| C126 | Verified | A/C tenant private terms/evidence are separated from public lookup/cache; no public BFF case reads. | Test K/L/M and later private integrations across tenants; existing guarantee cannot be presumed for new endpoints. |
| C127 | Partial | A/S retain evidence and clean scratch with terminal/restart tests. | Final integrated success/error/cancel/crash run receipts for every newly added producer; lawful retained-data lifecycle separately. |
| C128 | Partial | G/N semantic/schema/integrity failures fail closed for supported projections. | Full new-source/scheduled-path drift quarantine and affected-product acceptance; no stale success after rights/meaning failure. |
| C129 | Partial | C explicit source refresh reopens decision and deduplicates a follow-up task. | L scheduled source/policy changes, actual inbox acknowledgement, complete-revision-only removals. |
| C130 | Partial | G bounded requests/storage and L bounded no-paid-provider run policy. | Attributable customer/source/model usage, actual resource measurements and pricing policy; no hidden fees/fanout. |
| C131 | Verified | A/B/J retained export binds scope/cutoff/identity/evidence/missingness and hashes. | New scenario/repeated report content and authorization round-trip; not a claim of all planned report types. |
| C132 | Verified | B/J distinguish request/render/retention/download and preserve artifacts across restart. | Current worker/deployment and new producer verification; `ready_for_review` is not regulatory release. |
| C133 | Verified | A/B/R actual source acceptance, empty home without invented activity; fixtures stay in test-only paths. | Audit final seed paths and acceptance records before deployment; no synthetic fixture promotion. |
| C134 | Partial | I/N typed adapter/capability registries and fail-closed schemas. | Demonstrate one additional accepted source promotion through those contracts without executing metadata instructions. |
| C135 | Partial | A/B preserved frozen R1 and existing routes. T is changing now. | Complete final producer/consumer snapshots, rollback/migrations and bookmarked-route backward acceptance. |
| C136 | Missing | Proposed targets/Q and source coverage counts exist; no declared participant/task commercial relevance study found. | Measure relevance, missingness, completion, latency and attributable cost on real authorized scenarios; record participant mix and unresolved coverage. |

## Screen-by-screen implementation and acceptance

The plan's routes are proposals. Existing aliases are acceptable when the entire
specified interaction works and old bookmarks survive. A screen composed inside
another route still needs the same permissions, persisted output, keyboard/mobile
flow, loading/empty/error/partial/stale/interrupted states and actual evidence.

| ID | Status | Current surface/evidence | Work needed for specified screen acceptance |
| --- | --- | --- | --- |
| S01 | Partial | `/`, R home contains three supported entrances and corrected capability/session copy. | Final real entry-to-task and current-session browser acceptance across roles. |
| S02 | Partial | K CustomerAccess and membership foundations in progress; no accepted onboarding journey. | Role/purpose/organization creation, invite expiry/denial and first-task guidance with actual OIDC. |
| S03 | Partial | `/` shows actual recent work; `/review-queue` lists authorized owned/assigned work with evidence gaps, overdue tasks, immutable scope and acknowledgement. | Role-specific returning/empty-state browser acceptance and unified run/change queues. |
| S04 | Partial | R command dialog is navigation/search handoff. | Typed authorized results across all specified kinds and private deep-link/selection recovery. |
| S05 | Partial | `/screening` and `/suppliers`, E ranked source discovery. | Full representative current name/NIT/ambiguity/spelling/failure set and browser acceptance under new auth. |
| S06 | Partial | X adds /identity with selected-case handoff, source comparison, explicit proposal/review, conflicts, history and operation recovery. | Actual browser role/tenant denial, competing mappings, stale source/re-review and recovery acceptance with retained receipts. |
| S07 | Partial | `/screening` profile tabs and relationship handoff, E/F. | Complete directory-only/covered/ambiguous overview and review reopen with permitted next action. |
| S08 | Partial | U exposes published policy selection with retained source/freshness/reviewer rules and exact source-subset execution. | Actual authenticated policy/check journey, failure-only retry and per-source live exceptional states. |
| S09 | Partial | C/D case check review fields. | Dedicated finding context, identifier/evidence comparison, escalated queue and independent reviewer actual tasks. |
| S10 | External gate | Company financial tab and N finance primitives. | Approved comparable filings, basis selector and actual missing/restated/incompatible examples. |
| S11 | External gate | Procurement tab/source lookup and G buyer records. | Approved company-party join, record inspector and safe totals with actual partition proof. |
| S12 | Partial | RelationshipGraph with source primitives. | Reviewed dated graph+equivalent edge table+timeline, synchronized selection and no inferred identity edges. |
| S13 | Partial | `/work` portfolio UI and L actual local retained portfolio/batch receipt exist. | Full add/remove/tag/assign/due/watch customer-session/browser/restart acceptance. |
| S14 | Partial | L typed batch preview API/state in progress. | Safe file intake/column mapping, row errors/duplicate correspondence, cost/policy preview and explicit execution confirmation. |
| S15 | Partial | `/work` item state and L actual local one-success/one-duplicate batch preserve the same revision and one usage entry. | Actual partial-failure/cancel/retry/worker-crash/browser export acceptance; a completed duplicate batch does not prove every recovery path. |
| S16 | Missing | No versioned conditional KYB request screen. | Form template editor/purpose/version/expiry, actual authorized send as distinct action. |
| S17 | Missing | Team invite UI is not a counterparty submission portal. | Scoped external session, draft/upload/attestation/submission receipt and expiry/revocation/failure flows. |
| S18 | Missing | Case notes/evidence records exist; no document intake/extraction review. | Safe uploads, origin/extraction/corroboration review, exact page locators and missing-document task links. |
| S19 | Partial | `/markets`, H/I recipes and territory selectors. | Unified question/population/geography/required-input answerability builder and saved brief journey. |
| S20 | Partial | `/markets` territory panels. | Current real metrics/cell evidence, relevant geography-only rendering and durable brief. |
| S21 | Partial | TerritoryComparison and DecisionTerritoryComparison. | Two genuine compatible territories, explicit incompatibility, table/chart parity and retained report. |
| S22 | Partial | SurveyExplorer/published cells/digital brief, H. | Every supported topic/cohort/domain/missing-estimate/interval journey; metadata stays a lead. |
| S23 | Partial | I approved recipes with sector contexts. | Supported agriculture/tourism/procurement briefs with exact source-stage distinctions, complete retained output. |
| S24 | Partial | `/scenarios` M in progress. | Actual private preview → persisted version → report/reopen; editable assumptions/sensitivity and scenario comparison. Household remains gated. |
| S25 | Partial | `/investigations`, DecisionMissionWorkbench and P tools. | Visible approved bounded plan, cost/limits, unsupported subquestions and plan persistence. |
| S26 | Partial | InvestigationWorkbench declares a temporary tab-local dossier. | Durable execution/run stages, cancellation/reconnect and evidence attachment with coordinated table/timeline/map/graph. |
| S27 | Partial | `/cases`, D cursor-backed private list. | All subject/owner/review/freshness filters, assignment and stable full-library selection/deep links. |
| S28 | Partial | C/D versioned case editor/review/history accepted for baseline paths. | Complete alternatives, review submission/reassignment/expiry/policy workflow; new auth and work-kind acceptance. |
| S29 | Partial | D reports and V managed exact-version shares provide verified artifacts, expiry/revocation and explicit full-content acknowledgement. | In-app readable version viewer, affected/superseded states, field-level redaction and live receiver acceptance. |
| S30 | Partial | L/W provide policy/frequency/freshness/owner watches, actual local sensor/job execution and retained last-success/source revisions. | Deployed continuous scheduler and authenticated browser exceptional-state/recovery acceptance. |
| S31 | Partial | C change tasks; L deduplicated changes in progress. | Before/after evidence inbox, assigned acknowledgement/reopen and delivery state with actual meaningful change. |
| S32 | Partial | `/sources`, N resource/ontology workbench. | Current exact coverage counters, supported-question distinction and filter acceptance after new packs. |
| S33 | Partial | R shared inspector, source details and G buyer drawer. | Complete used-field lineage/license/freshness/rights view for all claim types; no raw personal data; uniform keyboard return. |
| S34 | Partial | Source pipeline/ops tools exist, N; no complete customer-safe operations studio. | Admin-only run/schema/budget/semantic/live gates, promotion/quarantine/rollback with actual receipts. |
| S35 | Partial | N meaning/join registries and tests. | Admin review UI for unit/grain/universe/crosswalk/partition evidence, versioned approve/reject and impact. |
| S36 | Missing | Protected APIs exist; no complete customer integrations settings surface. | Service accounts, signed webhook subscriptions/logs, CRM/ERP mappings and revocation with actual provider/receiver acceptance. |
| S37 | Partial | `/team`, K in progress. | Real invitations/role lifecycle and explicit permission/service-account management; self-escalation and revoked access tests. |
| S38 | Partial | U adds PolicyWorkspace list/draft/test/publish/history, exact case application and operation reconciliation. | Actual browser author/reader roles, invalid configuration, publish conflict, uncertain transport recovery, application and review journeys; fuller policy review routing/priority queue. |
| S39 | Partial | L usage receipts in progress; Q measured targets/procedures. | Customer consumption/retry/provider-cost display, quotas/budget controls and actual measured acceptance. |
| S40 | Missing | Error components/trace IDs and operational health exist separately. | Customer-safe support/health/incident/feedback screen with scoped recovery and no infrastructure secret leakage. |
| S41 | Partial | `/customers`, A/G actual SECOP query and drawer. | Complete offering/channel/industry scope, qualification handoff, all three actual stages and new-session responsive acceptance. |
| S42 | Partial | `/suppliers`, E/B actual explicit candidate shortlist. | Actual capability evidence/checklist and chosen supplier-only relationship handoff with private quote isolation. |
| S43 | Partial | G customer scope fields and explicit year/stage/public phrase. | Explicit buyer-industry/channel answerability, offering versions and full confidential/public separation on saved/repeated work. |
| S44 | Verified | A/G real row drawer, native IDs/status/dates/receipt, allowlisted source URL, keyboard close/focus return. | Reverify final viewport/keyboard integration; do not infer open-tender status. |
| S45 | Partial | C/D opportunity work nested in `/cases`, baseline transitions/persistence. | Stable exact case link, complete requirements/fit evidence/task review and customer-role actual journey. |
| S46 | Partial | C/D supplier shortlist persists; candidates rendered as details with compatible quote assessment. | Specified side-by-side comparison, actual compatible/incompatible quotations, selected-company private handoff and all empty/error/reload states. |

## Concrete remaining work and external decisions

Engineering can continue without inventing source access or customer evidence:

1. Finish and accept K/L/M end to end, including API/BFF contracts, session
   revocation, leases, real worker schedule, migrations/recovery, report content
   and genuine declared scenario input. Add an explicit acceptance record tied
   to the integrated commit. Do not label the identity provider connected before
   an actual authorization-code flow succeeds.
2. Finish home/review queues, typed global search, recoverable drafts, case
   filters/deep links, side-by-side shortlist comparison, policy governance and
   an evidence/version-bound feedback/support workflow. These are product gaps,
   not external-provider blockers.
3. Implement tenant-private lists, managed report sharing/revocation, lawful
   lifecycle/offboarding/holds, typed ownership declarations and identity-link
   adjudication. Existing notes/quarantine or source selection do not substitute.
4. Build customer API credentials and signed bounded webhook delivery; then
   integrate an authorized receiver. Internal Dagster callback HMAC does not
   meet customer delivery requirements.
5. Build safe document/KYB request/submission/extraction infrastructure before
   activating external collection. This requires actual purpose/rights/security
   review and delivery/scanner operation, but those gates do not prevent clean
   contracts, lifecycle and denied-state implementation now.
6. Complete durable investigation planning/run state and synchronized evidence
   workbench using the existing stack. The current transient lookup dossier
   does not fulfill resumable investigations.
7. Implement the missing source operations/meaning review and dependency-impact
   workflows, then prove one additional source pack through access → semantics →
   exact join → projection → customer result → persistence. Do not promote all
   known metadata resources because one projection passes.
8. Perform final keyboard/responsive/accessibility, all private isolation,
   rollback, secrets/supply-chain, latency/load/cost and actual off-host restore
   checks on the promoted build. Then reconcile/push/merge with main and verify
   the deployed version. Git integration itself is not a product acceptance test.

External/source/customer inputs remain explicit gates: live customer OIDC
configuration; rights for commercial/private providers and uploaded customer
documents; approved financial/procurement/certificate/ownership mappings; valid
microdata sampling and uncertainty design; an authorized webhook/CRM receiver;
privacy/source-rights/incident disposition; and representative genuine customer
tasks and human usability evaluation. Neither a synthetic positive record nor a
self-issued validation flag can satisfy these gates. Availability of Pegasus
must be checked live; the September 11 `NotReady` observation is historical.

The audit did not find evidence establishing all requirements or screens. The
full objective therefore remains active. This document must be updated as
evidence changes; it is not permission to stop at the already accepted subset.

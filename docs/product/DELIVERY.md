# Delivery direction and validation plan

September 11: [FINAL_PRODUCT_PLAN.md](FINAL_PRODUCT_PLAN.md) refines the sequence
below after the global benchmark. The immediate executable addition is governed
by [BUYER_DISCOVERY_CONTRACT.md](BUYER_DISCOVERY_CONTRACT.md): source-local
purchasing discovery, inspection and atomic private case evidence. Report,
monitoring and production gates remain distinct; no queued work or source
inventory count substitutes for their acceptance.

## Delivery rule

Ship complete **scoped** workflows. The destination is the full product described
in this specification; a release need not include every advanced feature. A
source becoming known, a route returning 200, a report request returning 202, a
ready pod or a passing unit suite is not completion of a customer journey.

Retain the working React/FastAPI/source-state/Dagster stack. First integrate
the existing services into a durable result path, then broaden source packs and
repeated workflows. Do not restart the platform to obtain different UI chrome.
Do not wait for universal semantic approval before offering reviewed questions.

## Release phases and dependencies

| Phase | Scope and reusable work | Exit gate | Explicitly not claimed |
| --- | --- | --- | --- |
| F — Work foundation | Capability-to-workflow registry; shared case/evidence UI contract; role-aware navigation; truthful home/search/source states; real session and minimal organization/user invite, role, expiry and revocation lifecycle | A real supported question routes to the correct capability, with preserved subject/scope and no private-data leakage; R002 invite/access flow works | New source coverage, full commercial tenant lifecycle or generated reports solely from UI work |
| C — Corporate review v1 | Company selection → supported public checks → structured evidence → case review → durable scope-limited report; basic private portfolio membership, tags and assignment | Genuine authorized subject and case; exact source evidence; review and export; artifact/case reopen after restart; failed source remains explicit | Comprehensive compliance, private KYB automation, full financial dossier or every corporate registry |
| M — Market evidence workspace | Existing GDP/sector/context packs plus published consumer/time-use/spending panels; comparable shortlist and saved brief | Two real compatible territories and one real consumer question; denominators/periods/gaps correct; persisted cited report | True market demand, causal opportunity score, municipality estimates absent from source or unvalidated forecasts |
| W — Repeated work | Extend C's basic portfolios with batch intake/item state, watches/diffs, alert handling, API/webhook delivery and usage | Real authorized small portfolio; restart/resume; meaningful change and acknowledgement; no double billing or cross-tenant result reuse | Large-scale SLA, transaction monitoring or autonomous regulatory reporting |
| X — Coverage and advanced products | Independently approved screening sources; KYB/declarations/documents; corroborated ownership; richer procurement/financial joins; scenarios; validated microdata/forecasting | Per-capability source/rights/semantic tests plus relevant end-to-end customer journey | Every advertised competitor service or every known source automatically approved |
| Customer release — separate gate | Customer authentication, tenant lifecycle, legal/source/privacy disposition, security and measured service envelopes; recovery/support commitments | All applicable R077 gates and chosen-scope UAT signed off, with clear commercial coverage and service terms | Production readiness while backups/governance remain intentionally deferred |

C is deliberately public-evidence scope. If mandatory information is unavailable,
the valid result is **needs information**, with a saved manual follow-up task.
Private document collection/supplier invitations are not offered until their
actual X-stage paths pass privacy, authorization and persistence acceptance.
An unavailable mandatory check cannot be bypassed by clicking “approve.”

F → C's durable evidence/report infrastructure → W. M's read-only packs can be
developed alongside C, but saved M reports depend on the same durable pipeline.
X is a set of independently gated extensions, not one massive final rewrite.
Customer production release is orthogonal to feature breadth and cannot be
inferred from completion of F/C/M/W.

## First implementation backlog

The next engineering branch should implement **one complete durable corporate
review and one durable market brief** before expanding visual surface area.
Choose a genuine authorized acceptance case rather than fabricating a customer.

| Work package | Existing implementation to extend | Requirements / screens | Verification |
| --- | --- | --- | --- |
| WP1. Capability binding | Producer recipe/survey registries, ontology reads and typed API | R004,R041,R065,R069,R072; S04,S19,S25,S32 | Supported-question discovery distinct from catalog metadata and exact output identity preserved |
| WP2. Structured case evidence | P05 case state and existing case UI | R007,R049,R054–R056; S27,S28 | Genuine case read-back, cross-tenant denial, cursor paging and idempotent uncertain-write reconciliation |
| WP3. Narrow report producer binding | P18 report verification/templates, P21 report sensor, API and private BFF | R051–R053; S29 | Approved survey/recipe/company evidence flows through queued → rendered → retained → authorized download after restart |
| WP4. Counterparty review composition | Company discovery/profile, scoped OFAC/UN, evidence inspector | R009–R013,R017–R021; S05–S09,S13 | Selected source candidate stays the subject; missing finance/failed list remain explicit; reviewer records scoped outcome |
| WP5. Market workspace composition | Existing territorial/survey/decision workbenches | R033–R038; S19–S23 | Real comparison and cohort brief; filter applicability explicit; no unsupported demand claim |
| WP6. Work-first shell and onboarding | Existing AppShell/router/Radix primitives and P05 authorization | R001–R006,R073,R076; S01–S04,S37,S40 | Role-specific usable navigation, no dead actions, keyboard/narrow-screen flow and real session lifecycle |
| WP7. Portfolio batch/watch expansion | Extend WP4's C-stage R012 membership with P05 additive state + P21 execution, shared source revisions | R012,R057–R064,R075; S13–S15,S30,S31,S36,S39 | Bounded queue, persisted per-item results, changed-evidence alert and actual delivery receipt |
| WP8. New source pack factory | P01/P04/P07/P09/P12 contracts and existing deployment promotion | R065–R072,R079; S34,S35 | One additional source adds a reviewed capability without a new top-level navigation entry or global flag change |

WP1–WP3 are the highest-leverage product gap, not a new graph database. WP4/WP5
reuse them. UI component work can proceed in parallel only after contracts and
ownership are agreed. The producer owns semantics; API owns validation and
authorization; frontend owns presentation, not reinterpretation of source fields.

## Ownership and parallel work

| Workstream | Accountable decision | Disjoint implementation boundary |
| --- | --- | --- |
| Product/domain | Buyer task, evidence needed, supported/unsupported promise | Requirements, template scope, usability scripts and acceptance decisions |
| Source/statistical | Meaning, units, population, identifiers and valid joins | Source adapter/projection and evidence tests |
| State/workflow | Private ownership, lifecycle, idempotency and review | P05 models/migrations/services and API operations |
| Reports/orchestration | Verified report/run lifecycle and retained artifacts | P18/P21 producer bindings, worker paths and bounded execution |
| Frontend/design | Task flow, accessible presentation and evidence navigation | Typed UI screens, shared components and browser acceptance |
| Independent QA/security | What was actually accepted versus proposed | Real-source, isolation, restart, privacy and release evidence |

Do not let separate workers concurrently edit the same central ontology,
planner or API model. Agree producer contracts first and assign disjoint files.
AI workers can propose mappings and test cases, but cannot certify meanings by
agreement with each other or waive absent publisher evidence.

## Validation matrix

| Acceptance family | Required scenarios | Evidence retained |
| --- | --- | --- |
| Search/identity | Exact NIT, normalized name, ambiguous name, directory-only company, spelling suggestion, source failure and no match | Query scope, source identities/status, selected candidate and review; no bulk personal records |
| Screening | Actual source-listed organization where lawful; scoped no-match; ambiguous identity; source unavailable/stale | Publication/revision/date, matching method, per-source outcome and reviewer rationale |
| Market | Real territorial comparison, incompatible period/unit rejection, national-only filter, conditional survey denominator, missing estimate | Parameter contract, original cells/locators, comparison eligibility and exported claims |
| Cases/reports | Save/read-back, concurrent edit, queued/failed render, tenant-denied download, restart/reopen, refresh creates new version | Case/report IDs and versions, permitted evidence references, audit and artifact hashes |
| Batch/monitor | Duplicate input, per-row failure, cancellation/resume, unchanged source, actual source change, duplicate callback | Input-row mapping, run/item cursor, before/after evidence, notification/delivery/acknowledgement |
| Source expansion | Schema drift, changed meaning, duplicate key, disallowed join, upstream 429/outage, broken candidate generation | Source receipt, contract version, rejection reason, last-known-good proof and affected capabilities |
| UI/access | Keyboard and narrow layout, fresh account, denied role, token expiry, back navigation and meaningful empty states | Task completion notes, accessibility findings, actual browser/API evidence |

Where a genuine positive scenario is unavailable, report the untested case and
retain isolated rejection tests separately. Do not seed fake sanctioned entities,
fake customers or generated case activity into the live product.

### Quantitative targets to validate

- **North star:** supported decisions completed with evidence and a saved,
  reviewable result per active customer team—not dataset queries or charts viewed.
- **Usability:** at least 8 of 10 representative participants complete each
  launch task without an engineer; report task definition and participant mix.
  This is a proposed gate, not current customer validation.
- **Evidence correctness:** no unsupported claim in the accepted launch scenario
  set; all material numeric claims have resolvable source/assumption lineage.
- **Matching quality:** establish labeled precision/recall at a declared candidate
  limit, ambiguity rate and false-positive review effort. Do not set “100% accuracy”
  or substitute a few successful brand searches for a representative benchmark.
- **Latency:** evaluate cached indexed search p95 ≤3 seconds, warm bounded brief
  p95 ≤5 seconds and asynchronous acknowledgement p95 ≤2 seconds. Measure cold
  and warm paths separately; do not treat upstream task completion as acknowledgement.
- **Load:** begin with two interactive users plus one bounded background lane;
  record memory/CPU/disk/source requests and tail latency, then increase only
  after measurements. This is a test starting point, not a fixed hardware cap.
- **Cost:** meter cost per accepted workflow, cache reuse and failed-source
  retries before setting prices; track provider/model fees separately from compute.
- **Operations:** no cross-tenant disclosure, no unresolved duplicate write,
  cleanup after each terminal path, and verified restore before production claims.

## Customer research before visual polish freezes

Recruit authorized procurement/compliance and strategy/commercial participants.
Do not send outreach or collect private records merely because this plan names
research tasks. Each participant should supply an allowed real task and explain
the existing manual process, required sources, decision authority and expected
report. Observe where they need additional information rather than asking whether
they like a dashboard.

Test six questions: can they choose the right company; distinguish a source
failure from no match; explain a survey denominator; understand a market proxy;
find the evidence behind a relationship; and finish/reopen a decision record?
Record task time, critical mistakes, abandoned steps, missing coverage and what
would have to change before they pay. Do not infer willingness to pay from
competitor feature lists.

No validated customer interviews or competitor authenticated trials were
performed for this planning change. Buyer priority and pricing remain hypotheses.

## Risks and explicit decisions

| Risk | Product response / trigger |
| --- | --- |
| Breadth produces another empty shell | Do not expose a primary action before its persistence/provider path works; deliver vertical task slices |
| Marketing source counts imply universal coverage | Publish separate discovery, reviewed projection, supported question and live workflow denominators |
| Government source outage/drift | Visible freshness/partial states; bounded retry; staged generation; no silent replacement |
| PEP/judicial/name inference causes harm | Source/subject-specific review, correction and no automated guilt/clearance; gated lawful scope |
| Statistical context becomes invented demand | Separate proxies, published estimates and scenario assumptions; require compatible inputs |
| New sources require endless custom UI | Typed capability/view binding and reusable packs; new shape only through reviewed code |
| A graph becomes decorative or misleading | Table-first filtered edges with dates/type/evidence; graph is a view, not a truth engine |
| AI creates plausible unsupported claims | Closed tools, source-bound outputs, deterministic checks, review and explicit unanswered questions |
| Home hardware fails or private data grows | Measured queues/resource limits; retain current pilot boundary; recovery/private-data gates before customer production |
| Plan is mistaken for delivered software | Target IDs and release-specific acceptance; no new UI/runtime deployment in this documentation change |

## Definition of a complete plan versus complete product

This package defines direction, evidence-based competitor comparisons, customer
jobs, 40 target screens, 80 requirements, future-source lifecycle and release
acceptance. It is intentionally comprehensive enough to guide engineering and
design, but is not pixel-perfect UI, an executed roadmap, customer validation,
source licensing, legal approval or a completed commercial platform.

The immediate implementation decision is to complete the durable case/report
path around current valid data and redesign the task surfaces around it. More
sources should follow the same capability path. No raw data, competitor bundle,
credential, new paid service, cluster mutation or deployment belongs to this
planning commit.

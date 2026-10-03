# Product requirements and acceptance

## How to use this register

All rows describe target requirements, including extensions to existing code.
None is marked complete merely because it appears here. Delivery phases are F
(foundation), C (counterparty workflow), M (market breadth), W (repeatable work)
and X (advanced/regulated expansion). Each is mandatory for its stated release
unless an explicit scope decision removes that feature from the release.

Screen IDs refer to [the screen specification](SCREENS.md). Source IDs refer to
[competitive research](COMPETITIVE_RESEARCH.md). Acceptance must include real
source-backed results where a data capability is claimed. Isolated negative
tests may use altered inputs, but synthetic records must never populate the
customer environment. Performance targets are proposed evaluation thresholds,
not measured SLAs.

## Workspace and shared work

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R001 | Enforce tenant and principal isolation on every private read/write/export | S02,S37 / F | Other-tenant case, artifact, query and document IDs return no data; revoked access stops working |
| R002 | Onboard an organization and invited users without shared administrator tokens | S02,S37 / F | Invite, expiry, role assignment and revocation complete through real authentication; credentials never enter client logs |
| R003 | Make home task-oriented with real recent work and reviews | S03 / F | First-run and returning-user tasks work without fake alerts, counts or hardcoded example companies |
| R004 | Group universal search by result kind and permission | S04 / F | Company, territory, supported question, case and metadata results have distinct actions; private results are tenant-filtered |
| R005 | Preserve scope, selection and recoverable drafts across navigation | S04,S26,S28 / F | Back, refresh, expired session and reconnect do not silently lose accepted work or alter the selected subject |
| R006 | Use consistent Spanish business terminology and locale formatting | All / F | Units, COP scale, dates, unknown values and source originals render consistently; no ambiguous “billions” labels |
| R007 | Give each decision a durable case with owner, scope and status | S27,S28 / C | Save, read back, restart and reopen a genuine authorized case; schema migrations preserve earlier versions |
| R008 | Audit material actions with actor, tenant, timestamp and version | S09,S28,S37 / C | Selection resolutions, review decisions, exports, policy changes and access changes have attributable immutable events |

## Identity and counterparty intelligence

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R009 | Provide bounded, general name/NIT discovery with explained ranking | S05 / C | Exact identifiers, accents, legal-name tokens, ambiguity, spelling suggestions and source failure tested without brand-specific aliases |
| R010 | Resolve identity independently of retrieval and risk review | S06,S09 / C | Conflicting source records remain visible; a name similarity never creates an automatic canonical merge |
| R011 | Preserve every candidate's source identity, revision and identifier validity | S05,S07 / C | Selected candidate retains original source key/NIT namespace/DV disposition; checksum validity never says RUT verified |
| R012 | Maintain tenant-private portfolios and business relationships | S13 / C | Add/remove/tag/assign counterparty without changing global public identity or exposing another customer's membership |
| R013 | Build a company overview from supported evidence and explicit gaps | S07 / C | Directory-only, financially covered and ambiguous companies all yield useful accurate views; zero-filled dossier prohibited |
| R014 | Compare financial filings only under approved accounting/period contracts | S10 / X | Currency, scale, filing basis, restatement and missing-period rules validated; ratios reject incompatible inputs |
| R015 | Bind procurement to explicitly validated buyer/supplier relationships | S11 / X | Exact partition join proof, cardinality and unmatched records retained; contract values are not presented as payments or revenue |
| R016 | Give every relationship a type, direction, dates, source and review status | S12 / X | Each edge opens evidence; proposed/rejected links distinct; graph and edge table contain the same scoped relations |

## Screening and decision review

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R017 | Define versioned check policies by purpose, subject and jurisdiction | S08,S38 / C | Required/optional/not-applicable sources, freshness and reviewer rules are visible before execution; policy version retained |
| R018 | Keep finding, no-match, not-checked, error, unavailable and ambiguous separate | S08,S09 / C | Positive, scoped negative, source outage and ambiguous-identity scenarios cannot collapse to a green overall clearance |
| R019 | Preserve source-by-source evidence, revision, timestamps and interpretation | S08,S33 / C | A report can show exactly which source version was checked for which subject; hash alone not called authentication |
| R020 | Record analyst disposition and supervisor escalation | S09,S28 / C | Rationale, permission and exact subject/list/version scope required; rejected match is not a global whitelist; later evidence can reopen review |
| R021 | Reuse successful checks and retry only allowed failed checks | S08,S15 / C | Reuse pins subject/policy/source scope/revision/freshness; retry retains receipts and obeys published usage policy; no blanket stale screening |
| R022 | Support tenant-owned private lists without global leakage | S13,S38 / X | Imported list content, matches and logs remain tenant-scoped; removal/purpose expiry honored |
| R023 | Add broader screening only with source-specific access and matching evidence | S08,S34 / X | Each PEP/judicial/disciplinary/fiscal/media capability independently accepted; unavailable provider cannot be advertised as connected |
| R024 | Separate identity confidence, policy priority and final business disposition | S09,S38 / X | Scoring formula/inputs/version explainable; missing data not zero risk; no unvalidated probability or automated legal verdict |

## KYB, declarations and documents

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R025 | Version conditional KYB templates and purpose notices | S16 / X | New/update flows preserve requested fields, notice and policy version; later edits do not rewrite submitted forms |
| R026 | Deliver expiring, revocable counterparty requests with receipts | S16,S17 / X | Actual send/delivery state distinct; expired/revoked link denied; submission replay does not duplicate records |
| R027 | Keep origin, extraction and corroboration as separate dimensions | S17,S18 / X | A reviewed declaration retains its declared origin; extracted/corroborated/disputed status never silently makes it an official registry record |
| R028 | Process uploads safely and bind extracted fields to exact document evidence | S18 / X | File allowlists, size caps, malware handling, page locators and low-confidence/manual review; no cross-tenant document cache |
| R029 | Request missing evidence as a tracked task | S07,S18,S28 / C/X | Owner, due date and completion receipt exist; “request documents” hidden until an actual request path is supported |
| R030 | Represent declared ownership with corroboration and as-of dates | S12,S18 / X | Ownership totals/incomplete chains visible; declared beneficial owner not claimed as a verified public-register fact |
| R031 | Restrict natural-person/sensitive data by purpose and authorized workflow | S17,S18,S37 / X | No general people-search launch; necessary access, consent/other basis and retention review recorded before enabling scope |
| R032 | Support correction, tenant offboarding, expiry, deletion and relevant holds | S18,S28,S37 / C/X | Managed artifacts/caches/indexes/links honor lifecycle from first private case; offline downloads cannot be recalled and must be disclosed |

## Territory, consumer and sector analysis

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R033 | Begin with a supported business question and explicit geographic scope | S19 / M | No silent alphabetical department; national-only capability cannot accept a municipal filter as if supported |
| R034 | Compare only compatible dimensions, units, periods and populations | S20,S21 / M | Misaligned GDP, value-added, IPC, labor and survey examples are rejected or displayed separately without false ranking |
| R035 | Expose economic structure and public territorial context as reusable packs | S20,S23 / M | Sector composition, population, labor, poverty and business activity cite exact approved projections and missingness |
| R036 | Expose published consumer/culture/reading/time-use estimates as answers | S22 / M | Cohort, denominator, period, domain, unit and interval visible; metadata hits cannot produce numerical estimates |
| R037 | Preserve distinctions in agriculture, prices, tourism and purchasing | S23 / M | Crop production ≠ demand; RNT cohort ≠ active stock; buyer sector ≠ product category; historical SIPSA not live quotes |
| R038 | Label geographic/proxy/context limits adjacent to every claim | S20–S24 / M | No national-average backfill into a missing municipality; no named-person inference from survey aggregates |
| R039 | Provide transparent assumption-based scenarios and sensitivity | S24 / X | Sourced inputs and assumptions distinct; formulas dimensionally valid; blank required input blocks output |
| R040 | Gate microdata estimation and forecasts behind statistical validation | S22,S24 / X | Weights/design/denominators/privacy rules tested; forecast backtesting and uncertainty precede feature activation |

## Investigation and execution

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R041 | Map questions to closed supported capabilities and show unsupported parts | S25 / C/M | Query phrasing cannot activate arbitrary SQL, an unapproved join or a data source merely found in the catalog |
| R042 | Preview execution limits and costs before expensive work | S25,S39 / W | Row/byte/time/source/model budgets explicit; exceeding budget pauses or stops predictably without silent expansion |
| R043 | Persist run stages, per-source outcomes and cancellation | S15,S26 / W | Worker restart/reconnect resumes or safely terminates; UI progress comes from receipts, not timers |
| R044 | Give table, timeline, map and graph a synchronized evidence selection | S12,S26,S33 / X | Selecting any result opens the same evidence identity; filtered-out rows do not leave misleading stale highlights |
| R045 | Treat outside documents, webpages and metadata as untrusted content | S18,S26,S34 / F/X | Embedded instructions cannot change host allowlists, execute tools, leak credentials or approve semantics |
| R046 | Bind machine-written claims to actual typed observations | S26,S29 / X | Unsupported number/entity/relationship removed or marked unanswered; cited text is checked against its source locator |
| R047 | Accept private business inputs without contaminating shared public results | S18,S24,S36 / X | Tenant file/CRM inputs can support approved analysis; private-derived cache/results never reused across tenants |
| R048 | Retain needed evidence/results and reconcile disposable scratch on every exit | S26,S40 / C/M | Terminal/restart cleanup tested; durable checkpoints, staged candidates and evidence kept separately; abrupt kill uses bounded reconciliation |

## Cases, reports and collaborative decisions

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R049 | Attach structured source evidence to cases, not only free-text notes | S28 / C | Case evidence references resolve to permitted immutable revisions; analyst comments are labelled as comments |
| R050 | Persist an explicit decision, rationale, alternatives and review state | S28 / C | Transitions, conditional expiry, escalation/reassignment and approvals auditable; scope change resets review; required missing evidence prevents unconditional approval |
| R051 | Complete report request → execution → verified artifact → download | S29 / C | A 202 queued response is not success; real HTML/PDF or supported format downloads after restart with exact evidence |
| R052 | Version and reproduce reports without mutating old conclusions | S29 / C | Source refresh creates new version; old report and cut-off remain unchanged; affected/superseded flags explicit |
| R053 | Share/export only authorized fields, evidence and report versions | S29,S37 / C | Managed share expiry/revocation enforced; authorized offline exports cannot be recalled; export audited/redacted; download is not server persistence |
| R054 | Provide assignments, review queue and optimistic edit conflict handling | S03,S09,S28 / C | Two reviewers cannot silently clobber each other; notifications and assignments reference the correct version |
| R055 | Search and paginate the complete authorized case library | S27 / C | Cursor-backed paging, stable sorting and filters; current first-50 limitation removed without unbounded loading |
| R056 | Preserve uncertain-write reconciliation and idempotency | S15,S28,S29 / F/C | Network loss after submission is reconciled by operation ID; retry cannot create duplicate cases, charges or report requests |

## Batch, monitoring and integration

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R057 | Validate batch rows before execution and show an exact scope preview | S14 / W | Row errors, duplicates, original-row correspondence, limits and policy selection visible before confirmation |
| R058 | Track each batch item independently under a shared bounded run | S15 / W | Partial failure/cancel/restart retain completed items; input dedupe never silently merges distinct identities |
| R059 | Define monitoring by subject/query, policy, frequency and freshness | S30 / W | Watch has owner, last success, next due and source revision; schedule existence alone does not say active |
| R060 | Detect evidence changes and link affected cases | S31 / W | Removal only between complete comparable accepted revisions; partial/truncated/outage absence is unknown; source/policy changes separate |
| R061 | Deduplicate, assign and acknowledge meaningful alerts | S31 / W | Same change produces one logical alert; acknowledgement/reopen history retained; no noisy unchanged-data notification |
| R062 | Deliver signed, scoped webhooks with receipts and bounded retries | S36 / W | Receiver verifies signature/replay protection; allowlist/SSRF controls, attempt log, revocation and dead-letter path tested |
| R063 | Provide a versioned customer API over the same policy/evidence engine | S36 / W | API and UI results have consistent scopes, identity, pagination and error meanings; service accounts have least privilege |
| R064 | Add CRM/ERP/document integrations only through reviewed mappings | S36 / X | Connector authorization, mapping preview, resync/revoke and private-state boundaries accepted; no custom pipeline per customer required for supported integration |

## Source expansion and semantic trust

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R065 | Distinguish provider, resource, distribution, revision, field and capability | S32–S35 / F | Repeated exports/document-type memberships do not inflate unique coverage; exact identities remain traceable |
| R066 | Onboard sources through access, structure, meaning and live-product gates | S34 / W/X | A reachable endpoint or profiled sample cannot mark a source or product globally approved |
| R067 | Version every used unit, grain, population, classification and time basis | S35 / M/X | Source-title change or taxonomy drift cannot silently reinterpret retained facts; unknowns explicitly block affected computations |
| R068 | Approve joins at exact scope with runtime partition validation | S35 / X | Cardinality, collisions, temporal validity, duplicates and unmatched rows tested; no generic NIT/geography join assumption |
| R069 | Bind a capability to a typed output/view contract | S19,S25,S34 / F/M | New source enriches an existing safe view through reviewed configuration; metadata cannot inject executable UI or code |
| R070 | Enforce source budgets, refresh policy, backoff and allowed last-known-good behavior | S34,S40 / F/W | Transport-only fallback where specifically permitted; schema/meaning/rights failure never stale-success; broken generation never replaces accepted index |
| R071 | Track downstream impact of revisions and withdraw affected capabilities | S34,S35 / W | Breaking change quarantines affected pack, flags dependent reports and preserves unaffected features/old evidence |
| R072 | Make completeness accounting explicit without false universal readiness | S32,S33 / F | Known objects, executable projections, supported questions and live-accepted workflows have separate counters and gap reasons |

## Nonfunctional and commercial requirements

| ID | Requirement | Screens / phase | Observable acceptance |
| --- | --- | --- | --- |
| R073 | Meet tested accessibility and responsive task completion | All / F | WCAG 2.2 AA target; keyboard, focus, contrast, table alternatives, narrow screens and human review tested |
| R074 | Establish per-workflow latency, concurrency and resource envelopes | S39,S40 / F/W | Proposed cached-search p95 ≤3s, warm brief ≤5s and async acknowledgement ≤2s tested separately from provider completion; publish measured scope only |
| R075 | Meter completed work, shared reuse, retry credits and source costs | S39 / W | Same logical retry not billed twice; cancelled/partial/failed work follows published policy; costs attributable to accepted runs |
| R076 | Secure account sessions, secrets, data transport and software supply chain | S02,S36,S37 / F | No bearer pasted by end customers, least privilege, redacted logs, dependency/image scan disposition and revocation tests |
| R077 | Require commercial source/privacy and operational release approval | S34,S37,S40 / Customer release | Applicable source terms, rights workflow, incident process and off-host recovery gates accepted before private-customer production claims |
| R078 | Support auditable product feedback and relevance evaluation | S09,S22,S40 / C/M | Users report wrong subject/meaning/missing source linked to exact evidence/version; feedback cannot auto-approve a mapping |
| R079 | Evolve APIs/contracts with migrations and backward-compatible readers | S34,S36 / F/W | Prior saved cases/bookmarks/reports remain readable; migration and rollback tested without raw-data blobs in Git |
| R080 | Define release acceptance by completed customer journeys | All / Every phase | Genuine input → source evidence → result → review/export/persistence where claimed; no test count, chart count or catalog count substitutes |

## Capability baseline to preserve

At the inspected baseline, ranked directory discovery, selected survey reads,
five bounded recipes and narrow organization-list checks have retained live
acceptance. Case state and report services exist but the complete customer
report journey remains unaccepted. The private BFF currently permits case/note
operations, not the entire target feature set. Report requests returning 202 and
stopped report sensors cannot be described as a functioning report product.
Generic agent, document search, metric execution and report-draft domains remain
separately degraded in the retained C2 receipt.

The implementation should reuse those services and close their integration gaps;
it should not introduce a second persistence, query or orchestration system to
make the roadmap look complete. Baseline evidence (`PRODUCT_DELIVERY_2026_09_09.md`, removed; see git history).

## Domain state model

### Proposed role boundaries

Map these responsibilities onto the existing authorization model with additive
migrations; do not assume these exact UI roles already exist.

| Role | Permitted work | Explicit boundary |
| --- | --- | --- |
| Viewer / decision reader | Read permitted reports and approved public context | Cannot run sensitive checks, edit evidence or issue decisions |
| Analyst | Create scoped runs/cases, annotate evidence and submit review | Cannot override source approval or silently approve their own high-impact case |
| Reviewer / decision owner | Review findings and record decisions under assigned policy | Cannot convert missing mandatory evidence into a completed check |
| Workspace administrator | Manage members, integrations, budgets and policies | Not automatically a data steward or licensed-source approver |
| Source steward | Review connector/projection/meaning changes in authorized operations scope | Cannot access customer-private dossiers solely because they manage public sources |
| Service account | Specific API operations and webhook scopes | No interactive administrator powers or blanket cross-tenant access |
| External counterparty | Complete its own scoped request and view its submission receipt | No workspace browsing, other submissions or investigator notes |

Use standards-based account authentication (OIDC-compatible integration) with
server-enforced tenant authorization and secure session lifecycle. Provider
selection is a later implementation decision; do not build a custom identity
protocol or expose the existing bootstrap token as customer login.
[OpenID Connect](https://openid.net/specs/openid-connect-core-1_0.html).

### Independent status dimensions

These are distinct dimensions, not one score:

| Dimension | Required meaning |
| --- | --- |
| Identity | Selected source observation; unresolved; reviewed same-entity; reviewed distinct; conflict |
| Source execution | Queued; running; completed; partial; failed; unavailable; not applicable; cancelled |
| Finding | No match within checked scope; candidate match; source observation; insufficient evidence |
| Review | Unreviewed; assigned; corroborated; rejected; needs information; superseded |
| Business decision | Draft; submitted; changes requested; approved under named policy; declined; expired |
| Freshness | Source publication time, observation period, retrieval time, last successful check and approved stale use |

State names can map to existing enums rather than duplicating them. Requirements
specify semantics; each migration must preserve current rejection and authorization
contracts. `No match` never means `not checked`; `approved supplier` never means
`certified legally compliant`.

## Customer journeys for acceptance

1. **Counterparty review:** search a real corporate subject; resolve ambiguity;
   run supported checks; handle one missing source; attach evidence; request
   review; issue a scope-limited report; reopen after restart.
2. **Directory-only subject:** find a real company lacking financial coverage;
   receive useful identity/coverage rather than an empty fake dossier; request
   additional data only through a working authorized path.
3. **Market shortlist:** choose two compatible territories, inspect economic and
   consumer context, explain missing/proxy values, save a brief and its assumptions.
4. **Consumer question:** choose a real published survey topic/cohort; distinguish
   unsupported metadata-only questions and incompatible denominators; export citations.
5. **Batch review:** validate an authorized list, preserve input-row correspondence,
   resume after interruption and review actual per-source failures.
6. **Change monitoring:** watch an accepted scope, detect a source-backed change,
   inspect before/after evidence and record acknowledgement without duplicate alerts.
7. **KYB completion:** counterparty submits a real authorized form/document;
   reviewer distinguishes declaration from corroboration and requests a correction.
8. **Investigation:** a supported question executes to evidence and a persisted
   result; unsupported portions remain unanswered, and scratch is cleaned.

Journeys 5–8 are not launch-complete just because earlier primitives exist.
Broader subject/source rights must be satisfied before collecting genuine inputs.
Until an authorized acceptance participant is available, record that gap rather
than seeding pretend customers or synthetic dossiers into the product.

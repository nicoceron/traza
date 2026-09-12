# Screens and interaction specification

September 11: the [final product plan](FINAL_PRODUCT_PLAN.md) refines navigation
and adds S41–S46 for commercial discovery, scope, record inspection, opportunity
cases and supplier shortlists. These are additive specifications, not assertions
that all 46 screens are currently implemented or deployed.

## Information architecture

These are target screens, not claims that routes are implemented. Preserve old
bookmarks with route aliases during migration; do not break existing public
read routes. Spanish screen labels are normative working copy. Screen IDs remain
stable even if paths change. Launch visibility is determined by tested capability
and role, not merely by the presence of a React component.

```text
Workspace selector · Search · Running work · Help · Account
│
├─ Inicio                 Your work, reviews and supported decisions
├─ Empresas               Search · My counterparties · Batch reviews
├─ Mercados               Territories · Sectors · Consumers · Scenarios
├─ Investigaciones        Plans · Runs · Evidence workbench
├─ Casos e informes       Decisions · Reviews · Versioned exports
├─ Monitoreo              Watchlists · Changes · Delivery history
│
├─ Explorar fuentes       Secondary, contextual coverage and methodology
└─ Administración         Roles · Policies · Integrations · Sources · Usage
```

Do not create one navigation item per publisher, dataset, ontology class or
source family. Government-source names belong in evidence/coverage and source
exploration. The customer chooses a job such as comparing markets, not “run a
Socrata connector.” Customer-level monitoring is distinct from infrastructure
monitoring in Dagster.

## Screen inventory

Phase codes match [delivery](DELIVERY.md): **F** foundation; **C** complete
counterparty journey; **M** market breadth; **W** repeatable work/monitoring;
**X** expanded regulated or advanced capabilities. Foundation and selected market
work can run alongside C once their dependencies are met.

| ID | Screen / proposed route | Main question and primary action | Output and required exceptional state | Phase |
| --- | --- | --- | --- | --- |
| S01 | Product entry / `/` outside workspace | What can I accomplish here? Start a supported task or sign in | Accurate capability summary; no fabricated customer metrics or “all sources” promise | F |
| S02 | Workspace setup / `/onboarding` | What does my team need? Select role, purpose, organization and first task | Created workspace and role; invitation expired/access denied states | F |
| S03 | Work home / `/w/:w/home` | What needs my attention? Resume a case or choose a decision template | Real drafts, reviews, runs and changes; empty workspace has guided actions, not fake cards | F |
| S04 | Global search / command dialog + `/w/:w/search` | Find which subject, question or saved item? Select a typed result | Groups: companies, territories, executable questions, cases, sources; no metadata result posed as an answer | F |
| S05 | Company discovery / `/w/:w/companies` | Which legal entity do I mean? Search name/NIT and narrow candidates | Ranked source observations with jurisdiction and freshness; partial, no-match and ambiguity states | C |
| S06 | Resolve identity / `/w/:w/resolve/:id` | Are these records the same entity? Accept/reject a proposed mapping | Versioned reviewed identity link; conflicts retained, no default merge | C |
| S07 | Company overview / `/w/:w/companies/:id` | What can we establish about this counterparty? Start/reopen a review | Concise facts, coverage and next action; no financials invented for directory-only subjects | C |
| S08 | Check plan and results / company `/checks/:run` | Which checks were performed? Run an allowed policy | Per-source pending/clear-within-scope/candidate/error/not-applicable; retry only failures | C |
| S09 | Match/finding review / `/w/:w/findings/:id` | Is this the same entity, and what does the source say? Record a disposition | Evidence, identifiers, dates, rationale and reviewer; cannot approve without authority | C |
| S10 | Financial profile / company `/financials` | What do comparable filings show? Choose period/filing and compare | Tables/trends with currency, scale and revision; missing/restated/incompatible filings explicit | C/X |
| S11 | Procurement profile / company `/procurement` | What source-backed purchasing activity is linked? Inspect contract | Approved supplier/buyer role and contract identifiers; unsupported supplier link cannot populate a chart | C/X |
| S12 | Relationship workspace / company `/relationships` | Why are these subjects connected? Inspect an edge/path | Graph plus equivalent edge table and timeline; proposed relationships visually distinct | X |
| S13 | My counterparties / `/w/:w/portfolios/:id` | Who is in our process and what is due? Assign, review or watch | Tenant-private portfolio with owner and next review; no global customer-membership exposure | C |
| S14 | Batch preparation / `/w/:w/batches/new` | Is this file valid and what will run? Map columns, preview cost and confirm | Row validation/deduplication plan; private preview, formula/unsafe-file protections | W |
| S15 | Batch execution / `/w/:w/batches/:id` | What completed and what needs attention? Retry/cancel/select row | Durable per-row status, bounded export and failure recovery; no aggregate “success” hiding failed rows | W |
| S16 | KYB request template / `/w/:w/kyb/templates/:id` | What information must the supplier provide? Version and send request | Conditional form, purpose, required documents and expiry; sending is a distinct confirmed action | X |
| S17 | External counterparty portal / `/requests/:token` | What must I provide? Save draft, upload, attest and submit | Accessible private form and receipt; expired/revoked token and upload failure states | X |
| S18 | Documents and declarations / case `/documents` | What was declared and corroborated? Review each field/document | Separate origin, extraction and corroboration fields; exact page evidence and missing-document tasks | X |
| S19 | Market question builder / `/w/:w/markets` | What decision, population and geography? Choose a supported pack | Scope with required inputs and answerability preview; no silent first alphabetical department | M |
| S20 | Territory profile / `/w/:w/markets/territories/:id` | What is this location's economic context? Inspect a metric or save brief | Economic structure/population/labor/business context; national-only data cannot inherit a municipal label | M |
| S21 | Territory comparison / `/w/:w/markets/compare` | Which locations differ on comparable evidence? Add comparator | Shared-scale table/plots, aligned or explicitly non-comparable vintages; no automatic false ranking | M |
| S22 | Consumer evidence / `/w/:w/markets/consumers` | What is known about this audience/topic? Select published cohort | Survey estimate panels for spending, culture, reading, time use and digital behavior; metadata-only result is a lead | M |
| S23 | Sector/question pack / `/w/:w/markets/packs/:id` | What does the supported evidence say about this sector? Run brief | Procurement/agriculture/tourism or later vertical pack using the same result shell; no source-specific new navigation | M |
| S24 | Assumption-based scenario / `/w/:w/markets/scenarios/:id` | What follows if these assumptions hold? Compare scenarios | Formula, eligible inputs, editable assumptions and sensitivity; missing denominators block calculation | X |
| S25 | Investigation planner / `/w/:w/investigations/new` | Can this question be answered? Review a bounded plan | Supported subquestions, sources, limits and cost estimate; unsupported parts remain explicit | C/M |
| S26 | Investigation run/workbench / `/w/:w/investigations/:id` | What evidence supports an answer? Inspect/add observations to case | Real stage status, evidence table/timeline/map/graph and cancellation; resumable partial results | W/X |
| S27 | Case library / `/w/:w/cases` | Where is the work we can reuse? Filter, assign and reopen | Tenant-private list by subject, decision, owner, review and freshness; meaningful empty state | C |
| S28 | Case and decision / `/w/:w/cases/:id` | What is our decision and its basis? Submit review or record decision | Versioned scope, observations, alternatives, rationale and actions; edit conflicts and reviewer separation | C |
| S29 | Report/version viewer / case `/reports/:version` | What exactly did we conclude then? Export/share within permissions | Immutable readable report plus evidence manifest; stale vs superseded distinguished | C |
| S30 | Watchlists / `/w/:w/monitoring` | What should be rechecked, when and why? Configure a policy | Counterparty/query watch definitions, next due and last success; source outage not a new adverse finding | W |
| S31 | Change inbox/detail / `/w/:w/changes/:id` | What changed and who must act? Compare and acknowledge | Before/after source evidence, affected decisions, assignee and delivery receipt; duplicate suppression | W |
| S32 | Source explorer / `/w/:w/sources` | What information is known and usable? Discover a resource or supported question | Distinct catalog/projection/product coverage counts; publisher/family/domain filters | F |
| S33 | Source detail/evidence inspector / `/w/:w/sources/:id` | What supports this fact and what is missing? Open source/revision | Source/distribution/revision, scope, license status, freshness and field lineage; no raw personal-data preview | F |
| S34 | Source operations studio / `/w/:w/admin/sources` | Can a new/revised source be promoted? Review, test and stage | Connector run history, schema diffs, budgets and deployment evidence; quarantine and rollback | W/X |
| S35 | Meaning/join review / `/w/:w/admin/semantics` | What does this field mean and which joins are safe? Approve exact scope | Versioned units, grain, universes, crosswalk and join proof; one sample never approves a whole source | W/X |
| S36 | Integrations/API / `/w/:w/settings/integrations` | How does our workflow connect to other systems? Authorize scoped integration | API credentials, webhook subscriptions/delivery log and CRM/ERP mapping; secret shown only on issuance | W/X |
| S37 | Team and access / `/w/:w/settings/team` | Who can see, run, review or export? Manage roles/invitations | Explicit permissions, service accounts and audit; cannot elevate own role illicitly | F |
| S38 | Policy studio / `/w/:w/settings/policies` | What checks and review rules apply? Version/test/publish a policy | Required sources, freshness, review routing and explainable scoring when validated; no silent threshold changes | C/X |
| S39 | Usage and plan / `/w/:w/settings/usage` | What will this cost and what was consumed? Inspect usage/set budgets | Measured usage, included/retry rules and limits; uncertain provider cost shown before execution | F/W |
| S40 | Support and service health / `/w/:w/help` | Why is this not working and how can I recover? Follow a scoped action | Customer-safe source/run diagnostics, incident ID and feedback; no secret/internal infrastructure leakage | F |

## Screen contract

Every screen specification includes: actor and permission, supported route/input,
source/capability binding, primary action, persisted output, loading/empty/error
states, cancellation/back behavior and acceptance. A tab may be visible with a
specific explanation of unavailable coverage, but it must not contain dead
actions or empty charts. Hide entirely irrelevant advanced modules for a role.
Keep an explicit source-coverage page accessible so absence is not concealed.

Use the same **evidence inspector** from a table row, chart mark, finding, map
feature or graph edge. It shows exact statement/value, publisher, source date,
retrieval date, universe, grain, unit, scope, transformations, review state and
underlying evidence locator. Hashes and raw technical IDs are expandable details.

## Structural wireframes

These are interface structures, not product screenshots or fabricated data.
Bracketed labels describe bindings; no example financials, risk scores, user
activity or company findings are asserted.

### S03: daily work, not architecture documentation

```text
Workspace                              Search                 Account
─────────────────────────────────────────────────────────────────────
Inicio        ¿Qué necesitas decidir?  [Buscar empresa] [Comparar mercado]
Empresas
Mercados      Requiere tu atención     Trabajo reciente
Investigar    [real assigned reviews]  [real cases and unfinished runs]
Casos         [real source changes]    [resume, owner, last saved time]
Monitoreo
              Plantillas disponibles
Fuentes       [supplier review] [territory shortlist] [consumer evidence]
Admin         Exact scope and required inputs shown before starting
```

New accounts have no fake activity. Show a short first-task guide and a truthful
capability list. Templates can be suggested by the chosen job role, not by an
invented personalization model. Remove backend-layer explanations from this page;
put them in help/source methodology.

### S07–S09: counterparty work surface

```text
[Selected legal entity · jurisdiction · identity state]    [Start review]
Relationship: [customer's purpose]  Owner: [assigned person]  As of: [date]
────────────────────────────────────────────────────────────────────────
Resumen | Verificaciones | Finanzas | Contratos | Relaciones | Documentos
───────────────────────────────────────────────┬────────────────────────
What is established / what remains unanswered  │ Evidence inspector
Coverage: completed / required / unavailable    │ Selected source claim
                                               │ Identifier comparison
Priority finding table                         │ Dates and source scope
Source · subject match · issue · review state   │ Rationale / attachments
                                               │ [Record disposition]
Next steps: request document / retry / escalate │
───────────────────────────────────────────────┴────────────────────────
[Save to case]          [Request review]          [Open report version]
```

Do not equate record retrieval with subject resolution. Search selection opens
an observation immediately; a canonical merge is a distinct reviewed action.
Use explicit labels such as “Coincidencia por revisar,” “Sin coincidencias en
esta fuente,” “Fuente no disponible,” and “Datos declarados.” A source failure
must stay visible even if another source returns no matches. Matching confidence,
policy priority and the human decision are three separate fields.

Financial tabs require a filing basis selector where alternatives exist. A
directory-only company receives a useful identity/coverage view and a document
request path once that feature exists, not a zero-filled financial dashboard.
In the current app, TRUORA's directory hit and absent additional observations
demonstrate why these must be separate states.

### S19–S22: question-led market analysis

```text
Decision: [compare locations / understand audience / inspect a sector]
Geographies [explicit selection] · Period [compatible choices] · Population
────────────────────────────────────────────────────────────────────────
Answerability: what can be answered / broader context / missing inputs
[Run supported brief]                                    [Save comparison]
───────────────────────────────────────────────┬────────────────────────
Concise findings and what they imply           │ Evidence / methodology
Comparable table and shared-scale chart       │ Source, period, universe
Territorial map when geography adds meaning    │ Formula and uncertainty
Historical/conditional context in its own pane│ Why some cells cannot join
───────────────────────────────────────────────┴────────────────────────
Assumptions / unanswered questions / next validation action / report
```

Never default silently to Amazonas simply because it sorts first. Restore the
last explicit selection, or ask the user. A national survey panel must visibly
say it is not filtered by the selected municipality. Geography, time and cohort
filters apply only where the capability supports them; disabled options explain
why. National GEIH, departmental GDP and municipal value added are not
interchangeable local indicators.

Consumer topic selection is semantic and population-aware: culture, reading,
care/time, spending, digital access. Question definitions may be discoverable
without a published estimate; that result stays in “fuente por explorar,” not
the numerical answer. For household or participant denominators, explain them
in plain Spanish next to the value.

### S26: an execution workbench

```text
Question and scope                          [Cancel] [Save evidence to case]
Run status: [actual persisted stage] · budget used · source availability
──────────────────┬───────────────────────────────────┬─────────────────
Plan / outline    │ Table | Timeline | Map | Relations │ Evidence
Subquestions      │ Supported observations and gaps     │ Selected claim
Source checks     │ Filters stay synchronized           │ Original source
Analyst notes     │ Facts distinct from hypotheses      │ Transformations
──────────────────┴───────────────────────────────────┴─────────────────
Answer draft · citations · unresolved questions · review required
```

Chat is an optional way to state or refine the question, not the only interface.
Show the typed execution plan before costly work; use actual stage receipts rather
than animated simulated progress. Every natural-language claim links to an
observation. Manual edits preserve the original machine draft and require
re-review when changing a conclusion.

### S28–S31: decide once, revisit when evidence changes

```text
Case: [decision title]     Owner [ ]     Review [ ]     Version [ ]
Scope | Findings | Alternatives | Evidence | Decision | History
─────────────────────────────────────────────────────────────────────
Decision status and required approvals
Reasons supported by evidence / assumptions / unresolved blockers
Actions: [request information] [submit review] [record decision]
─────────────────────────────────────────────────────────────────────
Report version [immutable snapshot]          [Export] [Start monitoring]
Change view: before evidence → after evidence → affected decision → assignee
```

Preserve source snapshots behind an issued report. A later source correction
flags the report as affected and produces a new version; it does not mutate the
old result. Notify only when a meaningful policy-scoped change occurs. Changing
the source service's health is an operational notification, not an adverse
counterparty event.

Version immutability is subject to lawful retention, revocation/redaction and
license constraints. If evidence expires or must be removed, retain only a
permitted audit record and show why full replay is no longer possible. Never
imply an unavailable historical artifact can still be independently inspected.

### S34–S35: extend the product without exposing internals to customers

```text
Source proposal [publisher/resource/revision]   Intended question [capability]
Access → structure → meaning → joins → product contract → acceptance → release
────────────────────────────────────────────┬────────────────────────────
Schema/meaning diff and affected products    │ Evidence and test receipts
Unit · grain · universe · key · time basis   │ Raw source locator (safe)
Bounded retrieval / retention / cost         │ Examples of accepted/rejected use
────────────────────────────────────────────┴────────────────────────────
[Request correction] [Stage approved projection] [Review promotion]
```

Adding a source does not grant generic query permissions. Publishing a new
projection can make a new question available or enrich an existing panel; a new
ontology claim requires its own evidence review. Customer-visible capabilities
remain disabled until live acceptance and the applicable access policy pass.

## Design system and visualization grammar

Keep React/Vite, TanStack Router/Query/Table, existing Radix/shadcn-style
primitives, ECharts, MapLibre and Cytoscape. This is a component/presentation
refactor around current typed contracts, not a framework migration. TanStack
provides the server-state foundation; accessible primitives reduce repeated
interaction work but do not prove whole-app accessibility. [Technical references
T06–T08](COMPETITIVE_RESEARCH.md#sources).

Use a restrained light content surface, one accent, compact but readable tables,
consistent spacing and tabular numerals. A dark theme can follow once contrast
and chart parity are verified. Do not imitate DatosCol's tactical labels or turn
the interface into a cinematic “intelligence” wall. It is professional when a
reviewer can find the evidence, understand the uncertainty and finish the task.

Initial design tokens for implementation: a 4px spacing base; 14–16px body/table
text; 12px minimum secondary text; 28–32px page titles; one consistent border,
focus and selection treatment; 240px collapsible navigation and approximately
360px optional evidence inspector on wide screens. These are design starting
points, not fixed widths on small devices. At 1024px prioritize the work surface
and collapse the inspector; around 768px use a navigation drawer and stacked
panels. Large-pointer/touch controls need comfortable targets, and text must
remain readable at browser zoom. Test 1440px, 1024px, 768px and 375px task flows.

Core reusable components: subject header, capability preflight, scoped result
table, comparison controls, source-status row, evidence inspector, review form,
run-state strip, version picker, report viewer and change diff. Use one design
token system across existing charts and primitives. Do not import premium
template source or seeded demo data from the saved design references without
license review; visual inspiration is not permission to republish code.

| Information | Default visual | Required guard |
| --- | --- | --- |
| Comparable financial/economic time series | Line + data table | Missing periods are gaps; revisions and nominal/real basis explicit |
| Ranked categories or regions | Horizontal bars/dot plot | Shared unit/period/population; no rank if incomparable |
| Survey estimates | Point/interval plot + cohort table | Do not invent confidence intervals or suppress conditional denominator |
| Geographic patterns | Map plus synchronized table | Official geometry revision and join coverage; missing values visibly distinct |
| Relationship evidence | Small filtered graph + edge table | Typed dated evidence, uncertain edges separate, no guilt by association |
| Screening operations | Review queue + coverage matrix | Error, no-match and unresolved identity are distinct |
| Monitoring | Change inbox and before/after diff | Changed evidence vs source outage vs policy revision separated |
| Scenario analysis | Input/assumption table + sensitivity chart | Derived scenario labels; no manufactured observations |

Charts are secondary to the question, not decorative hero elements. No pies for
many categories, dual-axis overlays hiding unlike units, giant unfiltered graphs
or gauges with unexplained scores. Lazy-load maps/graphs and large chart modules;
no new chart engine unless a concrete unmet interaction requires it.

## Cross-screen behavior and accessibility

- Deep links preserve subject, scope, view and selected evidence; never include
  private identifiers or tokens unnecessarily in shareable query strings.
- The external-request route's token is short-lived, narrowly scoped and
  revocable. Prevent path-token leakage through logs, analytics, referrers and
  third-party assets; exchange for a scoped session where appropriate.
- A read-only user can inspect public results but cannot save private work,
  review, send forms, export restricted evidence or configure monitoring.
- New source data arriving while a review is open prompts a version comparison;
  it never replaces the reviewed evidence silently.
- Removal alerts require complete comparable source revisions. A disappeared
  row in a failed or truncated response is unknown, not evidence of removal.
- Revoking a managed report link prevents later server access; it cannot recall
  authorized copies already downloaded. State that boundary before export.
- Large results use server pagination and bounded exports. Selection explicitly
  distinguishes this page from the full filtered set.
- Keyboard navigation reaches filters, charts' equivalent tables, inspector,
  dialogs and primary actions. Focus returns to the invoking control.
- Target WCAG 2.2 AA, including contrast, reflow, focus visibility and accessible
  names; confirm with automated checks and human tasks, not a library choice.
  [W3C overview](https://www.w3.org/WAI/standards-guidelines/wcag/).
- At narrow widths, the inspector becomes a sheet and comparison tables retain
  deliberate horizontal navigation. No inaccessible desktop-only required task.
- Spanish dates, COP scale and decimal/grouping conventions are consistent;
  source originals stay available. Use “Sin dato” rather than zero for absence.
- Loading skeletons contain no invented values. Progress reflects recorded
  stages; estimated completion times must be marked estimates.
- Back, cancel, retry and session renewal preserve drafts and completed evidence.
  Destructive discard and external sends are distinct, clearly labelled actions.

## Screen acceptance

For each released screen test one successful real-source journey plus relevant
empty, ambiguous, denied, stale, failed, partial and interrupted states. Test
keyboard-only completion, a narrow layout, browser history and persisted reload.
A screenshot or component test does not prove provider access, case persistence,
export accuracy or source cleanup. Wireframes are planning artifacts and contain
no pretend production results.

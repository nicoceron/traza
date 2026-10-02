# Opportunity actionability: contract-renewal review

Source implementation checkpoint, October 2, 2026. C109/S44/S45 now has an
optional **unconfirmed renewal planning hypothesis** for one selected contract.
It requires an explicit bounded source read, exact identity and a user-declared
planning rule. It does not establish an announced renewal or an open tender.
Local work remains source parsing and peer review only. The first focused
Pegasus run passed the client and source-reader checks but exposed three gaps
described below; the corrected backend/report checkpoint awaits its retry.
Real-source acceptance and browser acceptance remain pending.
No deployment or whole-C109 completion is claimed.

This replaces the earlier proposal for a separate date-context subsystem. Saving
another result that always says current actionability is unknown adds little
value. The [product plan](FINAL_PRODUCT_PLAN.md) and
[procurement research](PROCUREMENT_TRADE_RESEARCH.md) explicitly permit a renewal
hypothesis with a documented end, current source revision and explicit rule.
Absence of an authoritative live offer window does not preclude that narrower
planning outcome. See [buyer discovery](BUYER_DISCOVERY_CONTRACT.md) and
[commercial assessments](COMMERCIAL_ASSESSMENTS.md) for the existing owners.

## Source evidence and the open-tender boundary

The official metadata for the three existing projections was inspected on
October 2. These field definitions do not certify an individual record's accuracy.

| Stage and official metadata | Source fields and meaning |
| --- | --- |
| [PAA `9sue-ezhx`](https://www.datos.gov.co/api/views/9sue-ezhx.json) | `fecha_esperada_de_inicio` is expected process start; `fecha_esperada_de_recepcion` is expected **start** of receiving offers. Both are text. The shared DTO's `end_date` name does not make either a closing deadline. |
| [Processes `p6dx-8zbt`](https://www.datos.gov.co/api/views/p6dx-8zbt.json) | `fecha_de_publicacion_del` is initial publication; `fecha_de_recepcion_de` is the assigned response date. Metadata also exposes phase, modality, latest publication and state ID, but no complete action mapping or amendment chain. |
| [Contracts `jbjy-vk9h`](https://www.datos.gov.co/api/views/jbjy-vk9h.json) | `fecha_de_firma` is electronic signature; `fecha_de_fin_del_contrato` is the end of contractual responsibilities. `estado_contrato` describes execution, signature or liquidation. None announces a future procurement. |

The [CCE public-search guide](https://www.colombiacompra.gov.co/base-conocimiento/ciudadanos-secop-ii)
separates phase, state, schedule and amendments. The official
[public-tender guide](https://www.colombiacompra.gov.co/wp-content/uploads/2024/10/cce-sec-gi-18guiasecopii_eepclicitacionpublica20-04-2022.pdf)
shows publication before preliminary observations, while the
[special-regime-with-offers guide](https://www.colombiacompra.gov.co/wp-content/uploads/2024/10/cce-sec-gi-21guiasecopii_eemcregimenespecialconofertas20-04-2022.pdf)
shows publication before offers. Both use `Publicado`; it cannot alone establish
an offer window. The [direct-procurement modification guide](https://operaciones.colombiacompra.gov.co/secop-ii/3235/29812/Modificar%20el%20proceso)
also illustrates changed schedule dates and new versions of terms.

An automated **open now / submit now** conclusion remains outside this design.
It needs reviewed modality/phase-to-action rules, offer-close semantics/timezone,
latest applicable amendments and a defensible export-to-live relationship.
Nominal daily updates or CPDI's six-hour cache TTL are not freshness guarantees.
Raw cancelled/awarded-looking text is not mapped to a universal finality rule.

## Explicit fresh contract read

Start from one contract observation already selected in an authorized opportunity
case. Rehydrate and verify its original work/evidence/snapshot/row hashes. Plans
and processes cannot enter the renewal rule. Accept no caller-supplied row, URL,
source status, SQL clause or inferred buyer identity.

Extend the existing P09 projection and P22 `OpportunityReads` owner with a closed
same-record read of `jbjy-vk9h`. Reuse normal
P07 HTTP policy, source/meaning/rights gates, fill lock, deadlines/retries, P03
objects and P05 acquisition accounting. Explicit revalidation bypasses six-hour
lookup reuse; it never relabels cache reuse as newly fetched. Budget/source
failure cannot return an old successful preview.

Select only approved contract fields and required Socrata system identity/update
fields. A fixed exact predicate for retained `:id` **or** native `id_contrato`,
with a two-row ambiguity sentinel, must return exactly one row matching both IDs
and the original buyer identifier/name. Replaced rows, duplicated native IDs,
missing identity or changed buyer binding remain unresolved. Do not fuzzy-link,
follow a replacement or silently deduplicate. Use existing strict numeric/text
normalization and query escaping. Do not reapply the old search term/year: a
changed description/signature must not turn verification into discovery.

Bracket the query with metadata reads; used schema and exported revision must
agree. Preserve raw response/metadata hashes, query hash, normalized row hash and
actual UTC fetch time. This reduces inconsistent-read risk without claiming
source database snapshot isolation. Socrata distinguishes
[internal and publisher IDs](https://dev.socrata.com/docs/row-identifiers.html);
its [system fields](https://dev.socrata.com/docs/system-fields.html) describe row
updates. Neither row update time nor dataset revision is a procurement amendment
version.

A bounded, content-bound `contract-revalidation/1` envelope holds the proof. Keep
`buyer-discovery/1` unchanged: a fresh `BuyerSnapshot` with an old phrase/year
scope would misrepresent the query. Public proof contains only approved source
fields. Case IDs, private requirements, rationale and planning horizon never
enter upstream requests or shared evidence.

**Current revision means the exported revision observed during this explicit
read.** Display “Publicación consultada el …”, revision and fetch time, with the
limitation that live SECOP amendments may not yet be reflected. Do not claim the
contract is currently in force. Save retains the reviewed fetch time; it cannot
refresh that timestamp. Another source check is explicit, without inventing an
hourly/daily expiry or automatic background request.

## User planning rule and unknowns

Versioned `contract-renewal-review/1` accepts explicit ISO `planning_date` and
integer `horizon_days` from 1 to 3660, with no silently selected horizon. Both are
user planning assumptions. The finite bound is a disclosed product limit, never
a statutory period. Retain the rule version, inputs and evaluation time.

[Socrata floating timestamps](https://dev.socrata.com/docs/datatypes/floating_timestamp.html)
have no timezone offset. Parse the documented ISO local timestamp form with a
valid Gregorian date/time and compare calendar dates only. Preserve each raw
value/field. Offsets, malformed/incomplete values and free text remain unknown;
no browser timezone conversion or intraday cutoff is inferred.

For a verified identity, valid end and signature, nonempty literal source status
and end not preceding signature, calculate:

`days_to_published_end = end_calendar_date - planning_date`

| Condition | Outcome and customer meaning |
| --- | --- |
| `0 <= days_to_published_end <= horizon_days` | `review_potential_renewal`: **Revisar posible renovación — hipótesis sin confirmar.** The published end falls inside the user's window. Inspect the official contract/modifications and future notices before deciding pursuit. |
| End before/after the window | `outside_planning_window` with `end_before_window` or `end_after_window`; never says the contract expired, renewed or proves absence of future demand. |
| Missing end/signature/status, unsupported date or end before a valid signature | `insufficient_evidence` with exact missing/inconsistent field; no positive hypothesis. |
| Identity conflict, schema/revision drift, source denial or transport/budget failure | No accepted fresh assessment. Show the refusal; an earlier saved result remains explicitly historical. |

Same-day inclusion is a calendar planning choice, not time remaining to bid.
Missing or malformed signature is insufficient evidence. Raw status is required and displayed but **uninterpreted**:
no undocumented whitelist, eligibility score, renewal probability or validity
claim. The positive outcome establishes only that a documented date merits human
review under the declared horizon. It creates no announced tender, new buyer,
outreach, submission or purchase. A historical planning date does not imply the
source observation was known on that date.

## Existing owners, API and screens

P01 owns strict proof/result DTOs and the deterministic rule; P09/P22 own source
acquisition/replay verification. P05 `WorkflowRepository` retains a bounded
optional WorkContent assessment through `_append`, ordinary audit, expected
revision and actor/request-bound `work_operation`. Reuse existing case evidence
and private read owners. No new case, SQL table, migration, scheduler or generic
actionability store is introduced.

The P20 surface contains two closed private commands:

| Route | Behavior |
| --- | --- |
| `POST /v1/workflows/{case_id}/renewal-review/preview` | Current case/source-read authority; expected revision/hash, selected evidence/observation and user inputs. Explicit fresh acquisition, exact readback and authority/gate recheck after I/O; returns bound preview/hash. No WorkRevision. |
| `POST /v1/workflows/{case_id}/renewal-review` | Current case-write; same selection/inputs, proof ID, preview hash, rationale and normal idempotency key. Re-resolve proof, recompute and atomically append result/audit/receipt. No source fetch on save or replay. |

Preview is a read with bounded source costs, not a durable job or write-recovery
owner. An explicit repeat may perform another read. Save replays prior receipts
before stale-head checks, always under current authority. A new save verifies the
case head/selection after artifact I/O and inside the writer, with current source
capability/rights/meaning gates. It cannot silently replace the reviewed proof.

Keep one current assessment per selected contract (maximum ten); replacement
creates another immutable WorkRevision. Store the complete normalized one-row
proof and raw-artifact references in the bounded private payload, using the
existing 1 MiB evidence limit. Original procurement evidence/reports stay intact.
Exclude absent optional fields to preserve old hashes; generic updates cannot
inject/alter server-bound assessments. Material change invalidates affected
review through the existing owner and never promotes fit or qualification.

S44 shows original record, new source proof and separate hypothesis; S45 provides
selection/horizon/preview/save and ordinary owner/next-action/task editing. Tasks
remain explicit user work. S41 keeps discovery-to-case; no new global screen.
Input edits invalidate preview; current access/source failures hide old positive
previews. Reuse guarded `mutateWork`, exact receipt/readback and session lifetime.
Lost save replies do not cause fresh acquisition/new keys; denied reconciliation
retains uncertainty.

Historical retrieval uses exact authorized `readWork(revision)`. Separate current
availability follows existing source/tenant/lifecycle denials without changing
historical bytes or fetching upstream. The new typed field must participate in
the same source-impact and disclosure gates as its selected procurement source;
embedding a row must not create a bypass around those owners. P18 needs one
inseparable optional group with proof, rule, rationale and limits; derivatives
cannot expose its positive label alone. Existing reports remain byte-identical.
Structured/HTML verification
and native PDF acceptance are separate gates.

## Analyst-authored process actionability

`Qualification.next_action`, rationale, ordinary task assignee and due date can
already retain an analyst's intended work through the case owner. This is a human
declaration, not changed source status or permission to bid. For multiple selected
processes, an exact per-process declaration could reuse the optional assessment/
citation pattern: selected observation/evidence hash, actor/time and rationale,
labelled `analyst_declared`. It cannot satisfy an automated open-tender predicate
or bypass fit/review gates. No second persistence subsystem is needed; this
optional extension remains separate from the first contract-renewal slice.

## Whole C109 acceptance boundary

| Concern | Supported design / remaining work |
| --- | --- |
| Separate assessment from source facts | Reproducible user planning rule plus fresh exact contract observation; focused synthetic integration passes on Pegasus, while browser and permitted provider acceptance remain pending. |
| Documented end/current revision/explicit renewal rule | The unconfirmed renewal-review outcome meets this narrower evidence contract, with exported revision/fetch time; it cannot announce a renewal. |
| Past date/unknown state never says open | Required across API/UI/work/reports; no open-tender result exists, and unknown required fields yield no positive hypothesis. |
| Current process actionability | Still unestablished without the provider contract above. Analyst declarations are a separate evidence class. |
| Usefulness/source accuracy | Genuine permitted source/customer acceptance remains necessary; fixtures and counts cannot establish it. |

Required tests: forced read versus reuse; row/native/buyer identity, replacement/
duplicates and bracketed drift; caps/budgets/cancellation/scratch cleanup; raw
artifact/revision/hash replay; calendar boundaries, unknowns and contradictions;
changed end/status producing distinct retained results; foreign tenant/unselected
row/current revocation and final writer source denial; legacy work/report bytes;
atomic audit failure; no fetch on save/replay/recovery; lost reply/token swap/late
preview and inseparable report limits. Then a permitted real same-contract read
must establish the source/API path. A synthetic date change does not prove an
actual provider amendment.

The design research used official documentation and bounded metadata reads only.
Source code and explicitly synthetic fixtures are now written and the finite
integration checks below have run on Pegasus. No real contract query, live
private record or deployment occurred in this slice.

## Implementation and finite validation scope

Pegasus validation is retained as three bounded runs, with overlapping checks
reported separately rather than added into a unique-test total:

- R1 at `f3d116ff` plus its preserved generated patch passed 120 Python checks,
  97 Vitest checks and 31 Node gateway checks. Three live tests were deselected
  by normal project policy. Its 23 Python failures were corrected: fixture
  procurement purpose, route-owned private cache headers and the closed report
  field allowlist. Production purpose enforcement remains unchanged.
- R2 at `7ed8f668` plus its preserved generated patch passed 59 Python checks,
  including API and structured report paths, and 40 focused Vitest checks.
  Its ten remaining failures were test-only exception introspection; the
  expected refusals had occurred. Assertions now use the existing public error
  detail accessor without changing their expected codes.
- R3 at clean `5e0733ba` passed all 18 P05 renewal checks and the relevant lint,
  format, paired-schema and diff checks, with no generated changes. R2 also
  passed full Ruff/format, both TypeScript checks, web build, boundaries,
  references, lock and combined OpenAPI export. Both current OpenAPI files have
  SHA-256 `744ad024773fad7d065eca6be3dd0b2c90b8f0f75d01cdb0133598a9361805ec`.

The saved logs, exact commands and generated patch hashes are in the ignored
`artifacts/completion-20261002/renewal-review-pegasus-r1` package. These checks
establish the finite synthetic source, state, API, client and structured-report
paths. Browser interaction, a permitted real same-contract provider read,
native PDF, deployment and customer usefulness remain separate and unproved.

P01 [`renewal_reviews.py`](../../packages/cpdi-contracts/src/cpdi_contracts/renewal_reviews.py)
owns canonical proof/rule/private result. P09
[`contract_revalidation.py`](../../packages/cpdi-source-socrata/src/cpdi_source_socrata/contract_revalidation.py)
reuses the exact existing row normalizer while excluding discovery phrase/year
filters. P22 [`contract_reads.py`](../../ops/runtime/contract_reads.py) calls the
same P07 acquisition path as discovery, retains and replays P03 raw projection
bytes, and uses the existing public cache accounting owner. Fresh checks bypass
lookup reuse but retain the 60-second same-contract cooldown, 100 daily shared
attempt ceiling, 2 MiB response cap, 45-second deadline, fill lock and 512 MiB
storage ceiling. These are operational limits, not prices or freshness promises.
Successful accounting uses acquired plus retained bytes; failure conservatively
keeps its bounded reservation. Scratch is scoped to that reader's locked
`run-*` namespace. Content-addressed proofs remain retained; no implicit garbage
collection can break saved private results.

P05 [`renewal_reviews.py`](../../packages/cpdi-app-state/src/cpdi_app_state/renewal_reviews.py)
uses the current case/actor/source authority under the existing writer and
normal append/audit/operation transaction. Review replacement reopens decision
and relevant qualification. Generic form updates preserve the exact retained
review bytes, including whitespace in source literals. They cannot manufacture,
rewrite or remove server-bound reviews. The saved result is historical; a
source-impact check neither refreshes it nor certifies the source statement.

Focused execution coverage on Pegasus:

- P01 `test_contract_renewal_models.py`: shared fixture proof/rule, calendar boundaries,
  required unknowns, literal statuses, nested integrity and absent-field bytes.
- P09 `test_contract_revalidation.py` plus existing discovery tests: exact query,
  identity/duplicate/revision/schema refusal and unchanged discovery semantics.
- P22 `test_contract_renewal_reads.py`: real P07/P09/P03/cache owners with a
  synthetic HTTP transport, explicit fresh versus retained replay, normal
  cooldown/budget, cancellation, corruption and scratch cleanup. This is not
  provider acceptance.
- P05/API new renewal tests: genuine SQLite/credentials, atomic audit failure,
  current authority/source fencing, exact head/selection and original-key replay.
- Web renewal and existing workflow tests: nested proof/rule binding, late
  session guards, lost save/revoked role/reconciliation and closed BFF paths.
- P18 `test_renewal_review_report.py`: structured report and inseparable derivative
  field group, with legacy sections/serialization unchanged. Native PDF rendering
  and the actual report journey remain separate acceptance.

The tenant-isolation registry lists the two new operations as unexercised in the
finite whole-route audit; their focused family tests do not silently expand that
audit's denominator or completion claim.

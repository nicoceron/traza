# Market question answerability and the buyer-industry crosswalk

Status: implemented contracts, route, planner binding and web views; isolated
source tests on Pegasus. Browser, deployed and customer acceptance are not
claimed here.

This slice addresses the answerability parts of R033, S19, C101, C102 and S43,
and the classification-assertion rule of C122. It adds no migration, no new
source acquisition and no new authority. `buyer-discovery/1` snapshots, saved
opportunity intent and persisted investigation plans keep their bytes and hashes.

## The rule

`FINAL_PRODUCT_PLAN.md` separates procurement, survey incidence, historical
expenditure, population/economic context, sector activity, customer measurement
and scenarios: never a blended demand total. `cpdi_contracts.market_answerability`
(`market-answerability/1`) is a closed 3 × 7 matrix over the buyer channels and
those evidence classes. Each cell is `answerable`, `context_only`,
`scenario_only`, `not_connected`, `not_applicable` or `prohibited`. Each cell has
a Spanish statement of what can be said, the closed routes that answer it, and
the exact published-consumer families where relevant.

| Channel | Verdict | What answers it |
| --- | --- | --- |
| Public institutions | answerable | SECOP II plans, processes or contracts, one stage per query on `/customers`. Territory population and GDP are context only. |
| Households | routed to published consumer | Published incidence cells (ECC, ENLEC, EGIT, ECV, Multipurpose, ENTIC Hogares) and published expenditure (ENPH 2016–2017 acquiring-household; EGIT traveller per day). Procurement is prohibited. |
| Private businesses | not answerable with current sources | No connected source observes private purchases or intent. Context only: departmental GDP activity group, CENU units, EMICRON micro-business cells, reviewed RNT/EVA packs, and name/NIT company lookup. Procurement is prohibited. |

Customer ERP/POS/CRM and licensed measurement are `not_connected` for every
channel; scenarios are `scenario_only`. The validators make procurement
answerable only for public institutions and prohibited otherwise. They require
routes exactly for routed statuses and the consumer-builder route for any survey
family, and derive the verdict from the cells. A test checks every one of the 21
cells. Routed families are checked against the units of the tracked retained
indicators: incidence families publish percentages, and expenditure families
publish money.

Execution is unchanged. `GET /v1/buyer-discovery` still refuses non-public
channels with `BUYER_CHANNEL_UNSUPPORTED` before source access. The refusal now
names the answerability route. The browser shows the channel's answer instead of
only an error.

## Buyer-industry crosswalk

`releases/native_stack_r1/build_industry_crosswalk.py` parses the detailed
structure (chapter 10, pages 89–133) of DANE's *CIIU Rev. 4 A.C. (2022)*. The
official PDF is pinned by SHA-256 `bcd7e878…0914`. The parsed structure has 21
sections, 88 divisions, 246 groups and 502 classes. Chapter 9's general table
prints section I as "51-56"; the detailed structure places 51 in H, so the
detailed structure is used and the discrepancy is recorded as evidence. The
retained artifact `cpdi_contracts/reviewed/industry-crosswalk-v1.json` has
SHA-256 `0570524e…d759`, pinned in code. A resealed edit still fails to load.

DANE's correlative-table index (checked 2026-10-02) lists CIIU-CPC, CIIU
revision, tariff and ENPH correspondences, and no CIIU-UNSPSC table. Therefore:

| Relation | Type / status | Evidence |
| --- | --- | --- |
| CIIU section → DANE departmental-GDP activity group (12 groups) | exact for single-section groups, broader for D+E, G+H+I, M+N, O+P+Q, R+S+T; reviewed | Official hierarchy plus the retained backbone's group titles (`9b625ba7…`). Section U has no group and is recorded as unmapped. |
| Divisions 55 and 79 → RNT pack (`tourism-register`) | broader (pack scope contains the class); reviewed | Hierarchy plus retained RNT metadata naming lodging and travel agencies (`ce3cf506…`). |
| Groups 011 and 012 → EVA pack (`crop-supply`) | broader; reviewed | Hierarchy plus retained EVA metadata on transitory and permanent cycles (`633ee901…`). |
| Sections F, D, E, P, B → roadmap packs | broader; pending_review | Product plan roadmap only; not executable. |
| Selected divisions → UNSPSC V.14.080 segments 72, 80, 81, 86 | related; pending_review | Colombia Compra guide (`a0a4b6ac…`); same activity domain only. |

Resolution walks only the declared class's official ancestors plus one recorded
relation: no scheme chaining and no label matching. A relation reached through
an ancestor is never exact for the class. Only a reviewed relation to an
executable pack selects a pack. Only a reviewed exact relation could authorize a
calculation or join, and none exists at class level. Unknown industries, ISIC
declarations, other CIIU versions (2020, Rev. 5) and codes outside the published
classes resolve to nothing, with a reason. A declaration never verifies that a
buyer belongs to the class.

## Surfaces

- `GET /v1/market-answerability` (entity:read, public BFF, no parameters)
  returns the sealed matrix, the complete crosswalk and the precomputed matches
  for each class. The browser re-verifies both hashes. It resolves the private
  industry declaration by exact code lookup, so the declaration never enters a
  public URL, cache or source query.
- `/customers` shows the selected channel's verdict and seven cells, with links.
  Households link to `/markets?consumer_family=<family>#consumo-publicado`,
  which preselects that family's bounded catalog read. Selection and saving stay
  explicit. Private businesses link to markets, the sector recipes and company
  lookup. A declared industry shows its path and DANE activity group, any
  reviewed pack (marked as not applying to public or household channels),
  roadmap packs, and UNSPSC suggestions that are pending and not applied.
- Investigation plans accept optional `population`, `buyer_channel` and
  `buyer_industry`. A population implies a channel, and a conflict is refused.
  The preview pins `answerability`, which covers the cells, the verdict and the
  industry resolution. Steps whose evidence class is prohibited or does not
  apply become `channel_incompatible`, summarized as without approved
  capability. A reviewed pack adds its recipe step for private or channel-less
  questions; the step can be excluded before approval. Absent fields are
  omitted, so earlier plan hashes and the Python-sealed web fixture still
  verify.

## Verified and not verified

Pegasus run `market-questions-r2` at `ac91b59` passed the following steps, all
isolated source tests:

- Formatting, lint, boundaries, lock and references, with no generated
  OpenAPI change.
- Focused pytest: 120 passed and 1 skipped. The tests cover the crosswalk,
  matrix and planner contracts, P05 persistence and summary, API routes and
  registries, OpenAPI compatibility, retained-evidence consistency and
  investigation orchestration. The skip is the PDF rebuild.
- Focused Vitest: 73 passed.
- Full web step: typecheck, production build, 83 Node tests (including the BFF
  policy), and 783 Vitest tests passed with 1 skipped.

`market-questions-r1` at `4edf27c` had already passed the focused pytest. It
exposed three problems that `ac91b59` fixes:

- an undeclared public module (boundaries);
- an ambiguous en dash in source (ruff);
- runner-level Vitest alias resolution (fixed by passing the web config).

`apps/web/tests/market-answerability.fixture.json` was emitted offline by a
scratch script. The API test asserts that it equals the served catalog.

Not verified:

- a real browser session, including 375 px layout and keyboard use of the new
  tables;
- the deployed route;
- genuine customer questions.

The full PDF rebuild test runs only where `CPDI_CIIU_PDF` names the pinned
document. It was run on the Mac (`--check`, byte-identical), not on Pegasus. No
steward has reviewed the crosswalk beyond this code review. The pending
relations stay pending until an external reviewer accepts or rejects them.

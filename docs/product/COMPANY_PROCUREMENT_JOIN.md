# Company procurement join and overview states

This slice advances R013, R015 and R016 and screens S07 and S11. It joins one
accepted directory company to public procurement with exact receipts, and it
gives every company overview an explicit state. It does not approve whole
sources or promote public relationship edges. It is not a revenue, payment or
supplier-capacity view.

## Join contract

`secop2-company-provider-bridge/1` is a P09 runtime partition contract in
`cpdi_source_socrata.procurement_semantics`. It follows the existing SECOP join
pattern: exact fields, cardinality, a temporal policy, allowed and forbidden
inferences, and a `validate_*` guard that returns closed issue codes. The join
has three exact hops:

1. Accepted directory candidate → its internal nine-digit NIT base (`nit_base`).
2. Provider registry `qmzu-gj57` → `nit`, with dots, hyphens and spaces removed,
   equal to that base. This step gives a provider code (`codigo`) and its
   registration date (`fecha_creacion`).
3. Contracts `jbjy-vk9h` → `codigo_proveedor` equal to that code, within one
   half-open calendar signature-year cohort on `fecha_de_firma`.

Names never select rows or create links. No check digit is stripped, appended
or guessed. The guard rejects a read in any of these cases:

- `rowsUpdatedAt` changed between the reads before and after the partition;
- a pinned used-field type drifted;
- a retrieval time is missing, naive or reversed;
- the partition receipt is missing.

The pins cover only the fields the join reads:

- `nit`, `codigo`, `fecha_creacion`;
- `id_contrato`, `codigo_proveedor`, `nit_entidad`, `nombre_entidad`,
  `fecha_de_firma`, `valor_del_contrato`, `estado_contrato`.

The contract is a code-owned runtime contract, like the buyer-discovery schema
pins. It is not added to the retained ontology export, so the retained
`ontology-mappings.json` and its manifest hash are unchanged.

P15 (`build_company_procurement_join`) executes the join over P09-validated
projections. A contract matches only when both conditions hold:

- its code belongs to this NIT alone (a reverse registry read of every selected
  code finds no other or unparseable identifier);
- it was signed on or after the earliest registration of that code.

Every other record in the cohort is counted under exactly one closed reason, so
the counts always partition the cohort:

- signed before the code's registration;
- code shared with another identifier;
- reverse lookup inconsistent;
- registration date missing;
- temporal split unverifiable because the cohort exceeds the row bound.

Undated contracts of the same codes are counted separately; they fall outside
every signature cohort. Registry rows without a code or with an unsupported
code are counted too. The receipt adds cardinality:

- registry rows, codes and shared codes;
- codes without contracts;
- the maximum number of records per code;
- matched buyers;
- whether the row set is complete.

Provider codes stay on the server. The response shows ordinal accounts instead.

The registered contract value ("valor registrado de contratos") is the sum of
`valor_del_contrato` for matched contracts, in COP nominal at signature as
published. It reuses the bounded COP contract of the existing buyer aggregates.
It is computed only when all of the following hold:

- the cohort's rows are complete, at most 1,000;
- every matched record has a value and a distinct contract ID;
- the source-native grouped counts, distinct IDs and sums equal the rows read.

Otherwise it is withheld with an exact reason. Zero matched contracts produce
"no matched contracts", never `COP 0`. Values are exact decimal literals end to
end: Python `Decimal` on the server and BigInt in the browser. Every label says
the amounts are not payments, invoicing or revenue.

The existing Company 360 graph receipt (model `1.2.0`) now carries a
counts-only `procurement_join` summary. Rows without a valid bridge were
previously dropped without a trace; they are now counted. The graph builder
also verifies contract dates against the lane's inclusive request period. The
reconciler copies the summary into release evidence. Code collisions still fail
closed in the graph. The lane does not select `id_contrato`, so it reports
`contract_identifier_check: not_selected_by_lane` rather than claiming
uniqueness.

## Read path and binding

`GET /v1/organizations/candidates/{candidate_id}/procurement?year=2022…2026`
belongs to the existing organization read path: `OrganizationReads.procurement` delegates to
`ops/runtime/organization_procurement.py`, as contract revalidation does for buyer reads. The route reads the candidate
from the accepted directory (`company_directory.lookup_candidate`). It binds the
join to the candidate ID, the directory revision and the observation time, and
the response says so (`binding: exact_nit_base_of_accepted_directory_candidate`).

The read makes at most nine bounded P07 requests. It reads metadata for both
sources before and after the partition, then the registry, the reverse code
lookup, grouped cohort counts and sums, undated counts, and the cohort rows. It
has a 45-second deadline, which stays below the BFF's 50 seconds. A separate
fill lock and admission ledger keep a join from making lookups or screening
"busy".

Only the computed projection is retained. Responses carry the following
receipts:

- role, URL and query hash of each request;
- body hash and size;
- partition revisions and schema hashes;
- the partition receipt hash, which the API and the browser check again.

The base NIT, provider codes, other registrants' identifiers and metadata
contacts are never returned or retained. P07 error details are reduced to fixed
codes. A source change during the read fails as
`COMPANY_PROCUREMENT_PARTITION_UNVERIFIED` and is not cached.

The operation is gated by both the `company_directory` and `buyer_discovery`
capabilities. It is registered additively in the organization route registry,
the tenant-isolation inventory (`not_exercised_in_this_slice`) and the public
BFF. Frozen R1 is unchanged.

`GET /v1/workflows` gains an optional `candidate_id`. It matches only directory
evidence of the current revision whose source identity equals that candidate
ID, never titles or names. The private BFF and client accept it only in exact
candidate-ID shape.

## Company views

A selected directory candidate now opens a tabbed company view: Resumen,
Contratación, Supersociedades, Verificar listas and Revisión. The overview has
three states:

- **Solo directorio**: directory identity only.
- **Con contratación pública vinculada**: an exact join matched contracts.
- **Identidad ambigua**: the source holds several names for the NIT, or a
  provider code is shared with another identifier.

Each section shows what is established or the exact missing evidence, and one
supported next action:

- consult or retry procurement, or choose another year;
- consult or retry Supersociedades;
- screen OFAC and UN lists;
- start a review;
- reopen the latest review of this exact observation;
- request documents through that review's Solicitudes tab.

Financials always read "Sin evidencia financiera". The directory and the
Supersociedades lookup provide no comparable statements, and no figures are
shown.

Reopening opens the current revision in "Revisión y decisión". Recording
Pendiente or Requiere información appends a revision and keeps the previous
decision in history; no new command was needed. The candidate's review now
lives in its Revisión tab, replacing the former collapsed editor. New review
titles are bounded to the 200-character contract.

Promoted entities get the same panel with four states:

- unverified identifier → identity ambiguous;
- financially covered, with years of Supersociedades observations;
- procurement covered, with promoted edges;
- identity only.

The header no longer shows "0 años" or a zero relationship count.

The promoted Contratación tab explains that its edges come from the Company 360
graph. Receipts and the registered value come from the directory-bound join,
reached through "Elegir observación del directorio", which focuses the directory
candidate list. An unsupported supplier link still cannot populate the graph or
table.

## Validation

All checks ran on Pegasus through the serial runner, against isolated code and
clearly labeled synthetic SECOP responses (`tests/e2e/company_procurement_fixture.py`).

- **`company-procurement-r1`**, at the backend commits. Format, ruff and OpenAPI
  export passed, and 127 focused Python tests passed:
  - P09 request, response and partition guard;
  - P15 join and graph receipt;
  - runtime read, retention and cache;
  - the API route;
  - the app-state candidate filter;
  - the reconciler;
  - the Company 360 lane and graph regressions;
  - the R1 and current OpenAPI compatibility tests;
  - the tenant-isolation inventory and the route contract.

  The boundary check flagged one test import, which was fixed. The retained
  `source-foundation` test ran: the contract's pinned field types equal the
  retained field-ownership declared types for all ten fields, and no retained
  join-validation candidate for either source is auto-usable.
- **`company-procurement-r2`**, after the web commit. All steps passed: format,
  static (ruff, boundaries, lock, references) and 67 focused Python tests.
  Focused Vitest passed 50 tests with 1 skip; the skipped test needs the
  retained company directory, which is not installed on Pegasus. The full web
  step also passed: web and contract TypeScript, the production build, 84 Node
  proxy tests, and 780 Vitest tests with 1 skip.
- **`company-procurement-r4`**, after the procurement read moved into
  `organization_procurement.py`. Format, OpenAPI export, static and 191 focused
  Python tests passed. The focus set added the multisource screening and
  interactive screening-usage suites, which share the organization reader. Only
  formatting was generated.
- **`company-procurement-r5`**, at the formatted head. Every step passed with no
  generated change; the OpenAPI snapshots were unchanged. The run covered:
  - format, OpenAPI export and static checks;
  - 31 focused Python tests;
  - focused Vitest, 50 passed with 1 skip;
  - the full web step: TypeScript, build, 84 Node tests, and 780 Vitest tests
    with 1 skip.

  The documentation commit that follows changes only this page.

These are isolated source, API and client checks. They are not a browser,
live-source or customer acceptance.

## Not verified

- No live SECOP II read was made. The join, the time budget, the actual
  `rowsUpdatedAt` stability and Socrata's `replace()`/`count(distinct)`/`sum()`
  responses for these sources have not run against the publisher. All runtime
  tests use clearly labeled synthetic responses.
- No browser, 375 px, keyboard or human accessibility run was made of the new
  company tabs. Vitest renders markup statically.
- The configured customer-session review reopen and document request journey
  has not run.
- Not deployed to the LAN cluster.
- The existing Company 360 lane has not been rerun to produce a release receipt
  with the new `procurement_join` summary.
- Steward approval of the join contract is still needed (the R015 external
  gate).
- Public P15 promotion of directory-bound edges (R016) is not built; the join
  is a read, not a graph promotion.

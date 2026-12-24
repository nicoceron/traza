# market

`crates/market`, port 3911, migrations `p05_0049`–`0051`, `messages/market.tsv`,
`e2e/tests/market.spec.ts`. Requirements R009–R024, R042, R055, C101 onwards.

The heart of the product. People come here with three questions:

1. **Who buys what I sell, and when will they buy again?** `/customers`
2. **Who can supply what I need, and what have they delivered?** `/suppliers`
3. **Is there anything I must know about this company or person before I do business?** `/screening`

## Operations (15)

`buyers.` discover preview. `cases.opportunity.create`. `organizations.` candidate.lookup
candidate.procurement discover lookup screening. `entities.` search get relationships.
`workflows.` screening screening.operation screening.reconcile directory.

## Pages

- `/customers`: describe what you sell (words, a UNSPSC or CIIU family, a department) and get
  buyers with an explained order: how often they buy it, how much, last contract, next expected
  purchase, and the contracts that prove it. Selecting one opens its contracts and saves an
  opportunity case. Filters live in the address, so a search can be shared or saved.
- `/suppliers`: search by name, NIT or activity; pick several and start a comparison
  (`/cases/nuevo?tipo=…&empresa=…`). `/suppliers/{id}`: one company. What the directory says,
  what the State has contracted with it by year and buyer, related companies, limits of what is
  known, and buttons to review it or compare it.
- `/screening`: write a name and optionally an identification, see exactly which lists were
  consulted, each with its date and result. Possible matches show why they match and why they may
  not. It continues into a counterparty case. `POST /cases/{case}/listas` does the same inside a
  case and keeps the evidence (contract of the form in `crates/cases/src/ui/checks.rs` and its
  sample in `crates/cases/examples/dev.rs`).
- Old links `/w/{workspace}/findings/{case}?revision&check` redirect to the check in the case.

## Old files

`ops/runtime/`: opportunity_reads, buyer_index, company_directory, organization_reads,
organization_procurement, contract_reads. `source_socrata/`: opportunity_discovery,
company_directory, company_procurement, company_lookup, contract_revalidation, exchange_rates,
procurement_semantics, secop_tables, number_literals. `source_web/organization_screening`.
`catalog_state/company_directory`. `metrics/`: company_counterparty, sanctions, entity_resolution.
`api/`: workflow_screening, organization_models, organization_procurement_models, activation
(search ranking). `app_state/screening_usage`. `contracts/`: buyer_intent, opportunities,
industry_crosswalk, screening_usage, relationship_assertions. `docs/api`, `spec/` for formulas.
`tests/` and `apps/api/tests/` describe many edge cases of names, NIT digits, truncated answers
and conflicting rows: keep those behaviours.

The lists are public files in several formats (sanciones de la Contraloría, multas de SECOP, OFAC
SDN, ONU, Unión Europea, World Bank and the rest that the old reader knows). Write one reader per
format that turns the file into rows of one shared lake table shape, with its publication date.
Matching works on that shape: exact identification first, then names, always explaining itself.
A list that could not be read is "no consultada", never "sin coincidencias".

## Others need from you

- `traza_market::screen(app: &App, subject: &Subject) -> Result<Screened>`: consults the lists for
  one person or company without touching any case. `work` runs it for batches and watches.
- `traza_market::companies::{search, find}`, `buyers::{discover, preview}`,
  `procurement::of_company`: used by `work` and `research`.
- `Hooks`: `companies`, `contract`, and `show` for the evidence kinds only this slice draws.
- A `Finder` with companies already known here (sample or downloaded directory, companies in
  cases). It must not wait for a public source.
- `SAMPLES`: SECOP II processes, contracts, suppliers and the rest of `secop_tables`, the company
  directory, establishments, and the lists. They are the base of everyone's demonstration: about
  60 contracts across three years with recurring purchases, so that every screen has something to
  tell.

# Rust rewrite

Living plan. It records the decisions, the conventions every crate follows and the state of
each slice. Outside the Linear milestones: requested directly by the owner on 24 December 2026.

## Goal

One binary, `traza`, that is the server, the interface, the API, the background jobs and the
command line. Run it and open `http://localhost:3000`. No Python, Node, Docker, DuckDB or
Dagster at runtime. Every feature of the old application exists in the new one, the front end is
new, and every government dataset in the catalogue is mapped.

## Fixed decisions

| Decision | Reason |
| --- | --- |
| Keep the schema of `migrations/app/p05_*.sql` byte for byte (copied to `crates/db/migrations`) | The production database opens as it is |
| Keep every `/v1` operation in `docs/api/openapi-v1.json`: path, method, field names, status codes, error codes | It is the customer contract and the definition of "every feature" |
| Keep the public paths (`/customers`, `/cases/:id`…) | Saved links keep working |
| Server-rendered HTML with maud and one small script, `crates/web/assets/traza.js` | One language; pages and forms work without scripts |
| SQLite for state, catalogue and loaded tables | One engine inside the binary |
| Nobody downloads government data | Owner's instruction. Readers and the downloader exist, live queries are off by default and bulk downloads stay locked |

## Rules for everyone who works here

1. **No real data.** Never call a government or third-party endpoint, not even to look. Build
   and try readers with sample tables (below). The old fixtures under `fixtures/` show real
   column names and value formats; read them for shape, do not copy real people or companies
   into samples.
2. **Tests are end to end only.** Playwright in a real browser against a real server and a real
   database, in `e2e/tests/`. No unit tests, no integration tests, no mocks, no `#[cfg(test)]`.
3. **Stay in your crates.** Each slice is built in its own checkout and branch and merged by the
   coordinator. Change only the crates you own, your message table, your migrations and your
   spec. If a shared crate (`kit`, `db`, `net`, `web`, `source`, `cases`) needs a small addition,
   make it additive, keep every existing signature, and list it in your report.
4. **Commit on your branch** at every working milestone and leave the tree clean at the end. No
   push, no pull request, no stash, no rebase. Commit messages say what a person can do now, and
   end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.
5. **Share the computer.** Others build at the same time: `export CARGO_BUILD_JOBS=4`. `sccache`
   shares compiled dependencies. Add an external crate only when it saves real work, in
   `[workspace.dependencies]` in alphabetical order and with the same style, and say so in your
   report.
6. Temporary files go to your own `mktemp -d` folder. Stop the servers you start. If a command
   that deletes files is refused, leave the files where they are and use a new folder.
7. Never print or read secrets. Never put the owner's name, email or project in a request.
8. Python and TypeScript are the *source of truth to read*, not code to keep. Do not edit them.
9. Do the work yourself. No subagents. If one path is blocked, solve it another way and say so;
   do not stop to ask.

## What porting means

Read the old code for the behaviour: contracts in `packages/cpdi-contracts`, storage and rules
in `packages/cpdi-app-state`, HTTP in `apps/api/src/cpdi_api`, readers in `ops/runtime` and the
other packages, screens in `apps/web/src`, requirements in `docs/product/REQUIREMENTS.md` and
`docs/product/SCREENS.md`. Keep what a customer or an auditor can observe: fields, codes,
permissions, hashes, separation of duties, limits, what is refused and why. Do not keep the
shape of the code. The old application is heavy with layers, wrappers and duplicated checks;
write the shortest clear Rust that behaves the same. If something in the old application is
broken or a dead end for a person, fix it and say so in your report.

Stored data must stay readable both ways: same tables, same JSON payload fields, same canonical
hashes (`traza_kit::{canonical, digest, canon}`), same audit event names.

`node e2e/schema.mjs <SchemaName|operation.id>…` prints request and response schemas of the
contract in a compact form.

## Crates

What each slice has to do is in `docs/rewrite/<slice>.md`: its operations, pages, old files,
the Rust functions others will call and its migration numbers.

| Crate | Owns | Dev port |
| --- | --- | --- |
| `traza-kit` | Errors, canonical JSON, instants, bounded text and lists, NIT, formats, `messages/*.tsv` | |
| `traza-db` | SQLite, migrations, `Actor`, `Tx`, permissions, audit chain, idempotency keys | |
| `traza-net` | The only way out to the network, stored answers, `Lake` (one query language for local and remote tables), sample tables | |
| `traza-web` | `App`, extractors, `Routes`, jobs, search box, design system | 3900 (`examples/gallery`) |
| `traza-source` | Capabilities operators can pause, usage units and budgets, source operations | 3919 |
| `traza-access` | Local people, sign-in, members, service accounts, billing, health, `dev::serve` | 3920 |
| `traza-cases` | Cases, policies, review queue, drafts, identity decisions, library, lifecycle | 3910 |
| `traza-market` | Buyers, companies, contracts by company, official lists | 3911 |
| `traza-territory` | Places, indicators, surveys, briefs, scenarios, metrics | 3912 |
| `traza-geo` | City layers, tiles, hexagons, selections, geo briefs | 3913 |
| `traza-records` | Documents, extraction, requests to counterparties, ownership | 3914 |
| `traza-work` | Portfolios, batches, watches, changes, webhooks | 3915 |
| `traza-reports` | Private lists, reports, shares, their retention | 3916 |
| `traza-research` | Investigations, guarded query, document search, assistant | 3917 |
| `traza-admin` | Help requests, feedback | 3918 |
| `traza-atlas` | Catalogue of every government dataset, column mapping, download plan | 3921 |
| `traza` | Wiring, command line, home, settings, demonstration, checkpoints | 3000 |

Every slice exports the same three things:

```rust
pub fn routes() -> Routes;            // pages, forms and API operations
pub fn install(app: App) -> App;      // app.with(Service).finder(Finder).job("name", every, run)
pub struct Hooks;                     // impl traza_cases::Hook, when the slice extends cases
```

`traza_cases::Hook` (`crates/cases/src/lib.rs`) is how a slice takes part in cases without the
case crate knowing it: extra approval gaps, evidence drawings, readers, guards, retention.

## How code looks

`crates/cases` is the model. Read `store.rs`, `api.rs`, `ui/mod.rs`, `ui/tasks.rs` and
`ui/queue.rs` before writing. Then read `crates/web/src/ui/*.rs` (all components) and
`crates/db/src/tx.rs`.

- **Names** say what a thing is to a person: `Batch`, `admit`, `quotes`. No `Manager`,
  `Repository`, `Dto`, `Impl`, no numbered phases, no internal codes from the old project.
- **Types carry the rules.** `Str<MIN, MAX>`, `Text` (1–1000), `Note` (0–4000), `Identifier`,
  `Digest`, `List<T, MAX>`, `Limit<DEFAULT, MAX>`, `At`, `rust_decimal::Decimal` for money.
  `choice!` for closed lists with their Spanish label. `impl Check` with `rule!(cond, "CODE",
  "field")` for rules across fields, `unchecked!(T)` when there are none. Bodies and forms use
  `#[serde(deny_unknown_fields)]`.
- **Services are functions over a transaction**: `fn create(tx: &Tx, body: &Create, key: &Key)
  -> Result<Thing>`. The first line checks the permission with `tx.require("…")`. Tenancy is
  `tx.tenant()?` in every query. Never build SQL from input; bind values.
- **Changes are atomic, repeatable and audited.** One `caller.write(|tx| …)` per command. The
  same `Key` with the same request returns the first result, with another request it is a
  conflict (`Tx::once` for new tables, or the operation table the old schema has). Every change
  calls `tx.audit(Event::new(…))` with the old event name.
- **Never hold a transaction across `.await`.** Read, wait for the source, then write and check
  that nothing moved meanwhile.
- **Errors** are `traza_kit::Error` built by kind: `Error::missing("CODE", "Mensaje.")`. The
  message is what a person reads: what happened and what to do, in Spanish. Validation rules only
  carry a code; its text goes in `crates/kit/messages/<slice>.tsv` as `CODE<TAB>Mensaje`.
- **No panics** on input or stored data, no `unwrap` outside of startup, no `todo!`, no
  `#[allow]`, no dead code, no commented code.
- **Comments** explain why, in English, only where the code cannot. One short `//!` per file.
- Files stay under about 500 lines, functions under about 60. Prefer three clear similar lines
  to an abstraction used once.

### An API operation

```rust
Routes::new().api(Method::POST, "/v1/portfolios", "portfolios.create", create)

async fn create(caller: Caller, key: Key, Body(body): Body<CreatePortfolio>) -> Out<Created<Portfolio>> {
    Ok(Created(caller.write(|tx| portfolio::create(tx, &body, &key))?))
}
```

`Body<T>` checks `T`; `Query<T>` too. `Out<T>` turns errors into the published error shape. The
operation identifier must be the one in the contract: a parity check compares them all.

### A page

```rust
async fn list(caller: Caller, Query(q): Query<Filters>) -> Out<Page> {
    let page = caller.read(|tx| portfolio::list(tx, &q))?;
    Ok(Page::new("Portafolios", Section::Work)
        .lead("Grupos de empresas que sigues juntas.")
        .actions(ui::main_btn("/work/portafolios/nuevo", "Crear portafolio"))
        .body(html! { … }))
}
```

### A form

A form posts to its own address, changes something and answers with `redirect_with(address,
"Portafolio creado")`. Failures come back as a message beside the field named in the error.

```rust
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewPortfolio { name: Str<1, 200>, #[serde(default)] note: Note, due: Option<NaiveDate> }
unchecked!(NewPortfolio);

async fn add(caller: Caller, Form(key, form): Form<NewPortfolio>) -> Out<Response> { … }
```

- Empty fields are not sent to the struct, so use `Option` or `#[serde(default)]`.
- Repeated rows use names ending in `[]` with `#[serde(rename = "label[]")]` and `Vec`; empty
  values stay so rows remain aligned. `data-add="#list"` clones the `<template>` inside the list,
  `data-remove` removes the closest `data-item`.
- A handler that answers a form with a `Page` shows it in place. That is how previews work.
- Search and filter forms use `ui::swap_form(action, "#region", …)` and refresh that region.
- Work in progress: give the region an `id` and `data-poll="2000"`; it refreshes until the
  attribute disappears.
- A tab of a case uses `traza_cases::ui::Sheet` (`Sheet::load`, `.page(body)`, `.form(path, …)`)
  and `traza_cases::ui::back(case, tab, "Hecho")`.

### Reading a public source

```rust
let lake = app.get::<Lake>();
capability::require(app, capability::BUYERS)?;
let rows = lake.select(&Select::from("jbjy-vk9h").columns(COLUMNS)
    .filter(all([eq("nit_entidad", nit), gte("fecha_de_firma", since)]))
    .desc("fecha_de_firma").limit(50)).await?;
```

A `Select` runs as SQL on a downloaded or sample table and as SoQL at the portal. `rows.evidence`
says what was asked, when, and whether it was complete; keep it with every fact you show and pass
it to `Page::origin`. Sources that are not Socrata tables (lists in XML or CSV, workbooks, map
services) get a reader that turns the file into rows of a lake table, fetched through `Net`.
Column names and meanings come from the old readers and from the catalogue
(`releases/native_stack_r1/data/socrata-public-metadata-registry.jsonl.gz`), never from guesses.

### Sample tables

`crates/<slice>/sample/<name>.json`:

```json
{"dataset": "jbjy-vk9h", "name": "SECOP II, contratos (ejemplo)",
 "columns": [["nit_entidad", "Text"], ["valor_del_contrato", "Number"], ["fecha_de_firma", "Calendar date"]],
 "index": ["nit_entidad"],
 "rows": [{"nit_entidad": "999000201", "valor_del_contrato": "125000000", "fecha_de_firma": "2026-03-02T00:00:00.000"}]}
```

Use the real column names and the exact value formats of the portal (numbers as text, dates with
milliseconds). Export them as `pub const SAMPLES: &[&str] = &[include_str!("../sample/….json")]`.
Everything in them is invented. One dataset belongs to one slice: `market` owns SECOP, company
directories and official lists; `territory` owns statistics, surveys and places; `geo` owns city
layers. To use another slice's tables in your dev server, add that crate to `[dev-dependencies]`.
All slices share this cast so that a person can follow one company through the whole
demonstration:

| Company | NIT | City | Does |
| --- | --- | --- | --- |
| Papeles del Llano SAS | 999000101 | Bogotá D.C. | Papelería al por menor, CIIU 4761 |
| Oficina Clara Ltda | 999000102 | Medellín | Artículos de oficina, CIIU 4669 |
| Suministros Andinos de Muestra SAS | 999000103 | Cali | Papelería y aseo, CIIU 4690 |
| Construcciones Río Claro SAS | 999000104 | Bucaramanga | Obras civiles, CIIU 4290 |
| Café Monte Verde SAS | 999000105 | Manizales | Trilla y tostión de café, CIIU 1061 |

Buyers: Alcaldía de Ejemplo (999000201), Hospital San Ejemplo ESE (999000202), Gobernación de
Muestra (999000203), Institución Educativa La Muestra (999000204). A listed person or company
with a name similar to Papeles del Llano appears in the sample of official lists, so that a
review has something to resolve. Real places, codes (DIVIPOLA, CIIU, UNSPSC) and the names of
public datasets are fine. Real companies, people and amounts are not.

## Interface

Spanish of Colombia, `tú`, short plain sentences. Say what things are to the person, never how
the system is built: no "tenant", "hash", "payload", "workflow", "endpoint", "MVP", no internal
codes on screen. Buttons say exactly what happens ("Guardar cotización") and the confirmation
repeats it ("Cotización guardada"). Sentence case everywhere. No colons, long dashes, middle dots
or arrows as decoration; no all-caps labels; no exclamation marks. Absence of data is never
"todo bien": say what was not found, where, and as of when.

Design: a map sheet. Dark green bar with the search box, a rail, one white sheet. Hierarchy comes
from type and space, not from boxes: do not wrap things in cards, do not nest bordered blocks, do
not add icons or colours that carry no meaning. Use the components of `traza_web::ui`:

- `Page` (title, `lead`, `crumb`, `actions`, `body`, `origin`), `tabs`, `chips`, `items`,
  `table`, `facts`, `facts_lines`, `figures`, `history`, `steps`, `pager`, `empty`, `note`,
  `more` (folded detail), `dialog`, `menu`, `chart::Chart`.
- `line(Line::…)` tells how sure a statement is (from the source, calculated, to review, missing).
  `mark(Mark::…)` tells how far something has gone (open, half, full, due, stopped).
- Layout classes: `split` (main column and `aside`), `stack`, `stack tight`, `row`, `cols`,
  `narrow`, `filters`, `muted`.
- Need something else? Add a small component to your crate first; propose it for `web` in your
  report if others would use it. Do not write page-specific CSS unless the page is a map or a
  drawing.

Every page works at 375, 768, 1024 and 1440 pixels without horizontal scroll, with the keyboard,
and with nothing loaded yet. Every list has its empty state with the next useful action. Every
dangerous action says what will happen before it happens.

## Checking your work

```sh
npm ci --prefix e2e                              # once; the browser is already installed
cargo fmt -p traza-<crate>
cargo clippy -p traza-<crate> --all-targets      # no warnings
TRAZA_DATA=$(mktemp -d) cargo run -p traza-<crate> --example dev
node e2e/shoot.mjs http://localhost:<port> <folder> 1440,375 /path /other
cd e2e && BASE_URL=http://localhost:<port> npx playwright test <slice>
```

`examples/dev.rs` calls `traza_access::dev::serve(port, SAMPLES, routes, build)`. It opens as the
local owner; the cookie `traza-persona=usr_marta` switches to a second person for steps that need
two. `routes` may merge other slices' routes when a journey crosses them.

Look at every page you build, at desktop and phone width, before calling it done. Use the page as
a person would: fill the forms, make the mistakes, follow the links.

Specs run twice: alone against your dev server, and later all together against the whole binary
with everybody's sample data. Create what you need with unique names, never assume an empty list,
an order or that you are the only one writing, and find things by role and visible text.

## Definition of done for a slice

- Every operation listed for the slice is registered and behaves like the contract.
- Every page works on the sample data: it answers the question a person came with, every action
  runs, every link leads somewhere.
- Hooks, finder and jobs the slice needs are in `install` and `Hooks`.
- `e2e/tests/<slice>.spec.ts` covers the main journeys of the slice and passes.
- Clippy and fmt are clean, and nothing is left "for later".
- The report says: what works and was tried in the browser, what differs from the old
  application and why, additions to shared crates, and anything not verified.

## State

| Slice | State |
| --- | --- |
| kit, db, net, web | Done |
| cases | Cases, policies and review queue done. Library, drafts, identity, lifecycle in progress |
| everything else | See the working list kept by the coordinator |

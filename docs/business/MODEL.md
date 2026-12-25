# Traza as a business

Written on 24 December 2026. How to read the numbers:

- A number with a link is **documented**. Every link was opened that day. What a vendor says about itself is a claim.
- **(C)** is counted on the catalogue of 31 August 2026 with the finished mapping: from `inventory.md`, which the rewrite branch keeps in this folder (commit c578d0e), or, for what it does not count, by me with the same engine. Rows and dates are what the portal publishes. Nobody checked them.
- **(E)** is an estimate that shows its arithmetic. **(A)** is an assumption nobody has tested.
- One dollar is [COP 3,405.82][trm] or [€0.9364][eur].

This folder shows costs and weak points. Keep it out of any public copy of the repository.

## The answer

**Sell first to companies that live from State contracts**: builders, engineering and supervision firms, technology and health suppliers. [17,630 micro, small and medium companies][win] won public contracts in 2023. Start with those that sell the State about COP 1,000 million a year or more (A). US$99 a month is 0.4% of that. For the average winner it would be 2.4% (E: COP 3 trillion ÷ 17,630 = COP 170 million a year), which is too much. I found no count of those. The contracts table will give it.

**Sell what their current tools leave out.** Before they bid: how that public body buys, who competes and how many days it takes to pay. After they win: the additions, suspensions, guarantees, invoices and payments of the contract. The State publishes 20.8 million payment records and 76% carry the real payment date (C). [The law gives 60 days to pay a small company][pay60], and [Invías alone owed its contractors about COP 438,000 million in February][invias]. No vendor page I read shows payment days for Colombia. [One vendor shows them for the Dominican Republic][gremia], so this is only a head start.

**Why it is worth the price.** A company that sells COP 1,000 million a year and is paid 90 days later than it expected carries COP 247 million more in unpaid invoices. At 20% a year (A) that costs COP 49 million, twelve times a year of Equipo (E). Knowing it before the bid lets the company price it or walk away.

**Charge US$99 a month (COP 340,000) per company, for up to ten people.** It is today's price. Beside it, US$29 for one person and US$299 to connect other systems.

**It costs about US$293 a month to run**, plus about US$11 for each US$99 customer (E).

**It covers its bills with customer 4.** With customer 17 it also pays 30 hours a month of the founder at US$30 an hour. If half the customers take the cheapest plan, that number is 20. With two new customers a month and 4% leaving (A), it arrives in month 12.

**It is a small business.** In that middle case it sells about US$2,600 a month after two years. Those two years leave US$26,600 in cash, and the founder's hours in them are worth US$27,000 (E), so real profit starts in the third year, with about US$12,300. Building what is missing is not in these numbers.

**It cannot be sold today.** The real tables are not loaded, it runs from one house, there is one plan and no Colombian invoice, and no genuine sale has been recorded. `PRODUCT.md` lists what to build, and its first seven items come before charging anyone.

**Second, compliance teams**, when a lawyer clears the company file. [8,222 companies][ss25] had to report their anti-laundering and ethics programmes, and must adjust to the new rules by [31 May 2027][circ].

## What we have

The catalogue lists 8,390 tables and 3,258 million rows. Do not sell it by its size. Only 1,873 tables changed in the last year, and only 571 (7%) also cover the country, have a thousand rows or more and are not paperwork, and they hold 75% of the rows (C).

| Topic | Tables that matter (rows) | Publisher and freshness | For a paying customer |
|---|---|---|---|
| State contracts | Contracts `jbjy-vk9h` (6.0M), processes `p6dx-8zbt` (8.7M), offers `wi7w-2nvm` and `b28v-edj8` (74.4M), payments `uymx-8p3j` (20.8M), guarantees `gjp9-cutm` (7.0M), additions `cb9c-h8sn` (27.1M), suspensions `u99c-7mfm` (0.8M), purchase plans `9sue-ezhx` (19.6M) | Colombia Compra, daily | **Strong.** They join by contract, process and NIT. The product lives here |
| Public money | Local spending `4f7r-epif` (12.2M), projects with their contracts `uwns-mbwd` (1.6M) | Contraloría, quarterly. DNP, daily | **Good** beside a public body or a municipality |
| Companies | Trade register `c82u-588k` (9.4M, 67% with NIT), financial statements `6hqw-m3dm` and three more (43.7M) | Chambers, monthly. Supersociedades, July 2026 | **Good** after the legal check |
| Sanctions | Contract fines `it5q-hg94` (543) and `4n4q-k399` (1,707), SIC `73dx-n59j` (3,938), INVIMA `rq4n-pzga` (3,789) | Current | **Looks rich and is thin.** SIC gives a name without NIT |
| Municipalities | 2,326 tables name one, 763 changed in the last year | Many | **Good** as context. Property sales `7y2j-43cv` stop in April 2025 |
| Health, farming, fuel, climate | Health registrations `ui32-p9f2` (1.4M), farm credit `jjvv-55ck` (3.0M), fuel `339g-zjac` (6.9M), rain `s54a-sgyg` (165M) | INVIMA, Finagro, MinEnergía, IDEAM, 2026 | **Later.** Fresh, but each needs its own buyer |
| Transparency paperwork | Lists of documents, reserved information and publication schemes | 3,306 tables | **Nothing to sell.** 39% of the tables, 0.04% of the rows. They could grade each body's transparency, but the Procuraduría already publishes that index (`im79-n45d`) |

Also leave out 3,253 tables untouched for three years and most of the 4,165 that speak of a single place (C). Publishers keep the update frequency they declare in 30% of the tables, so Traza must show the date of the data and not the promise. Where the portal counts filled cells, the contract tables are 87% to 100% full. It gives no count for contracts, current offers and invoices (C). Full does not mean right.

Three keys join the rest: municipality in 2,326 tables, contract or process in 139, and NIT in 394, or 311 without the internal operator numbers of public utilities, which the engine also reads as NIT (C).

The other catalogue, 13,730 geographic services and resources, has no licence recorded. It waits.

## What we can build

| Product | Question it answers | Behind it | Who pays for the answer today | What is honest to promise |
|---|---|---|---|---|
| **Public body** | How does it buy, how often does it add money or suspend, how many days does it take to pay? | Processes, offers, contracts, additions, payments, local spending | Contractors. Rivals show what it buys and who wins | What it recorded in SECOP II, and how many payments have no date |
| **Contract** | What has happened since it was signed? | Contracts, additions, suspensions, guarantees, progress `mfmm-jqmq`, invoices `ibyt-yi2f`, payments | Contractors, supervisors, insurers. They open each record by hand | Recorded events, not the state of the works. The table of additions gives date, kind and reason, but no amount (C) |
| **Market** | What will be bought, who competes, at what price? | Purchase plans, processes, offers | Contractors, from COP 25,000 a month | No better than rivals. A plan is not a commitment to buy |
| **Company** | What does the State publish about it? | Register, financial statements, contracts, offers, fines | Compliance and credit teams, per report | Found, not found here on this date, or not consulted. Never "clean" |
| **Municipality** | How much public money, for what, with whom? | Local spending, projects, contracts, population | Consultancies, with free State dashboards | Official figures with their period |
| **Every table** | What does the whole State say about this NIT, contract or municipality? | Every mapped table with that key | I saw nobody selling it. Analysts do it by hand | Each answer with its table, date and meaning, and which tables did not answer |
| **Follow and batches** | What changed? Which of these 200 suppliers need a look? | The products above | Compliance teams | Changes in the source, once a day |
| **API and AI access** | The same answers inside another program | The products above | Software companies, per query. [Free connectors to SECOP exist][mcp] | A service. The data are not exclusive |

Company, every table, and API and AI access exist only because everything is mapped together.

## What we can sell, and what we must not

**Licences (C).** 8,314 tables (99%) are [CC BY-SA 4.0][bysa]. Commercial use is allowed with credit, link, licence and changes marked, and whoever receives adapted data may copy and share it. So Traza sells work (search, notices, joined files, cases, delivery) and never exclusivity. The program and the service stay ours. A downloaded table or an API answer probably carries the licence with it. Another 33 are as open or more. 19 are [no-derivatives][bynd]: link them, never join them. One, `mphh-dnns`, forbids commercial use. 23 declare nothing and stay closed until reviewed, although [the transparency law][l1712] lets third parties reuse open data. The portal credits some national tables to the wrong office (SECOP Integrado to a town hall), so credits need a list corrected by hand.

**People.** [The data protection law][l1581] lets anyone use public data without consent, but fines reach 2,000 minimum wages, about US$1.1 million (E: 2,000 × [COP 1,927,746][wage]). [The regulator says][sic] a public register is not an open permission for any use. So no search by person, no contact lists, no disciplined officials, no politically exposed people. [Polar also bans services that search or expose personal data][polaruse], and could close the account.

**Two gaps in today's mapping would break this rule in the tables we sell first (C).** The engine marks 2,172 columns as personal, but in the contracts table it leaves open the supplier's bank account number, the name of the official who authorises payment and the ID numbers of that official and of the one who authorises spending. And supplier columns mix companies with people hired by contract. Only the contracts and the register of suppliers (`qmzu-gj57`) tell them apart, so every other table needs a rule by row.

**Credit information.** [Law 1266][l1266] also protects companies. It regulates whoever gathers commercial information on companies for clients as a main activity, and asks operators to be legal entities. Traza is offered today by a natural person. No scores, no private debts, no "good" or "bad" company.

**Lists and reputation.** The OFAC list can be compared and quoted. An empty answer is never good news, and every report says so.

**For a lawyer:** whether the company file falls under Law 1266; which joined tables and API answers count as adapted material; the use of register data about sole traders; terms and data processing agreement. [One firm publishes COP 781,173 per written opinion][nexo]. **For an accountant:** whether the service is excluded from IVA as [cloud computing][dian], and whether the simplified tax regime costs less.

## Who buys

Times are assumptions.

| | Segment and size | Job and trigger | Who signs, how long | Verdict |
|---|---|---|---|---|
| 1 | Companies that sell to the State. [17,630 small winners][win]. About 39,000 registered bidders (E: [1,926 in Bucaramanga][rup] ÷ [4.96% of companies in Santander][dane]) | Choose where to bid and get paid. [Purchase plans by 31 January][paa], register renewal in April, a late payment | Manager, 2 to 6 weeks | **First** |
| 2 | Compliance teams. [8,222 companies][ss25] and [3,688 transport firms][st] | Show each counterparty was checked. [31 May 2027][circ], and a new duty to have a policy for dealing with the State | Compliance officer and legal representative, 1 to 3 months | **Second**, beside their list provider |
| 3 | Consultancies and law firms. No useful count: [184,433 professional service companies][dane] | Bids and reports for clients | Partner, weeks | Buy the same plans and bring clients |
| 4 | Insurers and lenders. [Factoring moved COP 5.8 trillion in 2024][fact]. Number of insurers not found | Watch the contracts they guarantee or finance. [Bonds on State contracts grew 34.6%][bonds] | Risk and legal, 6 to 12 months | Wait for them to ask. Private contract |
| 5 | Software companies. [42,963 in information and communications][dane] | Put the data in their product | Head of product, 1 to 3 months | Third plan, by request |
| 6 | Farming ([36,612][dane]), real estate ([59,746][dane]), health | Prices, land, permits | Varies | Each is another product |
| 7 | Public bodies. [8,898][cce24] | Compare prices and suppliers | Public tender | Budgets are [being cut][half], and Polar excludes government services |
| 8 | Media and civil society. No count found | Investigate | Nobody pays (A) | Free access. They bring visits and trust |

The first market is large: [COP 174.8 trillion went through the State's platforms in 2025][gestion], and [the national government must run every contract there][dir08]. Its weakness is crowded alerts. Compliance has a legal duty and a date, but needs the lawyer first.

## Competitors and prices

| In Colombia | Price | What they do better |
|---|---|---|
| [LicitaLAB][llab] | COP 249,000, 339,000 or 629,000 a month for one user, 59,000 to 149,000 per extra user | Brand, WhatsApp notices, AI that reads tender documents, connection to Claude and ChatGPT |
| [GremIA][gremia] | COP 200,000 per user a month, 160,000 paid yearly | Checks requirements with AI, explains lost tenders |
| [LicitaYa][lya] | COP 49,999 to 129,999 a month | Price, free radar of purchase plans |
| [Leadcitaciones][lead] | COP 25,000 a month | Cheap notices |
| [Certia][certia] | 1,000 checks for COP 550,000 to 1,200,000, valid for a year | Lists, certificates, API |
| [Tusdatos][tusdatos] | COP 18,000 per company report | Background checks, connection to AI tools |
| [Verifik][verifik] | US$0.15 to 0.30 per query | API for software companies |

I found no public price for Informa (only units), Compliance.com.co, Inspektor, Stradata or Truora.

Abroad: [Stotles][stotles] £99 a month and from £475, [HigherGov][highergov] US$500 a year for one user and US$2,500 for ten, [GovTribe][govtribe] US$1,900 per seat a year, [OpenCorporates][opencorp] £2,250 to £12,000 a year, [OpenSanctions][opensanc] €0.10 per query.

Notices and list checks are already cheap here. Traza only has to be no worse. It can honestly win in four places: payment days, the life of a contract in one page, a decision saved with its evidence, and price per company. Five people cost COP 655,000 on LicitaLAB's middle plan (E: 339,000 + 4 × 79,000) and COP 340,000 on Traza.

## Plans and prices

| | Persona | Equipo | Integración |
|---|---|---|---|
| Month | US$29 or COP 99,000 | US$99 or COP 340,000 | US$299 or COP 1,020,000 |
| Year, paid at once | US$290 | US$990 | US$2,990 |
| People | 1 | 10 | 30 |
| Followed by email | 10 | 100 | 2,000 |
| Companies checked a month | 30 | 500 | 5,000 |
| Rows downloaded a month | 5,000 | 100,000 | 1,000,000 |
| Answers to AI and other systems a month | None | 2,000 | 100,000 |
| Products | Public body, market, contract | Also municipality, and company when it opens | Also automatic notices, and every table when it opens |

Persona sits between the cheap alerts and GremIA. It has to sell without calls or set-up. Equipo costs what LicitaLAB asks for one user. Integración is near what HigherGov and OpenCorporates charge a year, but no Colombian price confirms it (A), so sell the first two by hand before building more for it.

Everyone can try Equipo for 14 days without a card. Whoever already pays US$99 keeps the price and everything they have, without limits.

**Private contract**, from US$9,000 a year in advance, for insurers, lenders and own installations (E: 40 hours to start and 6 a month at US$30, plus a server, cost US$4,630). **Resellers** such as chambers of commerce get 30% off, the discount [Cali's chamber already gets elsewhere][elpais]. Equipo still leaves US$46 a month after support (E).

## Unit economics

**Fixed, each month:** server with 64 GB of memory [€99][hetzner], backups [€3.20][box], Cloudflare [US$5][cf], electronic invoices [COP 49,900][alegra], accountant COP 550,000 (middle of [COP 300,000 to 800,000][conta]), payouts US$2. Total **US$293** (E). Disk needs are a guess: 24 tables and 255 million rows, 65 to 160 GB (E: 5,400 million cells at 12 to 30 bytes (A)). Once: company registration [about COP 210,000][sas] three legal opinions, US$690, and the server's set-up, US$52 (E).

| Each customer, each month (E) | Persona | Equipo | Integración |
|---|---|---|---|
| Price | 29.0 | 99.0 | 299.0 |
| [Polar][polar], 6.5% + US$0.50, and payout, 1.5% (A) | −2.8 | −8.4 | −24.4 |
| Files, email and refunds (A) | −0.6 | −2.5 | −9.0 |
| **Left for fixed costs** | **25.6 (88%)** | **88.1 (89%)** | **265.6 (89%)** |
| Support at US$30 an hour: 6, 30 and 90 minutes (A) | −3.0 | −15.0 | −45.0 |
| **Left after support** | **22.6 (78%)** | **73.1 (74%)** | **220.6 (74%)** |

A local gateway costs less: [2.65% + COP 700 + IVA][wompi], US$3.4 on Equipo (E). AI is not a real cost. Customers connect the assistant they already pay for, and a written summary of 20,000 words of input costs under one cent on [the cheapest Claude model][claude] (E).

```text
customers(m)     = new × (1 − (1 − leaving)^m) ÷ leaving
sales(m)         = customers(m) × 84.0      50% Persona, 40% Equipo, 10% Integración (A)
cash(m)          = customers(m) × 74.6 − 293
after founder(m) = customers(m) × 62.6 − 293 − 30 hours × US$30
break-even       = 293 ÷ 88.1 = 4 Equipo customers
                   1,193 ÷ 73.1 = 17 Equipo customers, or 1,193 ÷ 62.6 = 20 with the mix
```

| US$ a month, at month 6 / 12 / 24 | Customers | Sales | Cash | After paying the founder | The 24 months added up, cash and after the founder |
|---|---|---|---|---|---|
| **Slow:** 0.5 new a month, 6% leave | 3 / 4 / 6 | 217 / 367 / 541 | −100 / 33 / 188 | −1,031 / −919 / −789 | 365 and −22,423 |
| **Middle:** 2 new, 4% leave | 11 / 19 / 31 | 912 / 1,627 / 2,623 | 518 / 1,152 / 2,037 | −513 / 19 / 762 | 26,582 and −424 |
| **Good:** 5 new, 3% leave | 28 / 51 / 86 | 2,338 / 4,286 / 7,260 | 1,784 / 3,514 / 6,154 | 550 / 2,001 / 4,217 | 82,891 and 46,826 |

Even 86 customers are 0.5% of those 17,630 companies (E). The limit is the founder's time, not the market. The 30 hours include selling, 12 for two customers a month, and the care of data and accounts (A). Support is counted apart. In the good case most customers must arrive alone, because five sales by hand would take all 30 hours.

[The median software company loses 6.1% of customers a month at prices under US$25 and 2.2% above US$500][churn], and [products with a trial get 3.6 paying customers per 1,000 visitors][conv]. Two new customers a month need about 560 visitors (E).

Taxes: income tax is [35% of profit][bu]. Cloud services stay out of IVA today and [would pay 5% from 2028][bu] under a law approved on 21 December that awaits signature. City tax is not included.

**What must be true:**

- Fewer than 10% leave each month. With two new customers a month, above that Traza never holds 20 (E: 2 ÷ 0.105 = 19).
- One in ten takes Integración. Without it, break-even is 27. If everyone takes Persona, it is 53.
- The founder keeps to 30 hours a month. At US$50 an hour, break-even is 33.

## The first ten customers

1. **Prove the payment days.** Load that table first and compare 20 contracts by hand with SECOP. If the dates are bad, lead with the life of the contract.
2. **Open a free page for each public body** with enough payments: what it buys, offers it receives, days to pay. It brings visits without taking the founder's time. SECOP has [8,898][cce24].
3. **Choose 30 companies** that won with three or more public bodies last year. The product itself finds them. Use the contact each company publishes, never the registers.
4. **Show 30 minutes with their own data:** the five public bodies they sell to and the days each one took.
5. **Offer** 14 days, one set-up session and Equipo at US$99, or ten months for a year. No discounts and no custom work.
6. **After customer five**, offer the reseller terms to one chamber of commerce or guild.

Demonstrations can start with items 1 to 4 of `PRODUCT.md`. The best months are January to April, when plans are published and registers renewed. If one demonstration in four buys, each customer costs 6 hours, US$180, recovered in 2.5 months (A).

**Measure** demonstrations, trials, payments, accounts opened each week, hours per customer and the reason for every no. **Stop** if 20 demonstrations bring fewer than 3 payments, and change the segment or the offer.

## Risks

| Risk | What would prove the plan wrong | Cheapest test |
|---|---|---|
| Payment dates are bad or cover too little | Fewer than half of the contracts checked match | Step 1, one table and one day |
| Nobody pays US$99 for this | Under 3 payments in 20 demonstrations | Steps 3 to 5 |
| GremIA brings payment days to Colombia | It appears on its page | Look once a month. The contract page is the answer |
| The company file needs a permit | The lawyer says so | One written opinion before opening it |
| Polar closes the account | A warning or a review | Describe the product to Polar before launch and keep a local payment ready |
| SECOP changes. A [new platform was announced in 2025][newsecop], and [not contracted by July 2026][handover] | Columns change or stop | The daily check of columns already planned |
| Customers leave | Over 10% a month | Ask whoever did not enter for two weeks |
| The founder has no time | Over 30 hours a month | Write the hours down from day one |

## Decisions for the owner

| Decision | Recommendation | If nothing is done |
|---|---|---|
| 1. Allow the download of real tables | Yes, 24 tables, payments first | There is nothing to sell |
| 2. First segment | Companies that sell to the State | Traza keeps speaking to everyone |
| 3. Plans and prices | The three of `plans.toml` | One plan, no trial, no yearly payment |
| 4. Sell as a company | Register it before the first sale | The founder answers personally, purchasing teams may refuse the supplier (A), and the company file stays closed |
| 5. Invoice in pesos | Yes, beside Polar | A Colombian customer must [issue its own document, and may owe a withholding, to pay abroad][abroad] |
| 6. Leave the house | Rent the server before the first sale | No promise of service is possible |
| 7. Licence of the new code | Keep it private until deciding. It says Apache-2.0, which lets anyone sell it | Whatever is published can be resold |
| 8. People in the data | Approve the rule: companies only, no search by person. The plan of the new application opens `/screening` to people | Risk of fines and of losing Polar |

[trm]: https://www.noticiascaracol.com/economia/precio-del-dolar-hoy-en-colombia-la-trm-completa-tercera-caida-este-martes-22-de-diciembre-de-2026-so35 "Noticias Caracol, 22 December 2026"
[eur]: https://www.infobae.com/espana/2026/12/23/tipo-de-cambio-dolar-euro-y-proyecciones-de-este-23-de-diciembre/ "Infobae, 23 December 2026"
[win]: https://www.portafolio.co/emprendimiento/de-1-3-millones-de-contratos-estatales-apenas-el-2-2-fue-para-mipymes-639244 "Portafolio, 5 September 2025, citing Colombia Compra Eficiente"
[pay60]: https://normograma.supersalud.gov.co/compilacion/docs/ley_2024_2020.htm "Ley 2024 de 2020, article 12: 60 days from acceptance of the invoice, subject to the cash plan"
[invias]: https://www.semana.com/nacion/articulo/a-contratistas-de-invias-no-les-pagan-desde-hace-meses-son-mas-de-430-mil-millones-de-pesos-en-facturas-atrasadas-que-ponen-obras-en-riesgo/202608/ "Semana, 28 February 2026"
[gremia]: https://elpaislicita.com/ "GremIA, formerly El País Licita. Prices before IVA"
[ss25]: https://www.supersociedades.gov.co/documents/107391/9069942/04_Informe_Rendicion_de_Cuentas_2025.pdf "Supersociedades, accountability report 2025"
[circ]: https://www.supersociedades.gov.co/documents/107391/9735612/Circular+Externa+100-000020+de+2+de+julio+de+2026.pdf "Circular Externa 100-000020 of 2 July 2026, sections 9.28 and 9.29"
[mcp]: https://github.com/juandavidsernav/secop-mcp-server "One of the community connectors"
[bysa]: https://creativecommons.org/licenses/by-sa/4.0/legalcode.en
[bynd]: https://creativecommons.org/licenses/by-nd/4.0/legalcode.en
[l1712]: https://www.funcionpublica.gov.co/eva/gestornormativo/norma.php?i=56882 "Ley 1712 de 2014, article 6"
[l1581]: https://www.funcionpublica.gov.co/eva/gestornormativo/norma.php?i=49981 "Ley 1581 de 2012, articles 10 and 23"
[l1266]: https://www.funcionpublica.gov.co/eva/gestornormativo/norma.php?i=34488 "Ley 1266 de 2008, articles 3 and 11"
[wage]: https://dapre.presidencia.gov.co/normativa/normativa/DECRETO%20No.%201985%20DEL%2023%20DE%20DICIEMBRE%20DE%202026.pdf "Minimum wage for 2027"
[sic]: https://sedeelectronica.sic.gov.co/sites/default/files/normatividad/062017/RAD17096489de31May2017FinalidadDatosCamaras.PDF "SIC opinion 17-096489 of 31 May 2017, not binding"
[polaruse]: https://polar.sh/docs/merchant-of-record/acceptable-use
[nexo]: https://nexo.legal/sagrilaft/
[dian]: https://normograma.dian.gov.co/dian/compilacion/docs/oficio_dian_13566_2026.htm "DIAN, 3 August 2026"
[rup]: https://www.vanguardia.com/area-metropolitana/bucaramanga/2026/04/07/camara-de-comercio-alerta-que-se-vence-el-rup-en-bucaramanga-fechas-requisitos-y-como-renovarlo/ "Vanguardia, 7 April 2026"
[dane]: https://www.dane.gov.co/files/operaciones/REE/doc-Panorama-REE-2022-2024.pdf "DANE, business register 2024. By sector, legal entities only"
[paa]: https://www.licitaya.co/paa-inteligencia
[st]: https://www.supertransporte.gov.co/documentos/2026/Abril/Planeaci%C3%B3n_21/Segmentacion_ST_VFeb.pdf "Supertransporte, February 2026"
[fact]: https://www.larepublica.co/finanzas/el-factoring-y-el-confirming-financiaron-5-8-billones-en-las-empresas-durante-2024-4372712 "La República. Factoring and confirming"
[bonds]: https://revista.fasecolda.com/index.php/revfasecolda/article/download/1170/1105/2034 "Fasecolda, first quarter of 2026"
[cce24]: https://www.colombiacompra.gov.co/wp-content/uploads/2025/08/Caracterizacion-Usuarios-y-Grupos-de-Valor-OF-1.pdf "Colombia Compra Eficiente, July 2025"
[half]: https://www.elheraldo.co/politica/2026/12/21/ley-de-rescate-economico-que-quedo-que-cambio-y-que-se-cayo-tras-la-conciliacion-en-el-congreso/ "El Heraldo, 21 December 2026. Awaits signature"
[gestion]: https://www.colombiacompra.gov.co/wp-content/uploads/2026/01/INFORME-DE-GESTION-2025-VERSION-VF-1.pdf "Colombia Compra Eficiente, 2025 report, page 20"
[dir08]: https://cancilleria.gov.co/normograma/compilacion/docs/directiva_presidencia_0008a_2026.htm "Directiva Presidencial 08 of 1 December 2026"
[llab]: https://www.licitalab.co/planes
[lya]: https://www.licitaya.co/
[lead]: https://www.leadcitaciones.info/precios
[certia]: https://certia.info/
[tusdatos]: https://empresas.tusdatos.co/precios
[verifik]: https://verifik.co/pricing
[stotles]: https://www.stotles.com/pricing
[highergov]: https://highergov.com/pricing/
[govtribe]: https://govtribe.com/pricing
[opencorp]: https://opencorporates.com/pricing/
[opensanc]: https://www.opensanctions.org/api/
[elpais]: https://www.elpais.com.co/licita/el-estado-colombiano-abre-sus-puertas-como-encontrar-oportunidades-de-negocio-con-la-plataforma-el-pais-licita-2857.html "El País"
[hetzner]: https://www.hetzner.com/dedicated-rootserver/matrix-ax/ "AX42, before taxes, €49 to start"
[box]: https://www.hetzner.com/storage/storage-box "1 TB"
[cf]: https://developers.cloudflare.com/workers/platform/pricing/
[alegra]: https://www.alegra.com/colombia/facturacion-electronica/precios/
[conta]: https://blog.alegra.com/colombia/cuando-contratar-a-un-contador/
[sas]: https://colombiatramita.co/empresa-emprendimiento/calculadora-costos-emprender/
[polar]: https://polar.sh/resources/pricing "Starter plan, card issued outside the United States"
[wompi]: https://wompi.com/es/co/planes-tarifas/
[claude]: https://platform.claude.com/docs/en/about-claude/pricing
[churn]: https://chartmogul.com/blog/good-customer-churn-rate/ "ChartMogul, February 2022"
[conv]: https://chartmogul.com/reports/saas-conversion-report/ "ChartMogul, February 2026"
[bu]: https://www.bu.com.co/sites/default/files/2026-12/Newsflash_Reforma_tributaria_Ley_Rescate_Fiscal_vfinal.pdf "Brigard Urrutia, December 2026"
[newsecop]: https://www.eltiempo.com/economia/finanzas-personales/desaparecera-el-secop-gobierno-nacional-anuncia-cambios-y-alista-un-nuevo-sistema-de-compras-publicas-3425508 "El Tiempo, February 2025"
[handover]: https://www.colombiacompra.gov.co/wp-content/uploads/2026/07/Informe-de-empalme-entre-gobiernos-2022-2026.pdf "Colombia Compra Eficiente, July 2026, pages 40 and 41"
[abroad]: https://siemprealdia.co/colombia/impuestos/tratamiento-fisca-de-pagos-al-exterior-soportes-dian/ "1 June 2026"

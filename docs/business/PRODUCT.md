# What Traza needs in order to be sold

Written on 24 December 2026, in order of value. `MODEL.md` explains who buys and `plans.toml` holds the limits.

*Area* is the file in `docs/rewrite` that owns the work. *Today* covers the old application, which is the one running, and the plans of the new one. The tests are my proposal, and (A) marks an assumption.

**Without 1 to 7 there is nothing to sell**, although demonstrations can start with 1 to 4. For the first five customers, 8, 9 and 10 can be done by hand.

## To make the first sale

### 1. Real tables, every day

*Area `source`. Today: no table is loaded. The new application shows about 60 sample contracts. The old one has loaders for six tables.*

The customer looks for a public body and finds yesterday's contracts. It takes 24 tables and 255 million rows, in this order:

1. Payments, alone and without the supplier's name and number: `uymx-8p3j`.
2. The contract, and the register of suppliers: `jbjy-vk9h`, `qmzu-gj57`, `cb9c-h8sn`, `u99c-7mfm`, `gjp9-cutm`, `mfmm-jqmq`, `ibyt-yi2f`.
3. The market: `p6dx-8zbt`, `wi7w-2nvm`, `b28v-edj8`, `9sue-ezhx`, `rgxm-mmea`, `3hdv-smhz`.
4. Fines and municipalities: `it5q-hg94`, `4n4q-k399`, `4f7r-epif`, `uwns-mbwd`.
5. Companies, only after the lawyer: `c82u-588k`, `6hqw-m3dm`, `prwj-nzxa`, `pfdp-zks5`, `73dx-n59j`, `rq4n-pzga`.

**It works when** every daily table is at most two days old for two weeks in a row, and a column that changes stops that table, keeps the last good version and warns the founder.

### 2. No people in the data

*Area `market`, with the mapping. Today: the old application compares only organizations, but `market.md` opens `/screening` to people. The mapping marks columns and leaves some open.*

The customer finds companies and public bodies, never someone hired by contract. Payments and offers do not say which suppliers are companies. The contracts and the register of suppliers do, so they decide for the rest, and a supplier they do not cover counts as a person.

**It works when** no person's name, ID number or bank account reaches the disk, and the hosted `/screening` accepts only companies.

### 3. The page of a public body

*Area `market`. Today: `/customers` covers buyers and their contracts. Payment days are planned nowhere.*

Before bidding, the customer writes the name of a town hall and reads what it buys, how many offers it gets, how often it adds money or suspends, and the days between receiving an invoice and paying it, by year. Only payments to companies count.

**It works when** 18 of 20 payments checked by hand match SECOP II, every figure opens the contracts behind it and says how many payments have no date, and fewer than 30 dated payments show no average.

### 4. The life of a contract

*Areas `market` and `cases`. Today: the old application reads contracts and their changes. Nothing joins guarantees, invoices and payments.*

The customer opens one of their contracts and sees additions, suspensions, guarantees with their end date, invoices and payments in order. What matters is saved in a case.

**It works when** three customers compare their own contracts and find nothing missing.

### 5. A rented server, and a page for security and legal teams

*Area `access` for the legal pages. No area owns the server. Today: two computers share the power and internet of one house, and the legal pages name a natural person.*

The customer's reviewers read one page: where the data is, who can read it, how it is encrypted, copied and deleted, which providers take part, how soon an incident is reported, which sources it uses, and a data processing agreement to sign. Purchasing will also ask for the seller's company papers (A), so the company must exist.

**It works when** the service runs on the rented server with both home computers off, a backup is restored in less than an hour, and the page answers the first real questionnaire. It promises no certification, and no uptime until there are six months of measurements.

### 6. A public page with prices, and one page per public body

*No area plans it. I propose the crate `traza`, with `market`. Today: searching without an account exists. Nothing explains the product, and the address is a `workers.dev` one.*

Someone searches how long a town hall takes to pay, reads the answer, sees the price and starts a trial. **The free part shows** 200 rows of any search, as today, and for each public body what it buys, the offers it receives and its days to pay in the last twelve months. Other years, the contracts behind each figure, comparisons, notices and cases need a plan.

**It works when** it has its own domain, search engines list the pages, the price is one tap away on a phone, and the founder sees each week how many visits became trials.

### 7. Notices by email

*Area `work`. Today: following is planned. Traza sends no email to customers.*

The customer follows public bodies, contracts, companies and searches, and gets one email on the days when something changed. Rivals already do it.

**It works when** yesterday's change is in today's email with its before, after and source, a weekly line says what was checked even if nothing changed, and one tap stops it.

### 8. Signing up alone and trying

*Area `access`. Today: Google sign-in and creating the workspace exist. There is no trial. The entry link exists only for local installations.*

The customer enters with Google or with a link sent by email, names the company and a public body it sells to, and uses Equipo for 14 days without a card. After that, everything saved can still be read, and one public body can be followed for free.

**It works when** five people who have never seen Traza reach the payment days of one of their public bodies in five minutes without help, and nothing is lost on day 15.

### 9. Plans, invoices and payment

*Area `access`. Today: one monthly plan in dollars, through Polar, with no genuine sale recorded.*

The customer chooses a plan by month or by year, pays in dollars by card or in pesos with a Colombian electronic invoice, and changes plan alone. By hand at first: a payment link, an invoice from the accounting program and the plan switched on by the founder.

**It works when** the customer's accountant records the invoice without writing to anyone, and a failed payment gives seven days' notice before the account becomes read-only.

### 10. Limits

*Areas `source` and `access`. Today: `/usage` is planned, and its functions are empty.*

The customer sees on `/usage` what is used and left. At 80% there is a notice. At 100%, new uses of that kind stop until the month or the plan changes, and the page offers the next plan. Nothing saved is hidden and nothing extra is charged.

**It works when** a test reaches every limit in `plans.toml`, reads the message and still opens its cases, and organizations that paid before have no limits.

## To keep customers

### 11. The team

*Area `access`. Today: it exists, with a link that must be copied by hand. It should arrive by email.*

The owner of the account invites up to ten people, says what each can do and assigns cases.

**It works when** the second person is working two minutes after the invitation.

### 12. The municipality

*Area `territory`. Today: population and economy are written. Local spending and projects are not loaded.*

The customer sees how much public money a municipality spends, on what, and with which contracts.

**It works when** the figures of five municipalities match those of the Contraloría, each with its period.

### 13. Leaving with the work

*Areas `access`, `cases` and `reports`. Today: cancelling exists and closing a workspace is planned. A full download is not.*

The customer cancels alone, downloads cases, files and reports together, and asks for the rest to be deleted.

**It works when** the download opens without Traza and the deletion leaves a receipt.

## To open the second segment and the third plan

### 14. Keys, usage and AI assistants

*Areas `access`, `source` and `research`. Today: up to 50 keys, each valid for 90 days at most, with no count of use. A connection for assistants (MCP) is planned nowhere.*

The customer creates a key that does only what is needed, or connects the assistant they already use, and asks for a public body, a contract or a search.

**It works when** a developer gets an answer in ten minutes with the public documentation alone, each key shows its use, renewing one interrupts nothing, and every answer carries its table and date.

### 15. The company file

*Areas `market`, `records` and `work`. Today: the old application has a directory and compares companies with the OFAC list and the customer's own lists, which every plan includes from the start. The file is closed in `plans.toml`.*

The customer writes a NIT, or uploads 200, and gets one report with the register, financial statements, contracts, fines and lists consulted, each with its date.

**It works when** the lawyer has answered in writing, 20 companies match by hand, and a list that could not be read says so.

### 16. Every table about one company, contract or municipality

*Area `research`, with the mapping. Today: the mapping exists and no screen uses it for this.*

One question returns each table that answers, with its meaning and date, and each one that did not.

**Build it when** a customer on Integración asks for it.

## Not now

Reading tender documents with AI and notices by WhatsApp, which rivals already do. More work on scenarios, city maps, surveys, health or farming. A phone app.

# records

`crates/records`, port 3914, migrations `p05_0056`–`0059`, `messages/records.tsv`,
`e2e/tests/records.spec.ts`. Requirements R025–R032, R047.

People come here to **get papers from the other side and use what they say**: upload a
certificate, find the exact sentence that matters, ask a supplier to fill in a form with its
documents, record who owns a company, and delete what must not be kept.

## Operations (47)

`documents.` operation list upload config get content delete history page rescan.
`document_retention.` documents operation metadata plan retire. `extractions.` list record get
correct history review. `kyb.` requests request_create request request_revoke submission templates
template_create template_preview template template_draft template_history template_publish.
`portal.` current close upload remove_document draft submit exchange. `ownership.` list create
validate get history review revise.

## Pages

- `/cases/{case}/documentos`: documents of the case, upload by choosing or dropping files, their
  check state in plain words. Opening one shows its pages and text; selecting text creates a value
  with its exact place ("vence el 3 de marzo, página 2"), which another person reviews. Here also
  the requests sent to the counterparty and the declared owners. Use `traza_cases::ui::Sheet`.
- `/kyb-templates`: the forms one asks others to fill in: questions, conditional questions,
  required documents, notice of purpose; try it before publishing.
- `/submit`: the counterparty's side, outside the workspace, with only the link they received.
  This is the first thing another company sees of Traza: clear, short, it says who asks, why, until
  when, saves by itself, and gives a receipt. It works well on a phone.
- `/lifecycle/documentos`: what can be removed, what is held and why, plan before removing. The
  page `/lifecycle` belongs to `cases`; both show the same tabs (`Casos`, `Documentos`, `Informes`).

## Old files

`app_state/`: documents, document_citations, document_retention, kyb, ownership. `contracts/`:
documents, document_retention, kyb, ownership. `api/`: document_routes, document_intake,
document_processing, document_scanner, document_text, pdf_text_child, document_retention_routes,
kyb_routes. `object_store/`: documents, durable, keys, s3. `parsers/`: documents, archive.
`apps/dagster/src/documents.py`. Screens: CaseDocumentsWorkspace, CounterpartyPortal,
KybTemplateWorkspace, OwnershipTableEditor, ExtractionHistory, DocumentRetentionPanel.

Files are stored encrypted or plain exactly as the old application stored them, so production
files open; read how R2 and the local store lay them out (`deploy/cloudflare/private_files.py`,
`private-files.ts`). Text comes from PDF, Word, Excel, CSV and plain text with Rust libraries and
runs in a job, bounded in time, size and memory. A scanned file without text says so. Malware:
when a ClamAV socket is configured every file is scanned before anyone opens it; without one, the
page says that files are not being scanned. Never render an uploaded HTML or SVG.

## Others need from you

`Hooks`: `document` (find a quote), `quotes`, `proof` (file accepted for a manual check), `guard`
(values that only the KYB flow may write), `show`. Look at how `crates/cases` calls each. A
`Finder` of documents by name. `files::Store` (put, open, delete of private bytes) if `reports`
could reuse it: keep it general.

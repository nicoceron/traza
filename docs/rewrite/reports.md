# reports

`crates/reports`, port 3916, migrations `p05_0063`–`0066`, `messages/reports.tsv`,
`e2e/tests/reports.spec.ts`. Requirements R022, R051–R053.

People come here to **leave a conclusion in writing and show it to someone**, and to check
companies against **their own lists** (customers they stopped working with, approved suppliers).

## Operations (45)

`private_lists.` operation retention.operation list create get change affected_cases entries.edit
entries.search entries.history export history imports.commit imports.preview retention.plan
retention.purge retention.receipt versions. `workflows.private_lists`. `workflows.report`,
`workflows.reports.` list create derivative_create execute redaction_preview view. `reports.`
create get artifact derivative_get derivative_reconcile. `report_retention.` reports operation
status resume plan retire. `lifecycle.` shares share_create share_get share_revoke. `shared.`
exchange session artifact close.

## Pages

- `/cases/{case}/informes`: the report as it would come out now, what still prevents it, versions
  already issued. Opening one shows it on the page exactly as the file. Download as PDF, print,
  make a version with parts covered for someone outside, share it with a link that expires and can
  be withdrawn. Old links `/cases/{case}?report=` keep working through a redirect the coordinator
  adds.
- `/shared`: what a person outside sees with that link. Like `/submit`, it represents the customer
  who sent it: who shares, what, until when, and the report. Nothing else of the workspace.
- `/lists`: own lists. Bring them from Excel or CSV with a preview that shows each row's problem,
  edit entries, versions, which cases used a list, remove a person from every version when the law
  asks for it, with its receipt.
- `/lifecycle/informes`: reports that can be removed, what holds them, plan before removing. Tabs
  `Casos`, `Documentos`, `Informes` as in `cases.md`.

## Old files

`app_state/`: private_lists, private_list_retention, report_retention, report_views, lifecycle
(shares), and the report functions of `workflows` and `state`. `contracts/`: private_lists,
private_list_retention, report_retention, report_views, reports, retained_tables. `cpdi-reports/`
whole. `object_store/report_artifacts`. `templates/`. `api/`: private_list_routes,
report_retention_routes, report_view_routes, lifecycle_routes, workflow_routes,
`contracts/tabular_intake`. Screens: PrivateListsWorkspace, PrivateListCheck, PrivateListRetention,
ReportRetentionPanel, RetainedReportsPanel, SharedReportScreen, LifecycleWorkspace.

One document model feeds the page, the HTML file and the PDF (with `typst` as a library, fonts
embedded: Archivo is in `crates/web/assets`). The report is a piece of the product: a well set
document that someone can put in front of a board, in the design language of the application, with
its question, answer, evidence with dates and sources, what is not known, who decided and when.
Issued reports never change; their hash is checked on every read. Stored reports of the old
application must still open and download. Uploaded spreadsheets are read with `calamine`, with
limits of size and rows and no formulas.

Evidence of other slices is drawn through `Cases::show`; when it returns nothing, draw its fields
in a generic readable way.

## Others need from you

`Hooks`: `gaps`, `guard`, `policy`, `readiness`, `explain`, `show` for private lists (see
`crates/cases` for how each is called). `lists::check(tx, …)`: compares one subject with the lists
of the workspace, used by `work` in batches and watches. `tabular::read(bytes, name)`: rows of an
uploaded Excel or CSV with their original line numbers, used by `work` too.

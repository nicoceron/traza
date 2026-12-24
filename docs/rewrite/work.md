# work

`crates/work`, port 3915, migrations `p05_0067`–`0069`, `messages/work.tsv`,
`e2e/tests/work.spec.ts`. Requirements R012, R021, R057–R064. Starts when `market`, `source`,
`reports` and `access` are merged.

People come here to **stop doing the same review by hand**: check two hundred suppliers at once,
be told when something about a company changes, and have that notice reach another system.

## Operations (38)

`portfolios.` list create get update watches. `batches.` list create import_preview preview get
cancel execute export resume. `watches.` list create get update execute.
`repeat.watch_occurrence`. `changes.` list get update history revision. `webhooks.` list create
change_deliveries configuration deliveries delivery attempts redrive operation get revoke.
`repeated_work.operation`. `workspace.unfinished`.

## Pages

- `/work` (`?tab=batches|watches&tenant&batch&watch&dispatch` keep working): what is running, what
  changed, what is next, then `Portafolios`, `Revisiones por lote`, `Seguimientos`, `Cambios`.
- New batch: paste or upload a file, choose columns, see row by row what will happen, what it costs
  and what is repeated, start. While it runs each row tells its own state; leave and come back;
  cancel; continue; download the result.
- `/changes/{id}`: before and after with the source of each, which cases it touches, who takes it,
  what was decided.
- `/integrations/avisos`: addresses that receive a signed notice, one-time secret, deliveries with
  attempts, send again. Tabs shared with `/integrations` (`access.md`).
- On the home page, `traza` shows unfinished work: export `home::pending(tx) -> Vec<…>`.

## Old files

`app_state/`: repeated_work, change_inbox, repeat_refresh, webhooks, unfinished_work,
screening_usage. `contracts/`: repeated_work, webhooks, unfinished_work, batch_intake,
tabular_intake. `api/`: repeated_work_routes, repeated_work_execution, internal_repeated_work_routes,
webhook_routes, webhook_delivery, unfinished_work_routes. `apps/dagster/src/`: repeated_work,
webhooks. Screens: RepeatedWorkWorkspace, BatchFileIntake, BatchAdmission, ChangeDetailWorkspace,
ChangeHistory, ChangeDeliveries, WebhookWorkspace, SavedBuyerSearch, HomeUnfinished, HomeWork.

Execution and the schedule are in-process jobs (`App::job`) with a lease per item, so a restart
continues where it was and nothing runs twice.

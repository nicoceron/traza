# source and admin

`crates/source` (port 3919, migrations `p05_0045`–`0046`, `messages/source.tsv`,
`e2e/tests/source.spec.ts`) and `crates/admin` (port 3918, migrations `p05_0047`–`0048`,
`messages/admin.tsv`, `e2e/tests/admin.spec.ts`). Requirements R065–R072, R075, R078.

Two kinds of people come here. Someone who runs the installation wants to know which sources can
be trusted today, pause one that broke, accept a change of format, and see what is being spent. A
customer wants to know why something failed, ask for help and suggest an improvement.

## Operations (42)

- source: `source_operations.` operation capabilities capability decisions decide
  directory_schema_probe directory_schema_probe_receipt directory_schema_probe_reconcile meaning
  meaning_contract meaning_decide. `source_generations.` operation reconcile list promote stage
  preview. `workflows.source_impact`. `usage.` list operation admission attempts budgets
  budgets.set budgets.history summary.
- admin: `support.` operation affected_work failures requests.list requests.submit requests.get
  requests.history requests.inform requests.respond status. `feedback.` list submit operation get
  history triage.

## Pages

- `/source-operations`: what each capability gives, whether it is open, since when and why; the
  screen to pause and reopen one shows first which cases and reports rest on it. Changes of format
  that were detected, new versions of a downloaded table waiting to be accepted.
- `/meaning-review` (`?mapping=`): what a field means, its unit, population and period, and the
  decision of the person who reviewed it.
- `/usage`: consumed and left this month in one glance, budgets, attempts with their sources.
- `/support`: state of the service in plain words, work affected by a failure, my requests and
  their answers; for the operator, the queue. `/sugerencias`: send a suggestion about the page or
  fact one is looking at (`?desde=/ruta`), follow it; for the operator, triage.

## Old files

`app_state/`: source_operations, source_incidents, source_probes, source_generation_audit, usage,
support, feedback, workflow_review, department_source_impact, geo_source_impact,
profile_source_impact. `contracts/`: source_operations (`CAPABILITY_BINDINGS`), source_incidents,
source_generations, usage, support, feedback, geo_capabilities. `api/`: capability_gate,
geo_capability_gate, source_operation_routes, source_generation_routes, usage_routes,
support_routes, feedback_routes. `ops/runtime/`: source_operations, source_generations,
directory_schema_probe, source_semantics, source_drift, dane_source_operations,
geo_source_operations. `catalog_state/`: source_generations, generation_files.

In the new application a "generation" is a version of a table in the `Lake` (`Lake::publish`,
`Manifest`): stage, compare, accept, go back. A probe compares the columns a source publishes now
with the ones the readers expect; with sources off it says so and offers nothing else.

## Others need from you, first

`capability::{serving, require}` and `usage::{admit, record, release}` have their
signatures and documentation in place as stubs. Other slices already compile against them:
implement them first, keep them exact, commit, then build the rest. The case hook
`source::Hooks::blocked` returns the evidence of a case whose source is paused.

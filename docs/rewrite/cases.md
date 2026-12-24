# cases, the rest

`crates/cases`, port 3910, migrations `p05_0060`–`0062`, `messages/cases.tsv`,
`e2e/tests/cases.spec.ts`. Requirements R004–R008, R010, R020, R032, R049–R050, R054–R056.

The case workflow, policies and review queue are written. Read them well: they are the model for
everyone, and you may improve them. This is what remains.

## Operations (23)

`lifecycle.` get update hold hold_release retention_plan offboard operation (its four `share`
operations belong to `reports`). `identity_mappings.` list create get history review replace
conflicts operation. `drafts.` operation list get save discard. `workspace.` case_library search
search_public.

## Pages

- `/cases`: the complete library: filters by kind, owner, state, next review, text; saved in the
  address; pages by cursor. It exists in a simple form.
- `/search`: the page of the search box, with results grouped by kind (`App::find_all`) and a way
  to continue in each area. The box in the top bar (`crates/web/src/ui/page.rs`) already shows
  results as one types; finish both sides.
- `/identity` (`?case_id=`): are these two records the same company? Both side by side, the reasons
  for and against, the decision and who took it. Nothing merges by itself.
- `/drafts/{id}`, and recovery of unfinished work: a form left half-written is offered again when
  one returns to it (`data-autosave` in `traza.js`, `drafts.*`).
- `/lifecycle`: until when each case is kept, holds, restricting access, closing a workspace.
  Tabs `Casos`, `Documentos` (`/lifecycle/documentos`, from `records`), `Informes`
  (`/lifecycle/informes`, from `reports`).
- Quarantine of a case by the operator (`state.py`, `set_case_quarantine`, codes `QUARANTINE_*`).

## Old files

`app_state/`: lifecycle, identity_mappings, workspace, state (quarantine), workflow_identity.
`contracts/`: lifecycle, identity_mapping, workspace. `api/`: lifecycle_routes,
identity_mapping_routes, workspace_routes, workspace_search, workflow_identity_routes. Screens:
LifecycleWorkspace, IdentityWorkspace, IdentityScreen, DraftRecovery, DraftScreen, CaseLibrary,
SearchScreen, WorkspaceCommand.

## Also yours: try the whole case workflow

`e2e/walk-cases.mjs` is a rough walk that was used while building. Turn it into real specs that
cover, with two people: a counterparty case from evidence to an approval by someone else, with the
refusal when evidence is missing; asking another person and their answer; a supplier comparison
with quotes, weights and a selection; an opportunity with a cited assessment and a renewal review
that is previewed and saved; relationships proposed, accepted, rejected and withdrawn; policies
from draft to published to replaced; assigning many cases at once; the expiry of a decision (job
`expire`). These were never verified end to end: the answer to an escalation by the second person,
the shortlist selection (a full-page screenshot once timed out there: find out why), the renewal
review, and the expiry job. Fix what fails.

On a phone the filters of the review queue fill the first screen: fold them.

## Others need from you

`lifecycle::get` stays as it is. A `Finder` with cases by title, subject and NIT.

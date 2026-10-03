## What to work on

The plan lives in Linear, project **traza**, as numbered milestones (`0 · Clean base` to `4 · First paying clients`) plus `Parked`. The project description states the plan and its rules; read it with `get_project` before starting.

- Pick the highest-priority issue that is not blocked, in the lowest-numbered milestone that still has open issues.
- Do not start anything in `Parked`, and do not add features outside the milestones. If something seems necessary, file it in the right milestone and say why.
- Issues labelled `Owner action` are for Nicolas. Do not attempt them or work around them; pick another issue.
- If the user asks for something outside the plan, do it, and say that it is outside the plan.

## Linear tracking

Work for this repo is tracked in Linear: team **Central**, project **traza** (https://linear.app/central-lab/project/traza-c7b10c86803a). Use the Linear MCP tools.

- Before non-trivial work, find the matching issue (`list_issues` with `project: "traza"`) or create one in that project. Move it to In Progress.
- Name the branch with the issue's `gitBranchName` (e.g. `nicocerond/cen-12-...`) or put the ID (`CEN-12`) in the PR title, so GitHub links the PR and merging closes the issue.
- When you finish, pause or get blocked, comment on the issue: what changed, what actually passed, what remains. Tick only the "Done when" items you truly met; local checks don't satisfy items that ask for deployed or live evidence.
- File follow-ups you discover as new issues in the same project. Labels: `Bug`, `Feature`, `Improvement`, `Ops`, `Owner action` (needs Nicolas: accounts, terms, payments, decisions), `Waiting` (blocked on an outside party).

# research

`crates/research`, port 3917, migrations `p05_0070`–`0072`, `messages/research.tsv`,
`e2e/tests/research.spec.ts`. Requirements R041–R046, R048. Starts when `market`, `territory`,
`geo` and `atlas` are merged.

People come here with a question that needs several sources: **plan it, run it, see the evidence
together, keep the answer.** The plan says which parts can be answered, with what, and which
cannot, before anything runs.

## Operations (20)

`investigations.` capabilities operation run attachments attach cancel execute observations resume
summary list create preview get revise start. `agent.runs.` create get. `query.execute`.
`search.documents`.

## Pages

`/investigations` (keep its query parameters): list; new question with the plan; the workbench of a
run where a table, a timeline, a map and a graph of relations share one selection; attach what is
useful to a case; an optional written summary whose every sentence cites its observations.

## Old files

`app_state/investigations`, `contracts/investigations`, `api/`: investigation_routes,
investigation_execution. `cpdi-agent/`, `cpdi-query/`, `cpdi-search/` whole. `contracts/`: agent,
query, search, retained_tables. Screens: InvestigationScreen, InvestigationPlanner,
InvestigationWorkbench, InvestigationWorkspace, InvestigationRunView, InvestigationEvidence,
InvestigationEvidenceGraph, InvestigationEvidenceMap.

Search is SQLite FTS5 over the catalogue, the documentation of sources and the workspace's own
documents, within permissions. The written summary uses the Claude API only when a key is
configured; without one the deterministic summary of the old application is the answer and nothing
is missing. Text from sources and documents is data, never instructions.

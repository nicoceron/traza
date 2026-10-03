# Dedicated workspace search

S04 now has `/search`, accessible from the workspace navigation and command dialog.
It uses the existing permission-filtered P20 search routes and five-results-per-group
contract. Companies, DIVIPOLA territories, supported questions, authorized cases,
and source metadata retain distinct actions. There is no cross-group ranking,
full-text document search, source answer generation or unbounded result claim.

The page and command dialog share an abortable request hook, typed result rows and
status copy. Both discard edited-query responses, and render-time session identity
checks hide results before effect cleanup after an access change. Comparing whole
session identity matters because cookie-backed actors all use an empty bearer token.
Partial directory warnings remain visible even when the group is empty or truncated.
Queries and results remain in component memory and are not saved in browser storage
or route parameters. Source links carry the public catalog title and asset ID;
case links carry only the opaque case ID. The page offers normal private access.

This follows the existing workspace contract (`IMPLEMENTATION_2026_09_30_WORKSPACE.md`, removed; see git history),
React's documented [effect cleanup](https://react.dev/reference/react/useEffect), and
TanStack's [typed navigation](https://tanstack.com/router/latest/docs/framework/react/guide/navigation).
The isolated client tests verify shared partial/unavailable states and that typed
source/case links cannot copy the entered private query into a URL. Existing search
contract tests cover permissions, changed query/scope, group order and invalid results.
The dedicated page closes the missing UI surface; real customer and promoted-source
catalog acceptance remain separate from these isolated checks.

An isolated real-browser run checked public groups, partial/truncated notices,
unavailable states, a fixture operator's private case, sign-out clearing, keyboard
Enter from the palette and query-free source/case URLs. No horizontal overflow was
observed at560px. The browser did not honor the requested375px override, so that
width remains unverified. The initial harness accidentally loaded two Router instances;
that test setup was corrected before the accepted checks. Evidence is retained in
`artifacts/completion-20261002/browser/search-*` with the fixture source/HTTP receipt.

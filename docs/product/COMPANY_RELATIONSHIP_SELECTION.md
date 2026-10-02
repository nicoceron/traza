# Company relationship selection

The promoted-company workspace now keeps one subject-scoped filter and selection
across the procurement table, relationship graph, chronological observations and
evidence inspector. Switching between the existing company tabs preserves that
selection. Changing the company, hiding the counterpart with a filter, losing its
source observation or failing the current relationship read clears it. Refreshing
source observations replaces the open inspector's receipts; it cannot keep a
receipt belonging to the previous source result.

The graph remains bounded to 80 counterparts and always includes the selected
counterpart. Its keyboard-accessible index uses the same bounded membership.
The table covers the complete fetched window with 20 counterparts per page and
the timeline uses 30 observations per page. Missing dates remain missing, and
observations outside the selected subject are excluded. The existing eight-page
source acquisition limit and incomplete-window notice remain in force.

The evidence inspector permits an owner to refresh/clear only its own open
selection. A relationship refresh cannot overwrite a financial-fact inspector,
and closing a sheet does not reopen it on the next render. Selecting a counterpart
opens its source receipts; it neither navigates to nor merges that identity.
No location is inferred from a relationship and no map is fabricated.

Implementation follows React's documented [shared state ownership](https://react.dev/learn/sharing-state-between-components)
and Cytoscape's [element classes](https://js.cytoscape.org/#eles.addClass).
The graph's visible selection is controlled by React; native graph selection
cannot drift away from the table/inspector. Graph instances are disposed when
membership changes or the tab unmounts, and a selection within the existing
membership updates styling without rebuilding the layout.

Isolated tests exercise subject/filter invalidation, refreshed receipts,
deterministic dated/undated ordering, graph-bound membership and keyboard controls.
They are not genuine customer acceptance or a human accessibility review.

An isolated real-browser component run additionally verified keyboard selection,
the 80-node graph retaining counterpart89, tab switching, filter invalidation,
no selection resurrection, open-inspector receipt refresh and company-scope
reset. It found toolbar overflow at the browser's observed560px width; the
component-owned wrap fix removed it. The requested375px override was not honored,
so375px acceptance remains unverified. No console errors were recorded. Receipts
and screenshots are in `artifacts/completion-20261002/browser/relationship-*`.
An independent lifecycle/scope review found no remaining blocker.

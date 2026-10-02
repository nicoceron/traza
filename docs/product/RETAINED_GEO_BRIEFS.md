# Exact retained geographic briefs

Status: implemented city adapter, isolated validation. Department recipe capture,
customer usefulness and deployed acceptance are separate work; a local JSON
export is not a saved case or report.

This slice addresses the city/location portion of R033/R035/R049/R051/C131 and
S19–S21/S29. The existing `market` WorkRevision and `market` WorkEvidence own the
saved analysis. It adds no database, migration, general query engine, URL fetch,
or special authorization path. Existing case history, operation receipts, audit,
report generation, report comparisons and scoped sharing remain the owners.

## Preview and save

The map can retain one selection or explicitly fix location A and compare it
with location B. `POST /v1/geo-briefs/preview` accepts a bounded closed
`CityBriefRequest`: private title/question and one or two named selections. Each
selection requires an exact reviewed layer/revision, circle or whole-layer
scope, filters and exact related hazard revisions. The client supplies no
aggregates or executable source configuration.

P14 reads the existing retained files and verifies their hashes/specification.
It never substitutes the current head or fetches a provider. The P01-owned
`city-brief/1` envelope retains complete canonical manifests, selection results,
methodology, quality, source periods, units, related revisions, author/tenant and
its own SHA-256. JSON records are bounded canonical strings so their original
floating-point representation survives browser readback and enclosing work
hashes. Limits are 64 KiB per manifest, 256 KiB per selection, four related
manifests per selection, and 768 KiB for the envelope; the ordinary P05 work
size limit applies as well. Exceeding a bound refuses capture; it never silently
truncates statistical results.

`POST /v1/geo-briefs` confirms the exact preview hash in a closed
`CreateCityBriefWorkRequest`. It re-evaluates retained bytes and verifies current
actor permissions and every primary/related layer's serving state after I/O.
The final source gate runs inside the same existing P05 write transaction as
case/work creation. A withdrawal before that fence refuses acceptance. A
committed operation is replayed before source reads, under the original actor's
current case authorization, even if the source later moves, is pruned or is
withdrawn. The original saved evidence is never rewritten.

The browser verifies the actor/request/envelope hash, inner result bytes and
selection bindings before confirmation. The ordinary workflow operation marker
survives transport failure, session change and uncertain replies. Reconciliation
requires the authorized original operation and exact revision/hash readback.
Only narrowly enumerated pre-admission validation or retired-source errors can
release the marker after authorized `WORK_OPERATION_NOT_FOUND` HTTP 404; a
standalone missing-operation response is not permission to forget uncertainty.
The operator session, expiry/permissions and selection generation fence prevent
old callbacks from posting or displaying a result under a new session/selection.

## Comparison limits

Two locations must share the same primary layer, manifest/revision, method,
filters, explicit related revisions and circle radius (or both whole-layer).
Their metric identities and units must agree. The comparison shows B minus A
only when both values and a unit are available. Missing values remain missing;
unknown units never become comparable values. P14's published metrics and their
denominator labels remain unchanged; this adapter does not invent per-capita,
market-demand, ranking, causal or investment conclusions. Overlapping circles
cannot be summed as independent territories. Census and UPZ units are selected
by interior point and retain complete-unit population, not population estimated
within a circle. Independently pinned sources are not claimed to be an atomic
multi-source snapshot.

## Saved evidence and reports

The saved case displays the typed snapshot and comparison without any geo
service read. Ordinary tenant/case/lifecycle authorization governs that access;
current source-impact annotation is separate from immutable historical evidence.
After a human records the case decision, the existing P18 deterministic workflow
report includes a typed geography appendix with units, source periods, method,
quality, exact revision/hash references, distributions/statistics and mandatory
limitations. The complete evidence appears once in the normal retained evidence
section. The report verifier reconstructs that exact input from the pinned
WorkRevision; rendering does not call P14 or upstream providers. Original report
artifacts and hashes remain immutable. Selected-field derivatives treat the
complete geographic evidence as an inseparable retained-evidence group so a
unit/method limitation cannot be stripped from the original snapshot.

## Validation and boundaries

Real retained GeoParquet/MBTiles tests cover exact two-location comparison,
newer heads, pruning, exact hazard revisions, corrupt/bounded records and
explicit unavailable hazard notes without reading those blocked files. Real
SQLite/API tests cover preview refusal, current revocation during I/O,
withdrawal during capture, original operation replay, exact revision readback,
foreign-tenant denial and actual P03 HTML/PDF generation after source files are
removed. Client tests cover byte/hash/actor/request binding, stale callbacks,
uncertain save recovery and authorized absence; BFF tests keep routes private.

The isolated actual API/P14/P05/BFF browser journey retains evidence under
`artifacts/city-brief-20261002/browser`: two-location preview, deliberate lost
save reply, reload/reconnect, exact operation/revision recovery and opening the
saved comparison. Desktop viewport was 1488×982; mobile was 375×812 with document
width 375 and keyboard-scrollable comparison. The fixture made no production
records and was torn down with its temporary credentials and files. Current
per-layer source-impact annotation still requires the combined geo-control
branch; that browser run correctly displayed its unavailable-check state.
Actual PDF rendering is covered by the Python test, not claimed as a browser
worker run. None of this is genuine-customer, provider-rights or live acceptance.

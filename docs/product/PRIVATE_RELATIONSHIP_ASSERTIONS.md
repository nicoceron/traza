# Private relationship assertions

This finite slice addresses R016, C116 and the private relationship workspace in S12.
It records human statements inside an existing relationship or supplier-shortlist case.
It does not create public P15 graph edges, canonical entity merges, legal ownership,
beneficial ownership, licenses, verified capacity or commercial approval. Existing
ownership declarations, identity adjudication and document retention keep their owners.

## Supported evidence and meaning

Each directed assertion has a company origin and one of four meanings:

| Relation | Target | Meaning retained |
| --- | --- | --- |
| `supplies_to` | Company | Human statement of a supply relationship |
| `operates_at` | Site | Human statement that the company operates at the declared site |
| `participates_in` | Project | Human statement of participation, not an award or entitlement |
| `uses_brand` | Brand | Human statement of use, not ownership or license verification |

A company endpoint may select one complete directory observation already retained in
this same case, with its exact evidence ID and SHA. It remains an observation from
that source, not a canonical legal identity. Any endpoint may instead select a
same-case, released document and exact extraction revision. The endpoint's literal
value must occur in its quoted span. The analyst explicitly declares its entity kind;
the application does not classify it from names or infer a relationship from co-occurrence.
Every assertion also selects one to four distinct documentary support extractions.

Document selectors bind document ID/revision/hash, extraction ID/revision/hash, object
hash, page/locator, quote hash, provenance, processing and extraction review. Text-layer
spans are checked against the currently authorized stored page. Manual transcription
remains identified as such. New proposals can use unreviewed extractions; accepting an
assertion requires all exact endpoint and support extractions to be independently
accepted through the existing document workflow.

Cross-case pointers, arbitrary URLs, natural-person endpoint types, procurement
rows interpreted as projects, maps interpreted as premises, inferred ownership and
new public identities are unsupported. The application does not fetch new sources.

## Immutable command and review ownership

`WorkContent.relationship_assertions` is optional and excluded when empty. Old work
serialization and hashes therefore retain the exact absent-field representation. No
migration, backfill or reinterpretation of old notes occurs.

A case retains at most twenty assertion IDs. A dedicated command proposes or replaces
one ID; its version and predecessor hash make the lineage explicit in immutable work
history. Replacement starts a new proposed review and retains the set of all material
authors. Each command binds the expected work revision/hash and, for a replacement or
review, the exact previous assertion hash. General workflow creation, editing and
other producers cannot insert, edit or remove these records.

Normal P05 `case:write`, current tenant/case visibility, workflow audit, review-queue
projection and actor/request-bound `work_operation` receipts remain authoritative.
Replay resolves the original receipt before a stale expected-head check; it still
requires current authority. Saving the work revision, receipt and audit is one
savepoint in the existing transaction. No new operation table is introduced.

A new accept/reject/dispute command also requires current `case:review`. Exact same-key
replay is receipt retrieval: a former reviewer retaining current case read/write
authority can retrieve that original result, but a fresh review key is refused. Read-only
actors use the existing authorized workflow-operation GET for recovery. Acceptance requires a
reviewer who is not any material author and exact current support under the same P05
transaction. Withdrawal requires current case write authority; it preserves history
and may proceed after its documentary support has become unavailable. Replacing a
withdrawn assertion requires a new explicit proposal. None of these actions grants a
case decision. Changes reset the ordinary decision, and the assertion is included in
the existing independent final-decision material hash.

## Historical record versus current interpretation

The immutable record stores exact references, label/quote hashes, directed meaning,
declared dates, human rationale and review metadata. It **does not duplicate document
labels, values or quote text** into WorkContent or report artifacts. Rationale is a
separate user-authored private note, which is retained; pasting a quote into that note
does not make it managed extraction content.

The authorized interpretation read resolves labels and quotes only while the saved
assertion is still the current assertion, its case scope matches, its exact current
document/extraction heads remain available and its selected directory capability is
active. Source quarantine or withdrawal, document restriction/deletion, extraction
correction/review change, case-scope changes and directory refresh make current support
unavailable or stale. Prior work/report bytes do not change. No unavailable label or
quote is returned as current evidence, including when reading an older assertion
version. Current actor/case authorization is checked on every read and replay.

Dates are declarations by the analyst. Blank endpoints remain unknown. The read
separately reports whether today's date is within, outside or not bounded by the
declared interval. This is not a verified operational interval or an automatic claim
of indefinite activity. Required approval readiness includes proposed/disputed or
accepted-but-stale assertions; rejected/withdrawn assertions do not become positive
support. Existing checks and case-decision requirements remain in force.

## API and browser

| Method | Path | Exact scope |
| --- | --- | --- |
| GET | `/v1/workflows/{case}/relationships?revision=N` | Required unique positive revision, no other query |
| POST | `/v1/workflows/{case}/relationships` | Propose/replace one assertion |
| POST | `/v1/workflows/{case}/relationships/{id}/review` | Independent human review |
| POST | `/v1/workflows/{case}/relationships/{id}/withdraw` | Explicit withdrawal without history deletion |

All routes use the normal private BFF, authorization and no-store behavior. Mutations
reject query parameters. The browser's exact retained readback checks the work and
assertion hashes, transient label hashes and quote hashes before presentation.

The private case section has one finite filter/selection shared by its table, directed
graph, timeline and inspector. Equal names do not merge nodes and there is no transitive
relationship inference. The graph draws every filtered assertion; it does not hide a
second truncation. A tenant-bound `?tab=relationships` link supports direct reload.
Keyboard buttons and graph controls address the same IDs. Unknown or missing records
are not evidence that a relationship does not exist.

The form fetches at most the existing bounded fifty current extraction records. Text
and form selections stay in memory. Layout cleanup invalidates asynchronous callbacks
on section/session replacement; unsaved declarations block navigation until explicitly
discarded. An uncertain command withholds transient current interpretation and locks
new intent. The existing workflow marker stores only the opaque key and digest.
Same-key retry uses the exact in-memory command; after reload, ordinary operation
reconciliation plus exact historical work readback is authoritative. Permissions
failures retain uncertainty. A correctable validation refusal can release the marker
only after an authorized operation lookup proves exact absence with HTTP 404.

## Reports and retained derivatives

P18 appends one optional complete `relationship_assertions` group. Direction, endpoint
types, declared dates, rationale, authors, review and exact references remain together.
Both the report-field contract and browser allowlist admit that exact group; derivatives
cannot select individual leaves that discard its limits. Document endpoint labels and
quotes are not copied or fetched during rendering. Reports explicitly describe these
as historical human declarations with reference-only documentary endpoints; current
support must be checked in the case. Original reports and existing absent-field inputs
keep their representation. Existing report retirement/share/hold controls are unchanged.

## Validation boundary

The bounded Pegasus R1 run at `2e0ff10` applied ordinary Python formatting and the
paired current OpenAPI export, then passed 95 Python checks, 113 focused Vitest checks,
31 private BFF checks, both TypeScript checks, the web build, full Ruff/format,
boundaries, references and lock checks. Four Python fixtures failed before their
intended assertions: three omitted the explicit case candidate, and one constructed
`RecordExtraction` where correction requires `CorrectionValue`. These fixtures were
corrected without changing authority or validation rules.

At `f63c852`, R2 passed all 18 focused P05/API checks, including successful read,
record/replay, review/replay and withdrawal/replay `no-store, private` responses.
Full Ruff/format and the paired schema pin passed; R2 produced no source changes.
The two runs used the shared 3 GiB/two-core/zero-swap Pegasus boundary. R1 took
198.73 seconds with 827.6 MiB peak memory; R2 took 38.977 seconds with 403.8 MiB.
Ignored receipts are under
`artifacts/completion-20261002/private-relationships-pegasus-r1/r1/` and `r2/`.
The first run's failed overall status is retained; this is an affected-file retry,
not a claim that a new complete regression suite was run at the final commit.

Coverage includes closed meaning, absent-field hashes, normal P05 commands/replay/
restart, independent review, current support after correction/deletion/source
quarantine, generic mutation refusal, cross-case/tenant scope, audit rollback,
API query closure and authority, exact client readbacks, lost-reply markers and
inseparable report groups. No local runtime or browser suite was run for this slice.

A normal synthetic API/P05/P03/document browser journey remains pending for direct
reload, independent review, lost-reply recovery, changed support/withdrawal, navigation
and true 375 px behavior. The source-only plan is retained beside the run receipts.
Native report rendering, genuine antivirus signatures, live data, purge, public source
promotion, production deployment and customer acceptance are not claimed by these checks.

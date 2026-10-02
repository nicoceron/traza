# Published ENUT care brief

Status: bounded implementation and isolated browser acceptance complete;
native PDF/derivative restart acceptance remains open. No deployed or customer
acceptance claimed.
This bounded slice advances R033/R036/R069 and S19/S22. It does not establish
coverage of every consumer topic or statistical estimation from microdata.

The retained study 910, ENUT 2024–2025, supplies the published Cuadro_11 cells
for unpaid care of household children under five. The closed brief selects one
annex, national scope and one or more unchanged publisher cohorts: Total,
Hombre, Mujer. Each cohort has two cells: participation (%) and daily time per
participant (original hh:mm and its exact conversion to minutes). There are at
most six cells, within the product's twenty-cell bound. All are for collection
September 2024–August 2025 and the survey reference day. Neither municipal
filters nor a different period can be silently applied.

The comparable-waves and eight-region annexes remain separate domains. Their
national population denominators differ. Population counts are published in
thousands of persons aged ten or older; they are not counts of children or
potential customers. Participant counts for the duration cells are unpublished
and remain null. Duration is conditional on participation, not an all-population
mean. The source definition includes playing, reading/telling stories and
taking household children under five to a park. It does not measure all possible
childcare activities, demand, willingness to pay or a commercial forecast.

P01 owns one reviewed registry of topic, annex URL/hash, worksheet, exact cell
identities, cohort and measure/denominator meanings. P22 selects only those
identities from the normal retained SurveyReads projection, which already
verifies file hashes, ANDA identity and P12 source-cell replay. No request fetches
or parses upstream workbooks. Missing, duplicated or inconsistent requested
cells refuse the brief; metadata never substitutes for a number. Original
canonical cell JSON, its digest, source and registry revisions, intervals, CVE,
source locators and caveats survive the immutable snapshot.

Private preview and save use existing entity:read and case:create permissions
and the survey_reads serving gate. They recheck current authority after reading
the producer and inside the final P05 write transaction. Save confirms the exact
reviewed preview hash and creates an ordinary market case with survey evidence.
The existing actor-scoped workflow receipt owns retries. A committed replay
returns its original revision before any source read, even when a newer source
exists or the source is unavailable. Lost replies retain the same operation key;
only authorized exact receipt/revision/hash reconciliation resolves uncertainty.
No migration, new data owner, source approval or privileged bypass is added.

The existing digital brief contract and evidence remain unchanged. A dedicated
ENUT renderer presents participation and participant duration separately, with
their populations, units, published 95% intervals, domain and caveats. P18 builds
the same typed appendix from the pinned WorkRevision without fetching sources.
Current source-impact annotations remain separate from immutable evidence and
issued reports. Selected-field derivatives retain the complete survey evidence
group so a denominator or limitation cannot be separated from its value.

## Acceptance plan

Required isolated checks: exact retained source cells and source hashes; mixed
annex/cohort/period/denominator rejection; original hh:mm/interval consistency;
missing and duplicate refusal; current authorization and source withdrawal at
the final save fence; cross-tenant isolation; lost accepted reply and no-fetch
same-key replay; restart then exact P18 report without any source service; legacy
digital byte/contract compatibility; client stale session/request rejection,
marker preservation and exact recovered revision. Full tests and actual browser
acceptance must run only through the coordinated Pegasus test environment.
No local heavy tests, browser, Docker or live writes are part of implementation.

## Source checkpoint and verification

Checkpoint `f14b949` was exercised in the existing Pegasus validation checkout
with the shared heavy-work lock, a 3 GiB memory limit and two-CPU quota. The
focused run passed 23 P01 contract tests, six real retained SurveyReads producer
tests, six API/P05 tests, 21 client tests (11 consumer, two existing digital,
eight geographic), 28 private BFF tests, TypeScript checking and package
boundaries. Peak memory was 779.3 MiB with no swap. The command/result receipt is
`artifacts/completion-20261002/enut-pegasus-focused-r1.log` in the integration
checkout. Its overall nonzero result was the initial formatting/lint command;
the subsequent functional checks passed. The returned Python formatting patch
has SHA-256 `4cbec11e71d50df7023cb57b62b6d149788fe84d434e3162b84d6071d46c3a2c`.

The real producer run used the retained survey-discovery manifest with SHA-256
`451aa867adc83f71038a8b68d082d27f1ec3b9dc0ad47f1c7622b773c3e65dfa` alongside the
verified retained indicator closure. Fixture lineage and the two official
annex hashes are recorded in `fixtures/surveys/README.md`; fixture source cells
are unchanged by the formatting and presentation cleanup.

The follow-up expands the client and UI source for readability and renders
report intervals with Spanish units and the reviewed annex label. Two focused
appendix tests and exact HTML/PDF text assertions cover that presentation.
Checkpoint `5d502f1` passed the follow-up on Pegasus: 25 P01/appendix tests,
11 consumer client tests, TypeScript, Ruff lint and formatting. Peak memory was
761.9 MiB with no swap; the receipt is `enut-pegasus-focused-r3.log`. The first
retry did not start tests because its systemd process lacked the user-tool PATH;
that failed attempt remains in `enut-pegasus-focused-r2.log`.

The one restart/report test was explicitly deselected because the remote host
still lacks the required native Pango libraries. Full PDF/derivative restart
acceptance, deployment and customer usefulness acceptance remain open.

At exact source `ed33617`, the isolated Pegasus API/P05/P03/P18 composition and
actual Node BFF passed the finite ENUT browser journey using the retained
SurveyReads producer. Preview returned 200; changing the annex invalidated the
preview. The first committed save returned 201 upstream and was deliberately
replaced with 503 for the browser. Reload and same-actor receipt recovery returned
`case_00000004`, revision 1, with WorkRevision SHA-256
`daf7bb3366f5dfbe2ad491e37c3cde5a2942d9ae0c2a8641f0cc22f03354ac35`.
All six typed cells survived case reload. The original operation receipt and
retained work matched, only one revision existed, and the producer call count
remained three after recovery. No report was created or rendered.

The 375×812 viewport retained document width 375; keyboard input scrolled the
evidence table by 40 pixels. Signout cleared private evidence. Temporary state,
credentials, servers, browser overrides and SSH tunnel were removed, both ports
were free, and the shared lock was released without forced termination. Peak
memory was 436.3 MiB. The receipt is
`artifacts/completion-20261002/enut-browser-r1/acceptance.json`. Unrelated inherited
test adapters were outside this finite journey. This does not prove report
retention, customer OIDC, complete accessibility, deployment or customer utility.

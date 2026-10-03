# Using the company and survey intelligence release

Open the existing LAN app or its local forward at `http://127.0.0.1:8080`.
This guide describes the September 8 survey/directory release, not universal
source coverage or production approval.

## Company discovery and screening

1. Open **Empresa 360**, enter a legal name or NIT, and select **Buscar empresa**.
2. Review both result classes: promoted-index entities and source-directory
   candidates are not interchangeable. A name can return multiple legal entities.
3. Select the appropriate source candidate and use **Consultar observaciones del
   candidato**. The server resolves its retained identifier and fetches only the
   bounded source observations for that identifier. This does not approve or
   merge the candidate into a canonical company.
4. To screen its name, select **Verificar nombre en OFAC y ONU**, then **Consultar
   OFAC y ONU**. The two lists retain separate versions, evidence and outcomes.
   A name match needs identity review; absence of a name match is not clearance.

The accepted RUES directory now participates alongside SuperSociedades. Live
name and exact-NIT checks find NEQUI and TRUORA in RUES. RAPPI returns a bounded
20-result name page, including the official Colombian operator in both sources;
its exact NIT returns those two distinct source candidates. This is not an
automatic identity merge. Selecting RAPPI S.A.S. in the previously tested
SuperSociedades journey retrieves four published yearly observations.

RUES's approved scope excludes natural-person registrations and
several unreviewed legal-form categories. Missing NITs cannot be repaired by
assuming another identification field is a NIT.

Public read access does not grant private-case write permissions. The current
case area requires a genuine analyst credential; SSO and customer invitations
are not delivered by this release. No fabricated case is needed to use search.

## Consumer habits and survey questions

1. Open **Territorio y mercado → Explorar encuestas**.
2. Search a subject, study or family: for example `videojuegos`, `ENUT`, `ENPH`,
   `ENTIC`, `ECV`, `EMICRON`, `EGIT`, or `Multipropósito`.
3. Select a study. Its original universe, geography and methodology remain
   visible. Definitions and occurrences across modules are not respondent counts.
4. Use **Buscar estimaciones** for reviewed published results and **Buscar
   variable** for original question labels. Both searches cover the selected
   study's corresponding index, not just the visible page.
5. Expand the result's evidence to inspect its official URL, source hash, cell
   locator, original value and any conversion. Use paging for further results.

The live release exposes 571 ANDA studies plus one separately identified official
publication and 5,386 reviewed published estimates. A study without materialized
estimates is still discoverable, but a listed question does not automatically
produce a percentage. Respondent-level estimates need approved weights, design,
universes, missing-value treatment and disclosure rules.

## What decisions these sources can inform

| Question | Relevant evidence | Important restriction |
| --- | --- | --- |
| Which audiences report cultural or reading activities? | ECC and ENLEC published age/sex/region measures | Historical editions and their urban scope are explicit; not current demand forecasts. |
| How is time divided between paid work, care and other activities? | ENUT participation rates and participant-duration estimates | A duration among participants is not an average across all residents. |
| How do household spending and digital access differ? | ENPH and ENTIC published estimates; ECV context | Preserve edition, denominator and conditional population; do not combine percentages as though their universes match. |
| Where do tourism and microbusiness indicators suggest further investigation? | EGIT and EMICRON; existing territorial economic indicators | National or selected-city estimates cannot be reassigned to every municipality. |
| Which company does a name identify, and what evidence can we inspect? | Retained source NIT/name observations, bounded enrichment, independent official-list screening | Source evidence is not automatically a canonical identity, ownership edge or legal conclusion. |

These are usable evidence workflows, not automatic investment advice or
comprehensive compliance clearance. Cross-study respondent linkage is not
supported; aggregate comparisons require compatible periods and populations.

## Storage and refresh behavior

Metadata, source revisions, the compact company directory and reviewed published
estimates are shared retained layers. They are not downloaded again per customer.
Request-specific company enrichment remains bounded. Source download buffers and
temporary joins are not a reason to discard the searchable directory or evidence
behind an answer. Failed refreshes must preserve the last accepted generation.

The accepted 6cat directory occupies 47,349,760 bytes. The accepted RUES SQLite
file occupies 1,997,611,008 bytes (about 1.86 GiB), including search and provenance
indexes. Its approved 2,037,536-row source scan retained 1,423,728 observations
and 1,423,727 candidates. Together the sources expose 1,440,111 candidates;
this is not the number of unique companies in Colombia. Pegasus completed the
import with 2 CPUs / 2 GiB; more available machine capacity is authorized when
needed, as recorded in [the resource policy](PEGASUS_RESOURCE_POLICY.md).
See implementation and live receipts (`SURVEY_AND_DIRECTORY_IMPLEMENTATION_2026_09_08.md`, removed; see git history)
for the exact release identity and current acceptance boundaries.

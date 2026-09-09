# Competitive product research

## Evidence standard

Public pages and documentation were checked on September 9, 2026 UTC. An
advertised feature is a vendor claim; a documented interface is stronger evidence
of a designed integration, not proof of its live accuracy, licensed scope or
availability. No authenticated competitor workflow, customer SLA, precision,
recall, actual price or commercial entitlement was independently tested.

The supplied Compliance archive is dated April 2026 in its local report. It is
historical and its acquisition history was not independently established. Only
product-level descriptors are relevant here. Private details, credentials,
security allegations, endpoint exploits and competitor implementation code are
excluded from the product specification and Git payload. No captured service
endpoint was invoked. Public documentation is summarized, not republished.

## Signature capabilities

### Compliance: operational counterparty due diligence

The public site presents corporate/person screening, configurable sources,
private lists, user roles, batch input, continuous monitoring and ERP/CRM API
integration. Its positioning includes fuzzy matching for Latin American names
and consolidated due-diligence reports. These are advertised capabilities, not
measured comparisons.[^C01]

| Evidence ID | Capability actually evidenced | Product implication for CPDI | Boundary |
| --- | --- | --- | --- |
| C02 | Response documentation separates result presence, risk/warnings, source errors and disabled sources | Per-source result state and review workflow; retain successful results during partial failure | Do not assume any response or name match is a substantive finding |
| C03 | Additional attributes document a cached-name fast mode and counterparty association | Separate fast discovery from fuller refresh; explicit customer relationship | Its advertised name-cache size is not a corporate registry count |
| C04 | Failed-source retry is documented using an earlier query identity | Retry only failed work, preserve prior evidence and avoid double billing | Documentation examples are not tested production endpoints |
| C05 | Source-specific cache refresh is documented | Visible freshness and refresh policy, not silent perpetual caching | An online refresh is only meaningful for a source that supports it |
| C06 | Asynchronous callbacks and query identifiers are documented | Durable run status and signed customer webhook delivery | Callback security/reliability must be independently designed and tested |
| C07/C11 | Report download and source-capture retrieval are documented | Reproducible report plus inspectable evidence | Screenshot capture does not itself establish accuracy or legal effect |
| C08 | A risk score and operational/LAFT/reputational components are documented | Explainable, versioned policy dimensions; keep match confidence separate | Do not copy thresholds or infer the undisclosed model is calibrated |
| C09 | Name-existence lookup is documented independently | Missing identifier resolution should be a recoverable workflow | Existence in a cache is not current legal existence |
| C10 | Corporate knowledge forms include declared representatives, directors, shareholders, beneficial owners, finances and attachments | KYB portal, field provenance, missing-document requests and corroboration | This is customer-provided form information, not proof it all comes from public APIs |

Sources: [C02][c02], [C03][c03], [C04][c04], [C05][c05], [C06][c06],
[C07][c07], [C08][c08], [C09][c09], [C10][c10], [C11][c11].

**Important corrections.** The present homepage advertises more than 1,800
sources, while an older migration article advertises more than 3,827. These
different statements cannot establish a current, deduplicated operational
denominator.[^C01][^C12] Its documentation explicitly discusses source failures
and caching, so those features are parity requirements—not inventions unique
to CPDI. Public documentation includes sample/inconsistent-looking URLs and
confidentiality notices; no service quality inference follows from that alone.

The company's full value proposition is the repeated lifecycle around a
counterparty, not merely a search box. CPDI should compete on task completion,
review quality, usable context and transparent coverage. A matched legal name
without a completed review/report workflow is insufficient.

### Álgebra: statistical rigor and socioeconomic decision products

Álgebra Labs presents four areas: data governance/quality using GSBPM,
interoperability/Data Spaces, collection and microdata/AI, and communication
through analytical narratives. Its emphasis includes transferring technical
capacity to customers.[^A01]

Its separate Algebra Data page proposes automated local economic profiles,
territorial context, demographic/economic market-potential estimates and
structured natural-language responses. It explicitly positions itself against
raw-data repositories, generic dashboards and intensive manual consulting.
The page still carries a second-quarter-2026 early-access label and a pilot
registration link when inspected. That supports a published product direction,
not a verified generally available application.[^A02]

CPDI must therefore do more than attach an LLM to DANE. The proposed response is
question-specific statistical contracts, understandable cohort selection,
comparison rules, transparent scenario assumptions and a reusable brief. An
operator-facing quality system should support that customer experience without
making customers navigate statistical production machinery. GSBPM is a process
model; citing it is not a product certification.[^T01]

### DatosCol: data engineering, OSINT and agent execution

DatosCol's main page combines extraction, public-information analysis,
autonomous-agent systems and corporate knowledge capture using vector/RAG
systems.[^D01] Its services page additionally names MCP, ontologies, n8n
workflows and managed infrastructure.[^D02] The operations page describes
electoral-discourse analysis, a bioeconomy modelling proposal and multi-agent
architecture. During inspection its three report links resolved to the same
operations page; detailed outcome evidence was not available there.[^D03]

The relevant product lesson is **execution**, not a military visual theme or
agent count. CPDI needs a constrained research run with explicit tools, scope,
progress, citations, cancellation and a durable output. A private knowledge
workspace is useful later when customers bring documents and protocols.
No self-service pricing, public production API specification or measured
case-study outcomes were verified on the inspected DatosCol pages. Absence from
these pages is not proof those capabilities do not exist elsewhere.

## Comparative interpretation

| Dimension | Compliance evidence | Álgebra evidence | DatosCol evidence | Proposed CPDI response |
| --- | --- | --- | --- | --- |
| Primary workflow | Counterparty lifecycle | Statistical/contextual decision support | Engineered intelligence workflows | Shared cases across counterparty, market and investigation work |
| Durable business input | Documented forms and associations | Institutional requirements and statistical expertise | Private data and expert knowledge | Tenant-private inputs clearly separated from public evidence |
| Automation | Documented API, batch and callbacks | Public analytical-platform proposal | Advertised agents and integrations | Closed capabilities with persisted runs, not unrestricted tool execution |
| Evidence strength available here | Detailed public integration docs + marketing + historical archive | Public service pages + pilot product description | Public service and brief operations descriptions | Independent real-task acceptance before a feature is marked delivered |
| Unknowns | Accuracy, source entitlements, live pricing and full current UI | Actual access, exact supported variables/geographies and model validation | Product availability, API contracts and case outcomes | Publish our own exact scope, limitations and evaluation results |

These are different product/service mixes, not a league table. A commercial
claim of superiority would require comparable coverage, task scripts, labeled
benchmarks, current commercial terms and authorized evaluation accounts.

## Historical archive: intended use

Local reference: `COMPLIANCE_FULL_RECON.md`, source-descriptor JSON files and
frontend route/component identifiers under the supplied `scrapes/compliance`
directory. Descriptor count must be separated from unique providers, query
categories, document types, countries and functioning connectors. Repeated
entries across document types are not additional independent sources.

Bundle evidence can support **historical design inference** such as a screen or
workflow being represented in client code. It cannot show successful access,
what a customer plan includes, current data coverage, privacy permission or
service availability. The sanitized audit note remains local and ignored; no
archive content needs to become production CPDI code.

The local JSON audit found **327 distinct service descriptors**. Twenty-seven
document-type files contain 2,522 repeated memberships that collapse to those
same 327 descriptors. Of these, 181 carry a Colombia tag (97 Colombia-only and
84 shared with other country tags); 146 do not. These are archive-descriptor
counts, not live independent providers or operational sources. The complete
export and `ALL_SOURCES.json` are byte-identical. This is why neither duplicated
files nor document/country combinations should inflate our own coverage metrics.
The local audit also identifies separate historical form, batch, alert,
consultation-history, permission and source-error surfaces; their successful
execution was not observed.

## Decisions from the research

1. Preserve an explicit match-review flow; do not convert name retrieval into a risk verdict.
2. Add corporate declarations and corroboration, because public datasets alone
   cannot fill every dossier field.
3. Treat asynchronous execution, failed-source retries, freshness and evidence
   exports as baseline product quality, not premium decorations.
4. Make statistical comparability and answerability visible before a market
   answer is generated. Distinguish official estimates from scenario assumptions.
5. Productize repeatable questions; do not recreate each competitor's consulting
   business, infrastructure service or every advertised source category.
6. Design one shared case/report/monitoring layer and a capability-driven source
   model, with different subject and metric semantics.
7. Prove better outcomes with customer tasks and evidence audits; do not promise
   to outperform competitors from website research alone.

## Sources

All access dates: September 9, 2026 UTC. Publication dates are unspecified unless
noted; a crawl date is not a publication date. Source IDs are stable for the
requirements and design documents. No competitor payload examples are copied.

[^C01]: C01 — Compliance, [Compliance Validador LAFT](https://www.compliance.com.co/), undated current homepage; advertised workflow/coverage only.
[^C12]: C12 — Compliance, [Migración a la Nueva Versión de COMPLIANCE](https://www.compliance.com.co/migracion-a-la-nueva-version-de-compliance/), historical article; competing source-count claim, not current count proof.
[^A01]: A01 — Álgebra Labs, [Gobernanza de Datos, GSBPM e Interoperabilidad](https://algebra.com.co/), undated; service positioning.
[^A02]: A02 — Álgebra Labs, [Algebra Data](https://algebra.com.co/data/algebra_data.html), page displaying early access Q2 2026; published product proposal, access not tested.
[^D01]: D01 — DatosCol, [Inteligencia de Datos](https://datoscol.co/es), undated; service categories.
[^D02]: D02 — DatosCol, [Vectores de Operación](https://datoscol.co/es/servicios), undated; technical services.
[^D03]: D03 — DatosCol, [Registro de Operaciones](https://datoscol.co/es/operaciones), undated; short project descriptions and inspected link destinations.
[^T01]: T01 — UNECE, [GSBPM version 5.2 with further amendments](https://unece.org/sites/default/files/2025-06/GSBPM%20v5.2%20with%20further%20amendments.pdf), June 2025; statistical process-model reference, not vendor certification.

| ID | Publisher and exact reference | Use |
| --- | --- | --- |
| C02 | Compliance, [Respuesta API REST][c02], undated | Source-result and error semantics |
| C03 | Compliance, [Atributos Adicionales][c03], undated | Cached-name mode and counterparty association |
| C04 | Compliance, [Reintento de Fuentes Fallidas][c04], undated | Partial retry policy |
| C05 | Compliance, [Borrado de caché por fuente Individual][c05], undated | Targeted freshness control |
| C06 | Compliance, [Webhook][c06], undated | Async integration |
| C07 | Compliance, [Consumo API REST (PDF)][c07], undated | Report retrieval |
| C08 | Compliance, [Score de Riesgo][c08], undated | Documented scoring interface; no model validation |
| C09 | Compliance, [Consultar Existencia de Nombre][c09], undated | Separate name-resolution operation |
| C10 | Compliance, [Webservice Persona Jurídica][c10], undated | Tenant-owned completed KYB form and declared fields |
| C11 | Compliance, [Screenshot][c11], undated | Source evidence capture |
| T02 | W3C, [DCAT 3](https://www.w3.org/TR/vocab-dcat-3/) | Catalog/resource/distribution modelling |
| T03 | W3C WAI, [WCAG overview](https://www.w3.org/WAI/standards-guidelines/wcag/) | Accessibility target; conformance requires testing |
| T04 | Dagster, [Defining assets](https://docs.dagster.io/guides/build/assets/defining-assets) | Asset identity, dependencies and versioned computation |
| T05 | Dagster, [Partitions and backfills](https://docs.dagster.io/guides/build/partitions-and-backfills) | Bounded source refresh/partition execution |
| T06 | TanStack, [Query React overview](https://tanstack.com/query/latest/docs/framework/react/overview) | Existing server-state client foundation |
| T07 | Radix, [Accessibility](https://www.radix-ui.com/primitives/docs/overview/accessibility) | Accessible primitive behavior; application responsibility remains |
| T08 | Apache ECharts, [ARIA](https://echarts.apache.org/handbook/en/best-practices/aria/) | Chart descriptions/decals; table alternatives still required |
| T09 | SIC, [Principio de finalidad](https://www.sic.gov.co/recursos_user/boletin-juridico-feb2017/articulo/datos/el-principio-de-la-finalidad-debe-tenerse-en-cuenta.html), February 2017 | Purpose limitation includes public personal data; not a complete legal opinion |
| T10 | SIC, [Política de Tratamiento de Datos Personales](https://sedeelectronica.sic.gov.co/politica-de-tratamiento-de-datos-personales), undated current page | Sensitivity and restricted-access principles; product legal review remains required |
| T11 | OpenID Foundation, [OpenID Connect Core 1.0, errata set 2](https://openid.net/specs/openid-connect-core-1_0.html), December 15, 2023 | Standards-based account authentication design; not a selected/provisioned provider |

[c02]: https://docs.compliance.com.co/api/consumo-servicio/respuesta/
[c03]: https://docs.compliance.com.co/api/consumo-servicio/atributos-adicionales/
[c04]: https://docs.compliance.com.co/api/consumo-servicio/reintento-fuentes-fallidas/
[c05]: https://docs.compliance.com.co/api/consumo-servicio/borrar-cache-fuente/
[c06]: https://docs.compliance.com.co/api/consumo-servicio/webhook/
[c07]: https://docs.compliance.com.co/api/consumo-servicio/pdf/
[c08]: https://docs.compliance.com.co/api/consumo-servicio/score-riesgo/
[c09]: https://docs.compliance.com.co/api/consumo-servicio/consultar-existencia-nombre/
[c10]: https://docs.compliance.com.co/sarlaft/webservice/persona-juridica/
[c11]: https://docs.compliance.com.co/api/consumo-servicio/screenshot/

# CPDI analyst product UI

## Product boundary

The product plan and release criteria are maintained in
[`product/FINAL_PRODUCT_PLAN.md`](product/FINAL_PRODUCT_PLAN.md). The guided-brief code on the
coverage-gap branch is not a claim of a new live deployment.

The analyst interface is organized around decisions, not around the internal data
catalog. It exposes three primary workflows and keeps catalog inspection as a
secondary evidence tool:

| Route | Workflow | Live inputs |
| --- | --- | --- |
| `/screening` | Company 360 and compliance review | canonical entities, finance observations, procurement relationships, source coverage |
| `/markets` | Territory and market intelligence | DANE geography profiles, GDP, population, GEIH, SIPSA and official DIVIPOLA geometry |
| `/investigations` | Guided decision briefs, company investigations and optional source planning | reviewed aggregate recipes, exact-period DANE context and promoted entities; arbitrary prose remains discovery-only |
| `/sources` | Source and dataset explorer | catalog search, schemas, quality, counts and provenance |

The interface must never convert missing source coverage into a compliance
clearance. Missing sanctions, PEP, judicial, beneficial-ownership, adverse-media
or monitoring coverage stays visible as an unresolved evidence gap.

## Frontend stack

- React and Vite provide the application and immutable production bundle.
- TanStack Router owns typed URL state and route-level lazy loading.
- TanStack Query owns bounded API reads, caching and explicit failure states.
- TanStack Table renders procurement and evidence rows without requiring a
  generic CRUD framework.
- ECharts renders analytical charts in SVG mode.
- MapLibre renders the DANE department map from CPDI's same-origin boundary
  endpoint.
- Cytoscape renders the bounded company-counterparty network.
- React Hook Form and Zod validate analyst inputs before queries run.

Refine is intentionally not used: the product is an evidence and decision
workflow, not a CRUD administration panel. Next.js would add a second server
framework without replacing the existing credential-holding Node BFF. OpenSearch
is not required at the current catalog size because the API's indexed search
contract already supplies bounded discovery.

## Data and credential flow

```text
browser
  -> same-origin Node BFF
     -> allowlisted, read-only CPDI API routes
     -> official DANE DIVIPOLA boundary service

browser never receives CPDI_PUBLIC_READ_BEARER
```

The BFF accepts only the documented public GET surface, validates query
parameters, injects the upstream bearer on the server, retries only bounded
transient reads and fails closed. The DANE geometry adapter validates exactly 33
unique department codes and returns only code, name and simplified geometry.

## Loading policy

The home shell and each screen load independently. ECharts, MapLibre and
Cytoscape are dynamic chunks, so users do not download mapping or graph code
until they open the corresponding view. Network and catalog queries are bounded;
the browser does not ingest the complete public-data corpus.

## Acceptance gates

Before a preview or production release is accepted:

1. strict TypeScript, frontend unit tests, Cloudflare Worker typecheck, and the production Vite build pass;
2. repository format, lint, package-boundary, registry and offline tests pass;
3. the Cloudflare Container image builds cleanly with `prewarm` and zero embedded secrets;
4. end-to-end local and container runtime tests exercise the live BFF and API;
5. company and territory pages show real evidence, and incomplete source
   coverage remains explicit.

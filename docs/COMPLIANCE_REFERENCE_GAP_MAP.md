# Compliance product reference gap map

## Evidence boundary

This map uses the local compliance.com.co scrape only as an untrusted product
reference. No authentication bypass, vulnerable endpoint, personal contact,
credential, proprietary implementation or scraped source payload is copied,
executed or treated as an authorized data source.

The structured inventories contain 97 Colombia-only checks, 181 checks that can
apply to Colombia, and 327 checks overall. Those are vendor service variants,
not 327 unique public datasets: the list includes duplicate risk-only/cache/web
variants, private databases, paid partners and source aggregations.

## What the reference proves users expect

| Product capability | CPDI status | Required next product slice |
| --- | --- | --- |
| Search a person or company across many checks | Partial | Compose a reviewed counterpart lookup from promoted source adapters; never infer a compliance conclusion from a name match alone |
| Source catalog and per-source coverage | Live foundation | Add customer-facing source freshness, latency, error and access-status views |
| Evidence-backed cases and notes | API foundation | Build the operator UI and explicit review/decision workflow |
| Entity and relationship graph | API foundation | Promote source-backed identities and reviewed edges; preserve temporal validity and evidence |
| Batch counterpart upload and progress | Missing product workflow | Add bounded CSV/XLSX intake, validation, deduplication, progress and resumable result export |
| Continuous monitoring and alerts | Partial orchestration | Add reviewed watchlists, change detection, alert routing, acknowledgement and audit history |
| PDF/HTML/JSON reports | Runtime foundation | Activate approved templates and reviewed source-backed report journeys |
| KYC/SARLAFT forms, files, signatures and beneficial owners | Missing | Add a separately governed customer-data workflow only after privacy/retention approval |
| Tenant roles, plans and private lists | Partial primitives | Add explicit tenant administration, RBAC tests, quotas and private-list provenance |
| Source operations dashboard | Partial telemetry | Expose bounded per-source success/error/latency statistics without leaking sensitive requests |

## Colombia source families suggested by the reference

The 97 Colombia-only service names cluster into source families that should be
evaluated against the existing CPDI registry and access policy:

- company registry, corporate status and financial statements;
- PEP, sanctions, disciplinary and fiscal-responsibility records;
- judicial proceedings, criminal-record certificates and prosecutor notices;
- procurement, contractor sanctions and public-servant declarations;
- tax, customs, fictitious suppliers and RUT status;
- professional licences and disciplinary registries;
- mining, environmental, transport and traffic registries;
- health/social affiliation and identity-status checks;
- adverse media and official wanted-person notices.

Each candidate still needs a lawful access route, source terms, stable identity
keys, freshness semantics and an evidence contract. A vendor having a named
service is not proof that CPDI may scrape, store or automate the same source.

## Recommended product order

1. Ship one company/person counterpart lookup that returns source facts,
   possible matches, freshness, evidence and explicit unresolved questions.
2. Add bounded batch upload using the same reviewed lookup contract.
3. Add monitored counterpart lists and change alerts.
4. Add geographic/economic investment journeys from DANE and other promoted
   metric sources.
5. Add forms, signatures and customer-supplied KYC data only after governance,
   retention and access-control approval.

This keeps the platform API-first and selective: common public metadata remains
in the catalog, reusable high-value tables can be materialized, and expensive or
rare checks are fetched on demand with bounded caches and provenance.

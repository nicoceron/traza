# UN Security Council organization screening

This adapter adds an organization-only projection of the official United
Nations Security Council Consolidated List beside the existing OFAC SDN/ALT
projection. It is a candidate screen, not identity confirmation, clearance,
ownership analysis, or a canonical-entity merge.

## Official source and bounded P07 request

The Security Council's [Consolidated List page](https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list)
provides the current list in XML, HTML and PDF. The stable XML locator used by
the adapter is:

```text
https://scsanctions.un.org/resources/xml/en/consolidated.xml
```

The locator currently redirects to a short-lived signed object on
`unsolprodfiles.blob.core.windows.net`. P07 must own redirect validation and
receipt redaction. The source host and redirect host are both explicit policy
inputs; a signed query string must never be retained or copied into a customer
request.

P07 request bounds are:

- `GET` through the existing managed HTTP client;
- expected content types `application/xml` or `text/xml` (parameters may be
  present and are validated by P07);
- maximum response body `16 MiB`, the existing organization/source evidence
  cap;
- the existing host rate, timeout, retry and raw-evidence retention policy;
- one shared cached source snapshot, not one full-list copy per customer query.

The page describes entity fields as permanent reference number, name, original
script name, A.k.a., F.k.a., address, listed-on date and other information.
The projection retains only the identity and matching fields needed here:
`DATAID`, `REFERENCE_NUMBER`, `VERSIONNUM`, `UN_LIST_TYPE`, entity primary
`FIRST_NAME` (with `NAME` accepted for injected compatibility fixtures),
`LISTED_ON`, and source-labelled `ENTITY_ALIAS/ALIAS_NAME` values. The source
date tokens are retained exactly when bounded; an ISO token is calendar-checked
but a non-ISO upstream token is not silently coerced or used as identity
evidence. Optional alias `NOTE` fields are ignored. Individual records,
addresses, comments, identifiers and other person-bearing text are excluded
from the returned projection.

## Direct module interface

Main integration imports these names directly from
`cpdi_source_web.organization_screening`:

```python
UN_CONSOLIDATED_URL
UN_ORGANIZATION_VERSION
normalize_un_entities(body: bytes) -> dict
screen_un_name(
    name: str,
    projection: Mapping | None,
    *,
    strong_aliases_only: bool = False,
) -> dict
```

`normalize_un_entities` validates the XML root, required entity identity/date
fields, bounded numeric `DATAID`, duplicate identities, XML size and XML
security. The current projection contract version is
`unsc-organization-names/3`; cache keys must include it. It returns a
projection with these important fields:

```text
version, source_id, source_system_id, source_url, source_version, source_updated_at,
retrieved_at, source_status, cache_status, coverage, scope,
aliases_complete, primary_organizations_checked, aliases_checked,
strong_aliases_checked, source_records, source_records_seen,
source_records_rejected, errors, source_bytes, source_body_sha256,
projection_sha256, entries
```

Each entry has `listing_id` (numeric `DATAID` string), `source_key`
(`REFERENCE_NUMBER`), `version_num`, `name`, `listed_on`, `un_list_type`, and
`aliases`. Each alias retains `name`, the exact source `quality` and
`alias_type` literals, `method`, and `source_field`.

Each screening candidate includes `listing_id`, `source_key`, `name`,
`programs`, `matched_name`, `method`, `alias_quality`, `alias_type`,
`listed_on`, `version_num`, `source_identity`, `matching_evidence`, and
`identity_status`. `matching_evidence.identity_confirmation` is always
`false`; a normalized name match is not a confirmed external identity.

The result also includes `alias_methods_not_checked`. Because the typed
integration candidate contract permits only primary and explicitly strong
methods, an unqualified alias is retained in the projection but is not emitted
as a candidate; its exact method is reported here and in `not_checked`.

The result also exposes `source_id: "UN_SECURITY_COUNCIL"`, `list_version`
(the retained source version), and `checked_at` (the P07/cache retrieval time)
for additive per-source checks.

## Alias method rule

The UN entity documentation names A.k.a. and F.k.a. aliases but does not by
itself establish a Good/Low quality scale for entity aliases. The adapter
therefore never infers strong quality from the presence of an alias:

- `normalized_primary_name` is used for an exact normalized `NAME` match;
- `normalized_strong_alias` is used only when the XML contains an explicit
  `QUALITY` literal of `Good`, `Good quality` or `Strong`;
- unqualified A.k.a. and F.k.a. values retain `normalized_un_aka` and
  `normalized_un_fka`; other unqualified aliases retain
  `normalized_un_alias`. These methods are reported as not checked, never
  relabelled as strong and never emitted as typed candidates.

The exact alias method and source quality are carried to main integration. An
unqualified alias is not silently promoted to the OFAC-style strong-alias
meaning. `strong_aliases_only=True` remains a backwards-compatible narrowing
switch; the adapter's typed candidate result already excludes non-strong
aliases and adds `weak_unqualified_aliases` plus the exact method names to
`not_checked`.

## Source result semantics

`screen_un_name` returns `clearance: false` and `auto_merge: false` in every
state. A complete fresh projection uses these source-local statuses:

| Status | Meaning |
| --- | --- |
| `matched` | At least one exact normalized primary/alias candidate; one or more matching representations may belong to the same source listing. |
| `no_match` | No exact candidate in the complete entity projection. |
| `ambiguous` | More than one source listing matches, or a partial projection has no candidate. |
| `unavailable` | No usable projection was available; candidates and evidence are empty. |
| `stale` | A cached projection was used after a source failure; `underlying_status` retains the match outcome from that cached revision. |

`coverage: partial` is explicit. A positive candidate remains a candidate but
an absent name becomes `ambiguous`, never a fresh `no_match`. A stale result
retains source dates, source version, body SHA-256, projection SHA-256, byte
count and cache state in its evidence. Errors are bounded safe codes only. If
one entity fails the bounded entity schema while others remain usable, the
projection is partial with `UN_ENTITY_SCHEMA_PARTIAL`; it never claims a
complete source or a fresh negative. Valid primary and explicitly strong alias
candidates and their checked counts remain available on partial UN input.

The existing OFAC `VERSION`, `normalize_sdn`, `normalize_aliases`,
`normalized_name` and `screen_name` callables are unchanged. Main integration
can map this source-local result into its additive per-source checks while
preserving the frozen top-level OFAC response.
# Final live parser check — 2026-09-07

Main independently exercised normalizer `/3:primary-strong/1` against the official
UN XML: 275 organizations, zero rejected organizations, no source errors. The
2,176,957-byte response hash was
`683c29b7a7dedca7fdb5e48728b18d692e6bbbb1f41616c8aa8430b6f585c2a2`.
A retained primary organization produced a positive candidate, the synthetic
negative produced no name candidate (not clearance), and a restarted runtime
reused identical evidence. Raw request scratch was removed. Only organization
projections are cached; no person projection was retained.

The previously rejected record used the standard XSD date timezone form
`YYYY-MM-DD-HH:mm`. Version 3 preserves that bounded source literal without
inventing a local time. A synthetic regression covers this case. This follows
the [W3C date lexical representation](https://www.w3.org/TR/xmlschema11-2/#date).
Earlier partial checks below remain historical receipts, not the final result.
Live adapter proof alone is not Kubernetes or customer acceptance proof.

# DANE decision backbone

This lane publishes a compact, revision-pinned analytical read model for all 33
department-level DIVIPOLA records and 1,122 municipalities. It is separate from
the broad catalog: the catalog tells an analyst what exists, while this backbone
supplies reusable observations for the Territory & Market workspace.

## Included observations

| Source product | Grain exposed by CPDI | Current bounded series |
| --- | --- | --- |
| DANE departmental GDP | Department and year | Current-price GDP, GDP per capita and real annual growth, 2005-2025pr |
| DANE departmental GDP by activity | Department, 12 CIIU groups and year | Value, real growth and department share, 2005-2025pr |
| DANE municipal value added | Municipality and year | Current-price value added, 2011-2024p; 2024p activity split and department share |
| DANE population projections | Department, area and year | Total population, 2018-2050; area components through 2045 |
| CENU structural map endpoint | Department, 2024 product period | Economic-unit count and units per 1,000 projected residents |
| DANE departmental monetary poverty | Published department and year | Poverty, extreme poverty, Gini and per-capita income, 2021-2025 |
| GEIH monthly annex | Colombia total and month | Participation, employment and unemployment rates through July 2026 |
| DANE IPC annexes | Colombia total, spending division or published city and month | National and city monthly series from 2017, plus current national/division snapshot |
| SIPSA wholesale historical annex | Product, market and month | Four displayed same-product/same-market change signals from the bounded 2025 pulse |

The profile contract defines 13 metric groups. A fully covered department such
as Antioquia returns 11 groups; a selected municipality returns value added and,
where DANE publishes that city, its own IPC series. Missing departmental poverty
or city IPC is returned as missing coverage, never copied from another territory.
GEIH and SIPSA remain national comparators. City IPC is not presented as a
department-wide estimate, and SIPSA is not presented as the official inflation
index.

## Build and retention

The checked-in artifact is a deterministic aggregate projection, not Bronze
source data. It is about 418 KiB compressed and 4.1 MiB decompressed. The ten
source responses/workbooks are not committed or copied into the pilot volume by
this release. The compiler verifies their SHA-256 revisions, expected workbook
structure, code coverage and exact DIVIPOLA joins before emitting gzip JSON:

```bash
uv run python releases/native_stack_r1/build_dane_market_profile.py \
  --departmental-gdp /secure/input/gdp-total.xlsx \
  --departmental-gdp-activity /secure/input/gdp-activity.xlsx \
  --municipal-value-added /secure/input/municipal-value-added.xlsx \
  --population-projections /secure/input/population.xlsx \
  --labor-geih /secure/input/geih.xlsx \
  --sipsa-wholesale /secure/input/sipsa.xlsx \
  --cenu-business-units /secure/input/cenu.json \
  --departmental-poverty /secure/input/poverty.xlsx \
  --ipc-snapshot /secure/input/ipc.xlsx \
  --ipc-city-series /secure/input/ipc-cities.xlsx \
  --retrieved-on YYYY-MM-DD \
  --output releases/native_stack_r1/data/dane-decision-backbone-YYYY-MM-DD.json.gz
```

Production ingestion must still use the normal managed-HTTP path: preserve the
immutable, content-addressed source response and receipt, parse it, normalize it,
review it, then promote the compact projection. Temporary downloads, extracted
workbooks, DuckDB state and join spill are deleted after the run. Immutable
evidence is retained and deduplicated so a conclusion remains reproducible.

Every returned metric carries the upstream URL, source system, retrieval date,
body hash and source revision. Department and municipality joins are code-first
against the pinned DIVIPOLA reference; source titles and names are not trusted as
join keys.

## Promotion

Static Kustomize deployment keeps analytical domains fail-closed. After an image
release, restore Company 360 and then add this independently verified DANE
backbone:

```bash
ops/kubernetes/promote-company-counterparty.sh
ops/kubernetes/promote-dane-market-profile.sh
```

The DANE promotion validates the running release, existing activation, tracked
artifact/evidence hashes, geography version and exact 11-revision release set.
It atomically creates a combined activation manifest, restarts only the API and
proves an authenticated Antioquia profile returns 11 metric groups and 10
revisions actually used by that profile. The municipal value-added revision is
correctly absent from a department response. The web BFF exposes only bounded,
read-only geography list and profile routes; its server credential is never sent
to the browser.

This is a high-value shared DANE backbone, not a claim that every DANE product is
analytically normalized. Other catalogued DANE products remain discoverable and
are fetched on demand until a repeated use case justifies another promoted read
model.

## Current accepted live proof

Release `sha-c5d6828654ef00689049f492758e9b4b19b77c7a` runs provider
`dane-decision-backbone-2026-09-04-v2`, with artifact SHA-256
`0586cd8f183240cd78d83574ce2e80a4ca88fd820cbf1f89310695d8d7faf23e`.
The authenticated promotion check returned 11 Antioquia metric groups backed by
10 actually used source revisions. Public browser acceptance returned 874
Antioquia observations, all 125 Antioquia municipalities across two bounded
pages, and Medellin's municipal value-added and city-IPC profiles. Company 360
remained active after the independent DANE promotion. The secret-free receipt is
[`connected-products-k3s-verification-2026-09-04-c5d6828.json`](../../releases/native_stack_r1/connected-products-k3s-verification-2026-09-04-c5d6828.json).

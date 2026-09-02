# DANE territory and market profile

This lane publishes a compact, source-revision-pinned profile for all 33
department-level DIVIPOLA records. It is separate from the broad catalog: the
catalog tells an analyst what exists, while this profile supplies a small set of
ready-to-use observations for the Territory & Market workspace.

## Included observations

| Source product | Grain exposed by CPDI | Current bounded series |
| --- | --- | --- |
| DANE departmental GDP | Department and year | Current-price GDP and real annual growth, 2005-2025pr |
| DANE population projections | Department, area and year | Total population, 2018-2050; area components through 2045 |
| CENU structural map endpoint | Department, 2024 product period | Economic-unit count and units per 1,000 projected residents |
| GEIH monthly annex | Colombia total and month | Participation, employment and unemployment rates through July 2026 |
| SIPSA wholesale historical annex | Product, market and month | Twelve selected same-product/same-market percentage-change signals for December 2025 |

GEIH and SIPSA are national market context in this release. They are deliberately
rendered apart from the selected department and must not be described as
department estimates. SIPSA absolute prices are not combined because the source
uses product-specific kilogram, litre, or unit bases.

The checked-in provider artifact is an aggregate projection, not Bronze source
data. It is currently about 267 KiB. The four workbooks and the CENU response are
not committed or loaded into the persistent volume. The generator verifies their
SHA-256 revisions, exact department coverage, and expected workbook structure,
then emits deterministic JSON:

```bash
uv run python releases/native_stack_r1/build_dane_market_profile.py \
  --departmental-gdp /secure/input/gdp.xlsx \
  --population-projections /secure/input/population.xlsx \
  --labor-geih /secure/input/geih.xlsx \
  --sipsa-wholesale /secure/input/sipsa.xlsx \
  --cenu-business-units /secure/input/cenu.json \
  --retrieved-on YYYY-MM-DD \
  --output releases/native_stack_r1/data/dane-market-profile-YYYY-MM-DD.json
```

Every returned metric row carries the exact upstream URL, source system,
retrieval date, body hash, and source revision. Department joins are code-first
against the pinned DIVIPOLA reference; source titles and department names are not
trusted as join keys.

## Promotion

Static Kustomize deployment keeps analytical domains fail-closed. First restore
the reviewed Company 360 activation after an image release, then add this DANE
profile without replacing the Company 360 domains:

```bash
ops/kubernetes/promote-company-counterparty.sh
ops/kubernetes/promote-dane-market-profile.sh
```

The DANE promotion validates the running release, existing activation, tracked
profile and evidence hashes, geography version, and exact six-source revision
set. It atomically creates a combined activation manifest, restarts only the API,
and proves an authenticated Antioquia profile returns five metric groups and six
source revisions. The web BFF exposes only bounded read-only geography list and
profile routes; it never sends its server credential to the browser.

This is not generic metric execution and it is not a claim that all DANE products
have been analytically normalized. The broader catalog remains metadata-first;
additional DANE products require their own grain, revision and promotion
contracts.

## Current accepted live proof

Release `sha-81d0858a30dae054152e0a3f028b5b42be42a465` is active on the home
K3s pilot. The actual in-pod verifier returned department `05`, five metric
groups, and six source revisions. Browser acceptance exercised Territory &
Market and the DANE-filtered catalog without exposing a bearer credential.

The provider artifact SHA-256 is
`acfad2ca628a0864d26a46a152c4107e2d74d0bcba989cb054bfd8853a141196`.
The combined activation manifest SHA-256 is
`5218fee45326a7d1236e1e15c40ec656cdc65c207da86a996c2d1f34785668e1`.
See
[`dane-market-profile-k3s-verification-2026-09-02-81d0858.json`](../../releases/native_stack_r1/dane-market-profile-k3s-verification-2026-09-02-81d0858.json)
for the secret-free acceptance receipt.

# CPDI former demo deferrals

Status: reopened on 2026-08-27

These items are no longer excluded by an active demo profile. They remain honest
production gates until new evidence passes them. Engineering work may proceed in
parallel, but the release must not relabel an external approval or untested restore
as complete.

These items were intentionally deferred while the product was scoped as a
disposable demo. That scope was superseded; deferral never converted them into
passed production gates.

## G9: off-host recovery

- Choose an independent off-host destination for mutable state.
- Define approved RPO and RTO targets.
- Replicate `catalog.sqlite`, `app.sqlite`, `ducklake_catalog.sqlite`, and Dagster
  instance state.
- Restore every store into an isolated environment.
- Run database integrity, migration, application, lineage, and projection checks.
- Record measured RPO/RTO and operator evidence.
- Enable a production backup claim only through a separately validated release.

Trigger: before retaining irreplaceable reviewer decisions, cases, audit history,
credentials, production checkpoints, or externally relied-upon service state.

## G10: governance and release approval

- Name the legal/privacy reviewer, data steward, security approver, and release owner.
- Re-verify the Colombian legal and regulatory baseline at the go-live date.
- Review source terms, licenses, citation duties, redistribution restrictions, and
  DANE statistical-reserve conditions for every promoted source.
- Approve personal-data classifications, retention, deletion, correction, access,
  model-provider data flow, and responsible-use controls.
- Rotate every planning/demo credential before production use.
- Retain signed decisions and their evidence hashes in the release bundle.

Trigger: before public production access, regulated/compliance use, external report
distribution, person-level processing, or a claim that a dataset is approved for
automated decision support.

## Production-only G7 and G8 work

- Conduct representative-user UAT rather than only the guided demo walkthrough.
- Complete manual screen-reader review and disposition every accessibility finding.
- Run the agreed production load and soak profile on the target VPS/object store.
- Measure live-source reliability, capacity, alerting, and actual monthly cost.
- Validate production DNS, TLS, edge controls, source credentials, and operational
  ownership.

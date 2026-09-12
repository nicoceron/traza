# Durable workflow extension

Implements the dependency-ordered case work in FINAL_PRODUCT_PLAN.md on P05,
P18 and the existing private API. Frozen R1 contracts and public source reads
remain compatible. This is an additive contract, not a new persistence system.

* A workflow belongs to an existing private case. Each accepted command writes
  a complete immutable revision, an actor-bound operation receipt and audit in
  one P05 transaction. Updates require the expected workflow revision. Replays
  return the original revision; another payload with the same key is rejected.
* Source evidence is resolved by the API from existing producer services. The
  browser submits candidate identifiers or retained buyer-case identifiers,
  never authoritative source facts. Private scope, tasks, quotations and analyst
  conclusions never enter the shared source cache.
* Commercial states, shortlist readiness, source outcomes, review and business
  disposition remain separate. Closing needs a reason; a claimed win needs a
  customer evidence receipt. Missing required checks prevent approval. Scope or
  evidence changes reopen review and retain previous conclusions.
* At most ten shortlist candidates are explicit selections. Prices compare only
  with equal currency, quantity, unit, tax and delivery bases and valid dates.
  Capability and certificate records are declarations with exact scope, never
  inferred from directory membership or issuer accreditation.
* Reports pin a workflow revision and use P18's fetch-free rendering and P03
  artifact verification. P05's existing report lifecycle remains authoritative.
  Render failure is a failed report; downloads require current tenant/case access.
* Changes compare exact accepted source identities/revisions. Truncated or
  incomplete responses cannot establish removal. Duplicate changes produce one
  task; acknowledgements and reopened decisions remain in revision history.
* All collection reads are bounded and cursor-scoped. No synthetic examples,
  production data or credentials are checked into Git. Source licensing,
  customer identity-provider setup, recovery and customer acceptance are
  independently verified release dependencies.

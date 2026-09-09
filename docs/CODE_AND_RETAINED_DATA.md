# Code versus retained data

The September 8 checkpoint versions code, tests, contracts, documentation and
small reviewed aggregate outputs. It does not upload the full company directory,
source-foundation inventory, survey search database, raw source downloads or
container images to Git. No existing local or Pegasus files are deleted.

Generated source-foundation and survey-discovery directories are ignored. Their
current local totals are approximately 985 MB and 171 MB respectively. The two
largest generated SQLite indexes are 599,093,248 and 144,572,416 bytes. These
derived artifacts are not raw data, but they still do not belong in source control.
The accepted company directory is separately retained on Pegasus's data volume.

The source builders remain in `releases/native_stack_r1/`. They need their
documented real evidence inputs; they do not manufacture replacement records.
The image packager intentionally consumes the available retained data directory,
so a code-only clone is not by itself a complete data-bearing release. A release
must bind and validate the matching retained artifacts before deployment.

Tests that require retained inventories are distinct from isolated unit tests.
A passing suite with local data is not proof that a code-only checkout includes
those inputs. Do not fill missing artifacts with mocked product data or suppress
their absence as a successful release. Clean-checkout artifact provisioning is
a separate acceptance item tracked in the self-service completion work.

The small household/survey published-estimate outputs are versioned because
they contain reviewed aggregate measures and their source provenance, not
respondent records. They do not claim universal DANE or ontology coverage.

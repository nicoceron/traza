# Development and validation on Pegasus

> **Historical note:** This runbook documents an earlier two-node home-lab setup where
> heavy jobs ran over SSH on `pegasus`. It is retained for historical reference; local
> development, full test suites, and the interactive demo run directly on macOS or Linux
> as documented in [`README.md`](../README.md).

The Mac is the editing and orchestration host. Run dependency installation,
complete test suites, fixtures, image builds and scans on Pegasus. Use one heavy
job at a time, with a 3 GiB memory limit and two CPU cores, reserving capacity for
the existing K3s services. Do not fall back to local Docker when remote setup is
incomplete.

## Checkout and tools

The current validation checkout is
`/home/ceron/cpdi-local-build/checkouts/r8`. It is a normal Git checkout with a
detached HEAD. Transfer reviewed commits through SSH Git transport, then check out
the exact commit under the shared lock after verifying the tree is clean. Do not
copy credentials or the Mac's dependency directories. Provision reviewed metadata
through [the retained-data procedure](CODE_AND_RETAINED_DATA.md).

The user-owned tools are under `/home/ceron/.local/bin`: Python 3.12 through uv,
Node 22, and the Docker client. Set this PATH explicitly in noninteractive jobs.
The Docker client uses
`DOCKER_CONFIG=/home/ceron/.local/share/cpdi-docker`. Client installation
does not establish daemon or image-build readiness. Tool versions,
upstream checksums and installation receipts are retained on Pegasus under
`cpdi-local-build/tooling` and `.local/share/cpdi-tooling`.

## Host dependencies

Python wheels do not supply every native PDF library. On the inspected Ubuntu
26.04 host, the combined missing dependencies for PDF validation and supported
rootless Docker prerequisites are:

```sh
sudo apt-get install --no-install-recommends \
  uidmap rootlesskit slirp4netns \
  libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 \
  fontconfig libgomp1 fonts-urw-base35
```

The administrator runs this command in their own terminal. Recheck the host's
package state before reuse. Follow the upstream [WeasyPrint installation
instructions](https://doc.courtbouillon.org/weasyprint/v69.0/first_steps.html)
and [Docker rootless prerequisites](https://docs.docker.com/engine/security/rootless/).
Keep the host's AppArmor policy and live K3s containerd ownership intact.

After installation, verify native PDF loading with this tiny synthetic,
in-memory render inside the serial execution wrapper below. It creates no file
and does not establish acceptance of the full report workflow:

```sh
uv run python - <<'PY'
from weasyprint import HTML

pdf = HTML(string="<p>CPDI native PDF dependency check</p>").write_pdf()
assert pdf.startswith(b"%PDF-")
print(f"Native PDF render passed: {len(pdf)} bytes in memory")
PY
```

After syncing the frozen Python environment, install the matching spatial
extension using the same command as
[CI](../.github/actions/python-env/action.yml):

```sh
uv run python - <<'PY'
import duckdb

connection = duckdb.connect()
connection.execute("INSTALL spatial FROM core")
connection.execute("LOAD spatial")
assert connection.execute(
    "SELECT loaded FROM duckdb_extensions() WHERE extension_name = 'spatial'"
).fetchone() == (True,)
connection.close()
PY
```

The locked DuckDB version selects the extension ABI. A missing extension is an
environment failure, not a reason to skip geographic acceptance.

## Serial execution

Run this on Pegasus after choosing a unique unit name for the invocation:

```sh
systemd-run --user --wait --pipe --collect \
  --unit=cpdi-validation-UNIQUE \
  --property=MemoryMax=3G --property=CPUQuota=200% \
  /usr/bin/flock /home/ceron/cpdi-local-build/heavy.lock \
  /bin/sh -eu -c '
    export PATH=/home/ceron/.local/bin:$PATH
    export DOCKER_CONFIG=/home/ceron/.local/share/cpdi-docker
    cd /home/ceron/cpdi-local-build/checkouts/r8
    git rev-parse HEAD
    mkdir -p artifacts/tmp
    uv run pytest -q ops/tests --basetemp artifacts/tmp/ops
  '
```

Keep every `--basetemp` inside `artifacts/tmp`, the workspace temp root:
`tests/foundation/test_dev_tooling.py::test_tmp_path_fixture_is_isolated` fails
for any other temp root. pytest does not create the parent directory, hence the
`mkdir`.

Use the same lock for dependency installation, other test suites, fixture servers
and builds. Retain the exact commit, command, exit status, full output and systemd
resource totals. A lock timeout means the job did not run. Keep failed attempts
and write a new receipt for a retry. The repository's [verification commands](../README.md#verify-a-checkout)
remain the acceptance checks; this wrapper only controls their execution host and
resource use.

An image build runs inside the Docker daemon, so limiting its CLI alone does not
limit the build. Before image work, verify the rootless daemon and its builder
are in a bounded user-service cgroup and use the same serial lock. Installation
of the client alone is insufficient. Follow the existing
[snapshot release operators](../ops/kubernetes/snapshot_release/README.md), keeping
source validation, image verification and live deployment receipts separate.

## Full validation

`/home/ceron/cpdi-local-build/tooling/claude-validate.sh` runs the repository's
verification commands at one exact commit in the r8 checkout and always hands the
checkout back clean; the README beside it documents its steps and outputs. Push the commit to
the checkout over SSH first:

```sh
git push ssh://pegasus/home/ceron/cpdi-local-build/checkouts/r8 HEAD:refs/heads/validate/NAME
```

Then start the run on Pegasus as a background unit inside the serial envelope. It
waits for the shared lock, so it never overlaps another agent's run:

```sh
systemd-run --user --collect --unit=cpdi-validation-RUN \
  --property=MemoryMax=3G --property=CPUQuota=200% \
  /usr/bin/flock /home/ceron/cpdi-local-build/heavy.lock \
  /home/ceron/cpdi-local-build/tooling/claude-validate.sh \
  RUN /home/ceron/cpdi-local-build/checkouts/r8 COMMIT static ops web pytest
```

The unit keeps running after the SSH session ends (the user manager lingers). Follow
`/home/ceron/cpdi-local-build/runs/RUN/validation.log`; `results.tsv` in the same
directory gets one line per command with its exit code and duration. On this
host the `pytest` step takes about 75 minutes and `ops` about 16. For a subset,
use `pyfocus=path,path` steps instead of `pytest`. `packages/cpdi-search/tests`
and `apps/api/tests` cannot be collected in one pytest session (their `conftest`
modules collide), so give each its own `pyfocus=` step.

A clean result:

- Every line of `results.tsv` has exit code 0.
- Each pytest summary line has no `failed` and no `error`. The `pytest` step
  deselects 4 tests by marker (live, Hetzner, OpenAI and release-evidence gates).
- Every skip states its reason; the script runs pytest with `-rs`, which lists
  them at the end of each step. Pegasus's CPUs (Intel i5-2430M) have no AVX2, so
  the 32 tests that build or search a Lance index (30 in
  `packages/cpdi-search/tests`, 2 in `tests/e2e/test_vertical_slices.py`) skip
  with `LANCE_CPU_UNSUPPORTED: Lance search is unavailable on this CPU; the
  installed wheel requires AVX2.` They run on any AVX2 host, and their skip here
  is not search acceptance. The r8 checkout has the retained data installed, so no
  test skips with `retained data not installed`. The other skips are opt-in or
  operator-run acceptance checks (real clamd, browser acceptance) and evidence that
  is not kept in the checkout (approved RUES generations, operator supply-chain
  receipts, official workbooks); each names what it needs.

There are no known machine-specific failures. Treat any failure, error, retained-data
skip or new skip reason as a finding. Pegasus's umask is `0002`, so a test that
depends on a file's mode must set it rather than inherit it.

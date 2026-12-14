"""Launch the local Traza API, analyst web console, and Colombian public-data demo.

Usage:
    uv run python scripts/run_local_demo.py
    uv run python scripts/run_local_demo.py --catalog full --web-port 3000 --api-port 8000

Runs entirely on loopback (127.0.0.1) using the repository's real checked-in
Colombian public-data artifacts (DIVIPOLA geography, DANE department market
profiles, Datos Abiertos / ICDE catalog metadata, ontology coverage, Geo
Analytics review catalog, and recorded SECOP II fixture tables). No Docker,
Kubernetes cluster, external credentials, or mocked services are required.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from cpdi_app_state import SQLiteApplicationState
from cpdi_contracts import (
    CreateApiClientRequest,
    MutationContext,
    ReadContext,
    RunContext,
    canonical_json_dumps,
)
from cpdi_geography import load_divipola_reference
from cpdi_lakehouse import (
    DuckLakeRuntime,
    RetainedTableJournal,
    RetainedTableStore,
    TableBuilder,
    TableBuildPlan,
    TableBuildRuntime,
    TableStager,
    build_manifest,
    servable,
    window_ids,
    window_of,
    write_manifest,
)
from cpdi_source_socrata import (
    SECOP_TABLES,
    SocrataSource,
    bind_table_schema,
    table_header,
    table_scope,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from ops.runtime.promote_dane_profile import promote as promote_dane_profile  # noqa: E402

DATA_ROOT = REPOSITORY_ROOT / "releases" / "native_stack_r1" / "data"
SECOP_FIXTURES_ROOT = REPOSITORY_ROOT / "fixtures" / "sources" / "socrata" / "secop"
WEB_ROOT = REPOSITORY_ROOT / "apps" / "web"
LOCAL_WEB_BUILD_API_ORIGIN = "https://api.cpdi.test"


class _Clock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


class _Ids:
    def new_uuid(self) -> str:
        return str(uuid.uuid4())


def _write_private_secret(path: Path, payload: bytes) -> None:
    if path.exists():
        path.chmod(0o600)
        return
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _parse_window_year(raw: str | None) -> int | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if len(text) >= 4 and text[:4].isdigit():
        return int(text[:4])
    try:
        return int(float(text))
    except ValueError:
        return None


def _parse_iso_time(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _count_fixture_windows(
    definition: Any, csv_path: Path, current_year: int
) -> tuple[dict[str, int], str]:
    counts = dict.fromkeys(window_ids(definition.windows, current_year), 0)
    digest = hashlib.sha256()
    with csv_path.open("rb") as raw_handle:
        for chunk in iter(lambda: raw_handle.read(1 << 20), b""):
            digest.update(chunk)
    with csv_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        window_field = definition.windows.field if definition.windows else None
        for item in reader:
            year = _parse_window_year(item.get(window_field)) if window_field else None
            counts[window_of(definition.windows, year, current_year)] += 1
    return counts, digest.hexdigest()


def build_secop_fixture_tables(tables_root: Path) -> dict[str, dict[str, Any]]:
    """Build versioned retained-table revisions from the 6 recorded SECOP II fixtures."""
    tables_root.mkdir(parents=True, exist_ok=True)
    divipola = load_divipola_reference(REPOSITORY_ROOT)
    store = RetainedTableStore(tables_root)
    summary: dict[str, dict[str, Any]] = {}
    built_at = datetime.now(UTC)

    with RetainedTableJournal(tables_root).locked() as journal:
        for definition in SECOP_TABLES:
            current = store.current(definition.table_id)
            if current is not None and servable(current, definition, divipola):
                summary[definition.table_id] = {
                    "revision_id": current.revision_id,
                    "rows": current.quality.rows,
                    "reused": True,
                }
                continue

            fixture_dir = SECOP_FIXTURES_ROOT / definition.table_id
            metadata_payload = json.loads((fixture_dir / "metadata.json").read_text("utf-8"))
            csv_path = fixture_dir / "rows.csv"
            binding = bind_table_schema(definition, metadata_payload)
            header = table_header(definition)
            counts, csv_sha256 = _count_fixture_windows(definition, csv_path, built_at.year)

            admission = journal.admit(definition.table_id, definition.definition_sha256)
            staging = store.staging_dir() / admission.run_id
            staging.mkdir(parents=True, exist_ok=True)
            work = staging / "revision"
            try:
                with tempfile.TemporaryDirectory(dir=staging) as scratch_dir:
                    scratch = Path(scratch_dir)
                    runtime = TableBuildRuntime(scratch / "duckdb", memory_limit_mb=256, threads=1)
                    stager = TableStager(runtime, scratch / "parts", header)
                    stager.add_csv(csv_path)
                    plan = TableBuildPlan(
                        definition=definition,
                        header=header,
                        parts=tuple(stager.parts),
                        source_windows=counts,
                        current_year=built_at.year,
                        divipola=divipola,
                        work=work,
                    )
                    result = TableBuilder(runtime, plan).build()
                source = definition.source
                if not isinstance(source, SocrataSource):
                    raise RuntimeError(f"Unexpected non-Socrata source for {definition.table_id}")
                manifest = build_manifest(
                    definition,
                    result,
                    source={
                        "kind": "socrata",
                        "dataset_id": source.dataset_id,
                        "host": source.host,
                        "title": source.title,
                        "publisher": source.publisher,
                        "licence": source.licence,
                        "licence_id": source.licence_id,
                        "landing_page": source.landing_page,
                        "rows_updated_at": binding.rows_updated_at,
                        "view_last_modified": binding.view_last_modified,
                        "truth_last_modified": "local-recorded-fixture",
                        "schema_sha256": binding.schema_sha256,
                        "unclassified_fields": list(binding.unclassified),
                    },
                    acquisition={
                        "mode": "full",
                        "scope": table_scope(definition),
                        "updated_since": None,
                        "pages": 1,
                        "rows_fetched": result.fetched_rows,
                        "page_receipts_sha256": csv_sha256,
                        "high_water_mark": _parse_iso_time(result.high_water_mark),
                        "last_full_at": built_at,
                        "retrieved_from": built_at,
                        "retrieved_to": built_at,
                        "attempts": 1,
                    },
                    divipola=divipola,
                    previous_revision_id=None,
                    built_at=built_at,
                )
                write_manifest(manifest, work)
                prepared = journal.prepare(admission, manifest, work)
                store.publish(manifest, work, on_published=lambda p=prepared: journal.published(p))
                summary[definition.table_id] = {
                    "revision_id": manifest.revision_id,
                    "rows": manifest.quality.rows,
                    "reused": False,
                }
            finally:
                shutil.rmtree(staging, ignore_errors=True)
    return summary


def ensure_viewer_token(app_db_path: Path, pepper_file: Path, token_path: Path) -> str:
    """Ensure a least-privilege viewer-only bearer token exists for the local web BFF."""
    state = SQLiteApplicationState(
        app_db_path,
        clock=_Clock(),
        id_factory=_Ids(),
        pepper_file=pepper_file,
        production=False,
    )
    if token_path.is_file():
        existing = token_path.read_text(encoding="utf-8").strip()
        try:
            with state.read(ReadContext(trace_id="local-demo-viewer-check")) as session:
                session.principals.resolve_bearer(SecretStr(existing))
            return existing
        except Exception:
            token_path.unlink(missing_ok=True)

    context = MutationContext(
        trace_id="local-demo-viewer-bootstrap",
        principal_id="bootstrap-admin",
        tenant_id="cpdi-default",
        purpose_code="local_demo_public_reader",
        idempotency_key=f"local-demo-viewer-{uuid.uuid4()}",
    )
    with state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="cpdi-default",
                display_name="Traza local demo public reader",
                roles=["viewer"],
            ),
            context,
        )
        token = issued.bearer_token.get_secret_value()
    _write_private_secret(token_path, (token + "\n").encode("utf-8"))
    return token


def prepare_provisioner(workspace: Path) -> None:
    """Opt-in local operator. Never use this credential for the public web gateway."""
    path = workspace / "secrets" / "organization-provisioner"
    state = SQLiteApplicationState(
        workspace / "state" / "app.sqlite",
        clock=_Clock(),
        id_factory=_Ids(),
        pepper_file=workspace / "secrets" / "pepper",
        production=False,
    )
    if path.exists():
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
            raise RuntimeError("Invalid provisioner file permissions")
        with state.read(ReadContext(trace_id="local-provisioner-check")) as session:
            current = session.principals.resolve_bearer(SecretStr(path.read_text().strip()))
        if current.roles != ["organization_provisioner"] or current.tenant_id != "cpdi-default":
            raise RuntimeError("Invalid local provisioner")
        return
    context = MutationContext(
        trace_id="local-provisioner",
        principal_id="bootstrap-admin",
        tenant_id="cpdi-default",
        purpose_code="local_workspace_setup",
        idempotency_key=f"provisioner-{uuid.uuid4()}",
    )
    with state.write(context) as session:
        issued = session.principals.create_api_client(
            CreateApiClientRequest(
                tenant_id="cpdi-default",
                display_name="Traza local organization setup",
                roles=["organization_provisioner"],
                expires_at=datetime.now(UTC) + timedelta(days=7),
            ),
            context,
        )
        _write_private_secret(path, issued.bearer_token.get_secret_value().encode())


def ensure_ducklake_initialized(workspace: Path) -> None:
    """Initialize the local DuckLake SQLite catalog so LakeReadContributor is ready."""
    state = workspace / "state"
    work = workspace / "work"
    state.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    lake = DuckLakeRuntime(
        state / "ducklake_catalog.sqlite",
        work / "lake-data",
        table_contracts=(),
        approved_views=(),
        clock=_Clock(),
        id_factory=_Ids(),
        migrations_dir=REPOSITORY_ROOT / "migrations" / "ducklake",
        memory_limit_mb=256,
        threads=1,
        temporary_directory=work / "query-temp",
    )
    lake.initialize(
        RunContext(
            trace_id="local-demo-ducklake-init",
            pipeline_run_id="local-demo-ducklake-init",
            package_id="P22",
            idempotency_key="local-demo-ducklake-init-v1",
            requested_by="local-demo",
        )
    )


def ensure_dane_activation(workspace: Path, *, release_id: str) -> Path:
    """Promote the tracked DANE Market Profile via hash-verified activation."""
    state = workspace / "state"
    state.mkdir(parents=True, exist_ok=True)
    base_manifest = state / "base-activation.json"
    activation_path = state / "release-activation.json"
    base_manifest.write_text(
        canonical_json_dumps({"schema_version": "1.0", "release_id": release_id, "domains": {}}),
        encoding="utf-8",
    )
    promote_dane_profile(
        existing_manifest=base_manifest,
        evidence_path=DATA_ROOT / "dane-market-profile-evidence.json",
        profile_path=DATA_ROOT / "dane-decision-backbone-2026-09-04.json.gz",
        geography_reference=DATA_ROOT / "geography" / "divipola-observed-2024-12-30.json",
        output=activation_path,
        release_id=release_id,
    )
    base_manifest.unlink(missing_ok=True)
    return activation_path


def build_api_env(
    workspace: Path,
    *,
    api_port: int,
    web_port: int,
    catalog_mode: str,
) -> dict[str, str]:
    """Build the environment dictionary for the local FastAPI process."""
    state = workspace / "state"
    work = workspace / "work"
    cache = workspace / "cache"
    secrets_dir = workspace / "secrets"
    for directory in (state, work, cache, work / "query-temp", work / "object-store"):
        directory.mkdir(parents=True, exist_ok=True)
    secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    secrets_dir.chmod(0o700)

    callback_file = secrets_dir / "callback"
    pepper_file = secrets_dir / "pepper"
    entity_key_file = secrets_dir / "entity-key"
    for path in (callback_file, pepper_file, entity_key_file):
        _write_private_secret(path, secrets.token_hex(32).encode("ascii"))

    release_id = "traza-local-demo"
    ensure_ducklake_initialized(workspace)
    activation_path = ensure_dane_activation(workspace, release_id=release_id)

    env = dict(os.environ)
    env.update(
        {
            "CPDI_ENVIRONMENT": "development",
            "CPDI_RELEASE_ID": release_id,
            "CPDI_API_ACTIVATION_FILE": str(activation_path),
            "CPDI_STATE_DIR": str(state),
            "CPDI_WORK_DIR": str(work),
            "CPDI_CACHE_DIR": str(cache),
            "CPDI_LOG_LEVEL": "INFO",
            "LITESTREAM_ENABLED": "false",
            "CPDI_LITESTREAM_REQUIRED": "false",
            "CPDI_RUN_PRODUCTION_PREFLIGHT": "false",
            "EDGE_MODE": "direct",
            "TRUSTED_PROXY_CIDRS": "127.0.0.1/32,::1/128",
            "PUBLIC_BASE_URL": f"http://127.0.0.1:{web_port}",
            "CORS_ALLOWED_ORIGINS": (f"http://127.0.0.1:{web_port},http://localhost:{web_port}"),
            "API_BIND_HOST": "127.0.0.1",
            "API_BIND_PORT": str(api_port),
            "API_MAX_REQUEST_BYTES": "5000000",
            "API_MAX_CONCURRENT_REQUESTS": "16",
            "CATALOG_DB_PATH": str(state / "catalog.sqlite"),
            "APP_DB_PATH": str(state / "app.sqlite"),
            "DUCKLAKE_CATALOG_PATH": str(state / "ducklake_catalog.sqlite"),
            "QUERY_TEMPORARY_DIRECTORY": str(work / "query-temp"),
            "QUERY_APPROVED_SCHEMAS": "gold,report",
            "QUERY_DEFAULT_MAX_ROWS": "250",
            "QUERY_HARD_MAX_ROWS": "1000",
            "QUERY_MAX_RESULT_BYTES": "2000000",
            "QUERY_TIMEOUT_SECONDS": "15",
            "QUERY_MAX_THREADS": "1",
            "QUERY_MEMORY_LIMIT_MB": "512",
            "INTERNAL_CALLBACK_SECRET_FILE": str(callback_file),
            "APP_TOKEN_PEPPER_FILE": str(pepper_file),
            "ENTITY_IDENTIFIER_KEY_FILE": str(entity_key_file),
            "CPDI_BOOTSTRAP_API_TOKEN_FILE": str(state / "bootstrap-api-token"),
            "CPDI_OBJECT_STORE": "local",
            "OBJECT_STORE_LOCAL_ROOT": str(work / "object-store"),
            "CPDI_DOCUMENT_STORE_LOCAL_ROOT": str(work / "tenant-documents"),
            "CPDI_RETAINED_TABLES_ROOT": str(work / "tables"),
            "CPDI_RELEASE_PORTFOLIO_PATH": str(DATA_ROOT / "priority-source-portfolio.json"),
            "CPDI_GEOGRAPHY_REFERENCE_PATH": str(DATA_ROOT / "geography"),
            "CPDI_DANE_MARKET_PROFILE_PATH": str(
                DATA_ROOT / "dane-decision-backbone-2026-09-04.json.gz"
            ),
            "CPDI_MATERIALIZED_REGISTRY_PATH": str(
                DATA_ROOT / "materialized-socrata-registry.json"
            ),
            "CPDI_DECISION_READS_ENABLED": "true",
            "CPDI_BUYER_DISCOVERY_ENABLED": "true",
            "CPDI_ORGANIZATION_READS_ENABLED": "true",
            "CPDI_ONTOLOGY_COVERAGE_ENABLED": "true",
            "CPDI_ENTITY_GOLD_READY": "false",
            "AGENT_ENABLED": "false",
            "PYTHONUNBUFFERED": "1",
        }
    )
    if catalog_mode == "full":
        env["CPDI_SOCRATA_PUBLIC_METADATA_MANIFEST_PATH"] = str(
            DATA_ROOT / "socrata-public-metadata-manifest.json"
        )
        env["CPDI_EXTERNAL_METADATA_MANIFEST_PATH"] = str(
            DATA_ROOT / "external-metadata-manifest.json"
        )
    else:
        env.pop("CPDI_SOCRATA_PUBLIC_METADATA_MANIFEST_PATH", None)
        env.pop("CPDI_EXTERNAL_METADATA_MANIFEST_PATH", None)
    return env


def ensure_web_bundle(*, rebuild: bool, no_web_build: bool) -> bool:
    """Return True when apps/web/dist/index.html is ready to serve."""
    dist_index = WEB_ROOT / "dist" / "index.html"
    if dist_index.is_file() and not rebuild:
        return True
    if no_web_build:
        return dist_index.is_file()
    if not (WEB_ROOT / "node_modules").is_dir():
        print(
            "Web dependencies are not installed yet. Run `npm --prefix apps/web ci` "
            "to build the React UI (continuing with the BFF gateways only).",
            file=sys.stderr,
        )
        return False
    build_env = dict(os.environ)
    build_env["NEXT_PUBLIC_CPDI_API_BASE_URL"] = LOCAL_WEB_BUILD_API_ORIGIN
    build_env["NEXT_PUBLIC_CPDI_RELEASE_ID"] = "traza-local-demo"
    print("Building Traza analyst web UI...", flush=True)
    subprocess.run(
        ["npm", "--prefix", str(WEB_ROOT), "run", "build"],
        cwd=REPOSITORY_ROOT,
        env=build_env,
        check=True,
    )
    return dist_index.is_file()


def _wait_for_http(
    url: str,
    process: subprocess.Popen[bytes],
    *,
    timeout_seconds: float,
    label: str,
    log_path: Path,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_status: int | None = None
    last_body = ""
    with httpx.Client(timeout=5.0, follow_redirects=False, trust_env=False) as client:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(
                    f"{label} exited early with code {process.returncode}; inspect {log_path}"
                )
            try:
                response = client.get(url)
                if response.status_code == 200:
                    return
                last_status = response.status_code
                last_body = response.text[:300]
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
    raise TimeoutError(
        f"Timed out waiting for {label} at {url} "
        f"(last_status={last_status}, body={last_body!r}); inspect {log_path}"
    )


def _terminate_process(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workspace",
        type=Path,
        default=REPOSITORY_ROOT / "artifacts" / "local-demo",
        help="Local state/work directory (default: artifacts/local-demo).",
    )
    parser.add_argument(
        "--api-port",
        type=int,
        default=8000,
        help="Loopback port for the FastAPI server (default: 8000).",
    )
    parser.add_argument(
        "--web-port",
        type=int,
        default=3000,
        help="Loopback port for the Node web/BFF server (default: 3000).",
    )
    parser.add_argument(
        "--catalog",
        choices=("materialized", "full"),
        default="materialized",
        help=(
            "Catalog seeding mode: 'materialized' (213 curated Socrata datasets, fast startup) "
            "or 'full' (all 8,390 Socrata + 13,730 ICDE/external records)."
        ),
    )
    parser.add_argument(
        "--with-provisioner",
        action="store_true",
        help="Prepare a separate seven-day organization setup operator for local onboarding.",
    )
    parser.add_argument(
        "--with-company-directory",
        action="store_true",
        help="Prepare the reviewed Supersociedades directory if missing or stale before launch.",
    )
    parser.add_argument(
        "--skip-secop-fixtures",
        action="store_true",
        help="Skip building the 6 recorded SECOP II retained-table fixture revisions.",
    )
    parser.add_argument(
        "--rebuild-web",
        action="store_true",
        help="Force rebuilding apps/web/dist before starting.",
    )
    parser.add_argument(
        "--no-web-build",
        action="store_true",
        help="Never invoke npm build (serve existing apps/web/dist or BFF gateways only).",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Remove and recreate the local demo workspace before starting.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    workspace = args.workspace.resolve()
    if args.reset and workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True, exist_ok=True)

    directory_root = workspace / "state" / "company-directory"
    if args.with_company_directory:
        from ops.runtime.company_directory import CompanyDirectory

        directory = CompanyDirectory(directory_root)
        snapshot = directory.store.snapshot() if directory.store.path.is_file() else None
        age = (
            (datetime.now(UTC) - datetime.fromisoformat(snapshot["observed_at"])).total_seconds()
            if snapshot
            else None
        )
        if age is None or not 0 <= age <= 7 * 86400:
            print("Refreshing the Supersociedades company directory...", flush=True)
            result = asyncio.run(directory.refresh())
            print(f"Companies prepared: {result['candidate_count']}", flush=True)
        else:
            print("Reusing the current Supersociedades company directory.", flush=True)
    elif not (directory_root / "directory.sqlite").is_file():
        print("Supplier directory absent. Use --with-company-directory to prepare it.", flush=True)

    secop_summary: dict[str, dict[str, Any]] = {}
    if not args.skip_secop_fixtures:
        print("Preparing 6 SECOP II retained-table fixtures...", flush=True)
        secop_summary = build_secop_fixture_tables(workspace / "work" / "tables")

    web_built = ensure_web_bundle(rebuild=args.rebuild_web, no_web_build=args.no_web_build)

    api_env = build_api_env(
        workspace,
        api_port=args.api_port,
        web_port=args.web_port,
        catalog_mode=args.catalog,
    )
    logs_dir = workspace / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    api_log_path = logs_dir / "api.log"
    web_log_path = logs_dir / "web.log"

    api_proc: subprocess.Popen[bytes] | None = None
    web_proc: subprocess.Popen[bytes] | None = None
    stop_requested = False

    def _handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        with api_log_path.open("wb") as api_log, web_log_path.open("wb") as web_log:
            print(f"Starting Traza API on http://127.0.0.1:{args.api_port} ...", flush=True)
            api_proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "ops.runtime.api_entrypoint:app",
                    "--no-access-log",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(args.api_port),
                ],
                cwd=REPOSITORY_ROOT,
                env=api_env,
                stdout=api_log,
                stderr=api_log,
            )
            startup_timeout = 240.0 if args.catalog == "full" else 90.0
            _wait_for_http(
                f"http://127.0.0.1:{args.api_port}/health/ready",
                api_proc,
                timeout_seconds=startup_timeout,
                label="Traza API",
                log_path=api_log_path,
            )

            viewer_token = ensure_viewer_token(
                workspace / "state" / "app.sqlite",
                workspace / "secrets" / "pepper",
                workspace / "secrets" / "public-reader-token",
            )

            if args.with_provisioner:
                prepare_provisioner(workspace)
            web_env = dict(os.environ)
            web_env.update(
                {
                    "PORT": str(args.web_port),
                    "TRAZA_LOOPBACK_ONLY": "true",
                    "CPDI_UPSTREAM_API_BASE_URL": f"http://127.0.0.1:{args.api_port}",
                    "CPDI_ALLOW_LOCAL_HTTP_UPSTREAM": "true",
                    "CPDI_PUBLIC_READ_BEARER": viewer_token,
                }
            )
            print(f"Starting Traza Web/BFF on http://127.0.0.1:{args.web_port} ...", flush=True)
            web_proc = subprocess.Popen(
                ["node", str(WEB_ROOT / "server.mjs")],
                cwd=REPOSITORY_ROOT,
                env=web_env,
                stdout=web_log,
                stderr=web_log,
            )
            _wait_for_http(
                f"http://127.0.0.1:{args.web_port}/healthz",
                web_proc,
                timeout_seconds=30.0,
                label="Traza Web/BFF",
                log_path=web_log_path,
            )
            _wait_for_http(
                f"http://127.0.0.1:{args.web_port}/api/cpdi-public?path=%2Fhealth%2Fready",
                web_proc,
                timeout_seconds=30.0,
                label="Traza BFF->API proxy",
                log_path=web_log_path,
            )

            base_url = f"http://127.0.0.1:{args.web_port}"
            print("\nTRAZA_LOCAL_DEMO_READY", flush=True)
            print(f"  Web console : {base_url}/", flush=True)
            print(f"  Territory   : {base_url}/markets", flush=True)
            print(f"  Sources     : {base_url}/sources", flush=True)
            print(f"  Buyers      : {base_url}/customers", flush=True)
            print(f"  Geo catalog : {base_url}/geo?tab=review", flush=True)
            print(f"  API health  : http://127.0.0.1:{args.api_port}/health/ready", flush=True)
            print(f"  Catalog mode: {args.catalog}", flush=True)
            print(f"  Web bundle  : {'built' if web_built else 'gateway-only'}", flush=True)
            if secop_summary:
                total_rows = sum(item["rows"] for item in secop_summary.values())
                print(
                    f"  SECOP tables: {len(secop_summary)} tables ({total_rows} fixture rows) "
                    f"at {workspace / 'work' / 'tables'}",
                    flush=True,
                )
            print(
                f"  Analyst key : {workspace / 'state' / 'bootstrap-api-token'} "
                "(optional, for private /cases workspace)",
                flush=True,
            )
            print(f"  Logs        : {logs_dir}", flush=True)
            print("Press Ctrl+C to stop.\n", flush=True)

            while not stop_requested:
                if api_proc.poll() is not None:
                    print(
                        f"Traza API exited with code {api_proc.returncode}; see {api_log_path}",
                        file=sys.stderr,
                    )
                    return 1
                if web_proc.poll() is not None:
                    print(
                        f"Traza Web/BFF exited with code {web_proc.returncode}; see {web_log_path}",
                        file=sys.stderr,
                    )
                    return 1
                time.sleep(0.25)
            return 0
    finally:
        _terminate_process(web_proc)
        _terminate_process(api_proc)


if __name__ == "__main__":
    raise SystemExit(main())

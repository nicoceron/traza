"""Static acceptance for the two-node K3s pilot."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
KUBERNETES = ROOT / "ops" / "kubernetes"


def _documents(name: str) -> list[dict[str, Any]]:
    return [
        item
        for item in yaml.safe_load_all((KUBERNETES / name).read_text(encoding="utf-8"))
        if isinstance(item, dict)
    ]


def _deployments() -> list[dict[str, Any]]:
    return [
        item
        for name in ("api.yaml", "dagster.yaml")
        for item in _documents(name)
        if item["kind"] == "Deployment"
    ]


def test_static_local_volume_is_retained_and_bound_to_pegasus() -> None:
    documents = _documents("storage.yaml")
    pv = next(item for item in documents if item["kind"] == "PersistentVolume")
    pvc = next(item for item in documents if item["kind"] == "PersistentVolumeClaim")

    assert pv["spec"]["local"]["path"] == "/srv/cpdi"
    assert pv["spec"]["persistentVolumeReclaimPolicy"] == "Retain"
    assert pv["spec"]["accessModes"] == ["ReadWriteOnce"]
    expression = pv["spec"]["nodeAffinity"]["required"]["nodeSelectorTerms"][0]["matchExpressions"][
        0
    ]
    assert expression == {
        "key": "kubernetes.io/hostname",
        "operator": "In",
        "values": ["pegasus"],
    }
    assert pvc["spec"]["volumeName"] == pv["metadata"]["name"]
    assert pvc["spec"]["resources"]["requests"]["storage"] == "300Gi"


def test_node_bootstrap_is_one_shot_narrow_and_pinned_to_pegasus() -> None:
    job = _documents("node-bootstrap.yaml")[0]
    assert job["kind"] == "Job"
    assert job["metadata"]["namespace"] == "kube-system"
    assert job["spec"]["ttlSecondsAfterFinished"] == 300
    pod = job["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["nodeSelector"] == {"kubernetes.io/hostname": "pegasus"}
    assert pod["restartPolicy"] == "Never"
    container = pod["containers"][0]
    assert "@sha256:" in container["image"]
    assert container["securityContext"]["allowPrivilegeEscalation"] is False
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    host_path = pod["volumes"][0]["hostPath"]
    assert host_path == {"path": "/srv", "type": "DirectoryOrCreate"}


def test_image_import_is_one_shot_local_and_has_no_credentials() -> None:
    job = _documents("image-import.yaml")[0]
    assert job["kind"] == "Job"
    assert job["metadata"]["namespace"] == "kube-system"
    assert job["spec"]["ttlSecondsAfterFinished"] == 300
    pod = job["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["nodeSelector"] == {"kubernetes.io/hostname": "pegasus"}
    container = pod["containers"][0]
    assert container["securityContext"]["capabilities"] == {
        "drop": ["ALL"],
        "add": ["DAC_OVERRIDE"],
    }
    host_paths = {item["name"]: item["hostPath"] for item in pod["volumes"]}
    assert host_paths["transfer"]["path"].startswith("/home/ceron/cpdi-image-transfer/")
    assert host_paths["containerd-socket"] == {
        "path": "/run/k3s/containerd/containerd.sock",
        "type": "Socket",
    }
    assert host_paths["host-ctr"] == {
        "path": "/var/lib/rancher/k3s/data/current/bin/k3s",
        "type": "File",
    }
    source = (KUBERNETES / "image-import.yaml").read_text(encoding="utf-8")
    assert "images import /transfer/api.image.tar.gz" in source
    assert "images import /transfer/dagster.image.tar.gz" in source
    assert "kind: Secret" not in source
    importer = (KUBERNETES / "import-release-images.sh").read_text(encoding="utf-8")
    assert "rsync -a --partial --inplace" in importer
    assert "KUBERNETES_IMAGE_REMOTE_CHECKSUM_MISMATCH" in importer
    assert "CPDI_PEGASUS_SSH_TARGET:-pegasus" in importer
    assert "kubectl get node pegasus" not in importer
    assert "gh auth token" not in importer
    assert "gho_" not in importer

    web_job = _documents("image-import-web.yaml")[0]
    web_pod = web_job["spec"]["template"]["spec"]
    assert web_pod["nodeSelector"] == {"kubernetes.io/hostname": "thinker"}
    assert web_pod["automountServiceAccountToken"] is False
    web_source = (KUBERNETES / "image-import-web.yaml").read_text(encoding="utf-8")
    assert "images import /transfer/web.image.tar.gz" in web_source
    assert "kind: Secret" not in web_source
    assert "CPDI_THINKER_SSH_TARGET:-thinker" in importer


def test_every_stateful_process_is_recreated_on_the_large_storage_node() -> None:
    deployments = _deployments()
    assert {item["metadata"]["name"] for item in deployments} == {
        "cpdi-api",
        "dagster-code",
        "dagster-web",
        "dagster-daemon",
    }
    for deployment in deployments:
        assert deployment["spec"]["strategy"] == {"type": "Recreate"}
        pod = deployment["spec"]["template"]["spec"]
        expression = pod["affinity"]["nodeAffinity"][
            "requiredDuringSchedulingIgnoredDuringExecution"
        ]["nodeSelectorTerms"][0]["matchExpressions"][0]
        assert expression == {
            "key": "cpdi.platform/storage",
            "operator": "In",
            "values": ["large"],
        }
        assert pod["automountServiceAccountToken"] is False
        assert pod["securityContext"]["runAsUser"] == 10001
        assert pod["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}
        for container in pod["containers"]:
            security = container["securityContext"]
            assert security["allowPrivilegeEscalation"] is False
            assert security["readOnlyRootFilesystem"] is True
            assert security["capabilities"]["drop"] == ["ALL"]
            secret_mounts = [
                item for item in container["volumeMounts"] if item["name"] == "runtime-secrets"
            ]
            assert {(item["mountPath"], item["subPath"]) for item in secret_mounts} == {
                ("/run/secrets/internal_callback_secret", "internal_callback_secret"),
                ("/run/secrets/app_token_pepper", "app_token_pepper"),
            }
            assert container["imagePullPolicy"] == "Never"
        tmp = next(item for item in pod["volumes"] if item["name"] == "tmp")
        assert tmp["emptyDir"]["medium"] == "Memory"


def test_entity_identifier_key_is_stable_and_shared_only_with_graph_readers_and_writers() -> None:
    by_name = {item["metadata"]["name"]: item for item in _deployments()}
    for name in ("cpdi-api", "dagster-code"):
        pod = by_name[name]["spec"]["template"]["spec"]
        container = pod["containers"][0]
        assert {
            item["name"]: item["value"]
            for item in container["env"]
            if item["name"] == "CPDI_ENTITY_IDENTIFIER_KEY_INPUT_FILE"
        } == {"CPDI_ENTITY_IDENTIFIER_KEY_INPUT_FILE": "/run/secrets/entity_identifier_key"}
        assert {
            (item["name"], item["mountPath"], item.get("subPath"))
            for item in container["volumeMounts"]
            if item["name"] == "entity-secrets"
        } == {("entity-secrets", "/run/secrets/entity_identifier_key", "entity_identifier_key")}
        volume = next(item for item in pod["volumes"] if item["name"] == "entity-secrets")
        assert volume["secret"] == {
            "secretName": "cpdi-entity-secrets",
            "defaultMode": 0o440,
        }

    for name in ("dagster-web", "dagster-daemon"):
        pod = by_name[name]["spec"]["template"]["spec"]
        rendered = yaml.safe_dump(pod)
        assert "CPDI_ENTITY_IDENTIFIER_KEY" not in rendered
        assert "cpdi-entity-secrets" not in rendered

    bootstrap = (KUBERNETES / "bootstrap.sh").read_text(encoding="utf-8")
    assert "if ! kubectl" in bootstrap
    assert "get secret cpdi-entity-secrets" in bootstrap
    assert "openssl rand -hex 32" in bootstrap
    assert '--from-file="${entity_secret_dir}/entity_identifier_key"' in bootstrap
    assert "KUBERNETES_RUNTIME_SECRET_SCHEMA_INVALID" in bootstrap
    assert "KUBERNETES_ENTITY_SECRET_SCHEMA_INVALID" in bootstrap


def test_bootstrap_clears_release_bound_activation_before_static_rollout() -> None:
    bootstrap = (KUBERNETES / "bootstrap.sh").read_text(encoding="utf-8")
    remove = '-p=\'[{"op":"remove","path":"/data/CPDI_API_ACTIVATION_FILE"}]\''
    assert "get configmap cpdi-runtime" in bootstrap
    assert "activation_file=" in bootstrap
    assert remove in bootstrap
    assert bootstrap.index(remove) < bootstrap.index(
        'kubectl apply -k "${root_dir}/ops/kubernetes"'
    )


def test_dane_promotion_streams_and_executes_its_live_verifier() -> None:
    promotion = (KUBERNETES / "promote-dane-market-profile.sh").read_text(encoding="utf-8")

    assert 'exec -i deployment/cpdi-api -c api -- python - "${release_id}"' in promotion
    assert "DANE_PROFILE_COVERAGE_INVALID" in promotion
    assert "DANE_PROFILE_HEALTH_INVALID" in promotion


def test_company_counterparty_job_is_bounded_suspended_and_data_local() -> None:
    job = _documents("company-counterparty-job.yaml")[0]
    assert job["kind"] == "Job"
    assert job["metadata"]["name"] == "company-counterparty-run"
    assert "generateName" not in job["metadata"]
    assert job["metadata"]["namespace"] == "cpdi"
    assert job["spec"]["suspend"] is True
    assert job["spec"]["parallelism"] == 1
    assert job["spec"]["completions"] == 1
    assert job["spec"]["backoffLimit"] == 0
    assert job["spec"]["activeDeadlineSeconds"] == 1800

    pod = job["spec"]["template"]["spec"]
    assert pod["restartPolicy"] == "Never"
    assert pod["automountServiceAccountToken"] is False
    expressions = pod["affinity"]["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"][
        "nodeSelectorTerms"
    ][0]["matchExpressions"]
    assert {item["key"]: item["values"] for item in expressions} == {
        "cpdi.platform/role": ["data"],
        "cpdi.platform/storage": ["large"],
    }

    container = pod["containers"][0]
    assert container["resources"]["limits"] == {
        "cpu": "500m",
        "memory": "1536Mi",
        "ephemeral-storage": "1Gi",
    }
    assert container["imagePullPolicy"] == "Never"
    script = container["args"][-1]
    assert "--max-rows 5000" in script
    assert "--max-bytes 25000000" in script
    assert "--refresh-catalog" in script
    assert 'exec "$@"' in script

    volumes = {item["name"]: item for item in pod["volumes"]}
    assert volumes["data"]["persistentVolumeClaim"]["claimName"] == "cpdi-data"
    assert volumes["company-counterparty-request-secret"]["secret"]["secretName"] == (
        "company-counterparty-request-secret"
    )
    assert volumes["company-counterparty-request-secret"]["secret"]["items"] == [
        {"key": "company_nit", "path": "company_nit"}
    ]
    assert volumes["entity-secrets"]["secret"]["secretName"] == "cpdi-entity-secrets"
    assert volumes["tmp"]["emptyDir"] == {"medium": "Memory", "sizeLimit": "128Mi"}
    assert "company_nit" not in yaml.safe_dump(container["env"])


def test_pilot_limits_are_explicit_and_keep_job_concurrency_at_one() -> None:
    by_name = {item["metadata"]["name"]: item for item in _deployments()}
    expected_memory = {
        "cpdi-api": "2Gi",
        "dagster-code": "3Gi",
        "dagster-web": "512Mi",
        "dagster-daemon": "1Gi",
    }
    for name, memory in expected_memory.items():
        container = by_name[name]["spec"]["template"]["spec"]["containers"][0]
        assert container["resources"]["limits"]["memory"] == memory

    job = _documents("company-counterparty-job.yaml")[0]
    job_limits = job["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]
    # Limits are ceilings, not reservations. Their aggregate is overcommitted;
    # this static test does not establish simultaneous peak-load memory safety.
    assert job_limits["cpu"] == "500m"
    assert job_limits["memory"] == "1536Mi"

    config = next(item for item in _documents("config.yaml") if item["kind"] == "ConfigMap")
    assert config["data"]["DAGSTER_MAX_CONCURRENT_RUNS"] == "1"
    assert config["data"]["QUERY_MAX_THREADS"] == "1"
    assert config["data"]["QUERY_MEMORY_LIMIT_MB"] == "512"
    assert config["data"]["LITESTREAM_ENABLED"] == "false"
    assert config["data"]["AGENT_ENABLED"] == "false"
    assert config["data"]["CPDI_EXTERNAL_METADATA_MANIFEST_PATH"] == (
        "/app/releases/native_stack_r1/data/external-metadata-manifest.json"
    )
    assert config["data"]["CPDI_SOCRATA_PUBLIC_METADATA_MANIFEST_PATH"] == (
        "/app/releases/native_stack_r1/data/socrata-public-metadata-manifest.json"
    )

    api = by_name["cpdi-api"]["spec"]["template"]["spec"]["containers"][0]
    assert api["resources"]["requests"]["memory"] == "512Mi"
    assert api["resources"]["limits"]["cpu"] == "750m"
    assert api["startupProbe"]["failureThreshold"] == 120
    assert api["startupProbe"]["periodSeconds"] == 5
    assert api["readinessProbe"]["failureThreshold"] == 3
    assert api["livenessProbe"]["failureThreshold"] == 3


def _ingress_routes() -> dict[str, list[dict[str, str]]]:
    return {
        item["metadata"]["name"]: [
            {
                "host": rule.get("host", "*"),
                "path": path["path"],
                "service": path["backend"]["service"]["name"],
            }
            for rule in item["spec"]["rules"]
            for path in rule["http"]["paths"]
        ]
        for item in _documents("ingress.yaml")
    }


LAN_INGRESSES = ("cpdi-api", "cpdi-public-reads", "cpdi-geo-reads")
TUNNEL_HOST = "api.hyper.exposed"


def test_web_and_api_share_ingress_while_dagster_remains_cluster_private() -> None:
    routes = _ingress_routes()
    assert set(routes) == {*LAN_INGRESSES, "cpdi-public-api"}
    for name, expected in {
        "cpdi-api": {"/health": "api", "/": "web"},
        "cpdi-public-reads": {"/api/cpdi-public": "web", "/v1": "api"},
        "cpdi-geo-reads": {"/api/cpdi-geo": "web"},
    }.items():
        # cpdi.local and the direct LAN address (no host) reach the same backends.
        for host in ("cpdi.local", "*"):
            served = {
                item["path"]: item["service"] for item in routes[name] if item["host"] == host
            }
            assert served == expected, (name, host)

    services = [
        item
        for name in ("api.yaml", "web.yaml", "dagster.yaml")
        for item in _documents(name)
        if item["kind"] == "Service"
    ]
    assert all(item["spec"]["type"] == "ClusterIP" for item in services)
    assert {item["metadata"]["name"] for item in services} == {
        "api",
        "web",
        "dagster-code",
        "dagster-web",
    }


# CEN-141: per-visitor limits at the edge; the API applies its own behind them.
RATE_LIMITS = {
    "public-read-rate-limit": {"average": 120, "period": "1m", "burst": 60},
    "geo-read-rate-limit": {"average": 2400, "period": "1m", "burst": 400},
}


def _middlewares() -> dict[str, dict[str, Any]]:
    return {
        item["metadata"]["name"]: item
        for item in _documents("visitor-rate-limits.yaml")
        if item["kind"] == "Middleware"
    }


def test_public_and_map_reads_carry_a_per_visitor_edge_limit_for_every_lan_host() -> None:
    ingresses = {item["metadata"]["name"]: item for item in _documents("ingress.yaml")}
    routes = _ingress_routes()
    attached = {
        name: item["metadata"]
        .get("annotations", {})
        .get("traefik.ingress.kubernetes.io/router.middlewares")
        for name, item in ingresses.items()
    }
    assert attached == {
        "cpdi-api": None,
        "cpdi-public-reads": "cpdi-public-read-rate-limit@kubernetescrd",
        "cpdi-geo-reads": "cpdi-geo-read-rate-limit@kubernetescrd",
        "cpdi-public-api": "cpdi-tunnel-public-read-rate-limit@kubernetescrd",
    }
    # A limited prefix outranks "/" only for a host its own ingress lists, so every
    # limited ingress must list every host the unlimited one serves.
    hosts = {name: {item["host"] for item in paths} for name, paths in routes.items()}
    assert hosts["cpdi-public-reads"] == hosts["cpdi-geo-reads"] == hosts["cpdi-api"]
    limited = {item["path"] for name in LAN_INGRESSES if attached[name] for item in routes[name]}
    assert {item["path"] for item in routes["cpdi-api"]}.isdisjoint(limited)


def test_lan_limits_key_on_the_connection_and_tunnel_limits_on_cf_connecting_ip() -> None:
    middlewares = _middlewares()
    assert set(middlewares) == set(RATE_LIMITS) | {f"tunnel-{name}" for name in RATE_LIMITS}
    for name, values in RATE_LIMITS.items():
        lan = middlewares[name]["spec"]["rateLimit"]
        tunnel = middlewares[f"tunnel-{name}"]["spec"]["rateLimit"]
        assert lan == values
        assert tunnel == {**values, "sourceCriterion": {"requestHeaderName": "CF-Connecting-IP"}}
        assert middlewares[name]["metadata"]["namespace"] == "cpdi"
    readme = (KUBERNETES / "README.md").read_text(encoding="utf-8")
    for name, values in RATE_LIMITS.items():
        assert f"`{name}`" in readme and f"`tunnel-{name}`" in readme
        assert f"{values['average']} requests per minute" in readme
        assert f"burst {values['burst']}" in readme


def test_api_believes_forwarding_headers_only_from_cluster_pods_and_tunnel_connectors() -> None:
    runtime = next(item for item in _documents("config.yaml") if item["kind"] == "ConfigMap")
    assert runtime["data"]["EDGE_MODE"] == "direct"
    assert runtime["data"]["TRUSTED_PROXY_CIDRS"] == "10.42.0.0/16"
    connector = next(
        item for item in _documents("visitor-rate-limits.yaml") if item["kind"] == "Service"
    )
    name, namespace = connector["metadata"]["name"], connector["metadata"]["namespace"]
    assert runtime["data"]["TUNNEL_CONNECTOR_HOSTS"] == f"{name}.{namespace}.svc.cluster.local"
    # Headless: cluster DNS answers with the Ready connector pods themselves.
    assert connector["spec"]["clusterIP"] == "None"
    selector = connector["spec"]["selector"]
    assert selector == {"app.kubernetes.io/component": "tunnel-connector"}
    tunnel = _tunnel()
    assert selector.items() <= tunnel["spec"]["template"]["metadata"]["labels"].items()
    # The API resolves connectors on the port the cloudflared metrics listener uses.
    assert [item["targetPort"] for item in connector["spec"]["ports"]] == [2000]
    # No application pod may pose as a connector or be selected by this Service.
    for manifest in ("api.yaml", "web.yaml", "dagster.yaml", "clamd.yaml"):
        for item in _documents(manifest):
            if item["kind"] == "Deployment":
                labels = item["spec"]["template"]["metadata"]["labels"]
                assert not selector.items() <= labels.items(), item["metadata"]["name"]


def test_web_is_a_read_only_thinker_edge_with_server_only_viewer_secret() -> None:
    deployment = _documents("web.yaml")[0]
    assert deployment["metadata"]["name"] == "cpdi-web"
    pod = deployment["spec"]["template"]["spec"]
    assert pod["nodeSelector"] == {"kubernetes.io/hostname": "thinker"}
    assert pod["automountServiceAccountToken"] is False
    container = pod["containers"][0]
    assert container["imagePullPolicy"] == "Never"
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    env = {item["name"]: item for item in container["env"]}
    assert env["CPDI_UPSTREAM_API_BASE_URL"]["value"] == ("http://api.cpdi.svc.cluster.local:8000")
    assert env["CPDI_ALLOW_CLUSTER_HTTP_UPSTREAM"]["value"] == "true"
    assert env["CPDI_PUBLIC_READ_BEARER"]["valueFrom"]["secretKeyRef"] == {
        "name": "cpdi-public-reader",
        "key": "bearer",
    }


def _tunnel() -> dict[str, Any]:
    (deployment,) = _documents("cloudflared-tunnel.yaml")
    return deployment


def test_named_tunnel_connector_is_hardened_on_thinker_and_in_the_default_rollout() -> None:
    deployment = _tunnel()
    assert deployment["kind"] == "Deployment"
    assert deployment["metadata"]["namespace"] == "cpdi"
    assert deployment["spec"]["replicas"] == 1
    # The replacement connector joins the tunnel before the old one leaves.
    assert deployment["spec"]["strategy"] == {
        "type": "RollingUpdate",
        "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0},
    }
    assert deployment["spec"]["template"]["metadata"]["labels"] == {
        "app.kubernetes.io/name": "cloudflared-tunnel",
        "app.kubernetes.io/component": "tunnel-connector",
        "app.kubernetes.io/part-of": "cpdi",
    }
    assert deployment["spec"]["selector"]["matchLabels"] == {
        "app.kubernetes.io/name": "cloudflared-tunnel"
    }
    pod = deployment["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["enableServiceLinks"] is False
    assert pod["nodeSelector"] == {"kubernetes.io/hostname": "thinker"}
    # Pod Security "restricted": the image's numeric nonroot user and no host access.
    assert pod["securityContext"] == {
        "runAsNonRoot": True,
        "runAsUser": 65532,
        "runAsGroup": 65532,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    assert not {"volumes", "hostNetwork", "hostPID", "hostIPC"} & set(pod)
    (container,) = pod["containers"]
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "capabilities": {"drop": ["ALL"]},
        "readOnlyRootFilesystem": True,
        "runAsNonRoot": True,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    assert container["resources"] == {
        "requests": {"cpu": "20m", "memory": "32Mi"},
        "limits": {"cpu": "200m", "memory": "256Mi"},
    }
    # A third-party image: pinned by tag and digest, pulled by Thinker only if absent.
    assert re.fullmatch(
        r"docker\.io/cloudflare/cloudflared:\d{4}\.\d+\.\d+-amd64@sha256:[0-9a-f]{64}",
        container["image"],
    )
    assert container["imagePullPolicy"] == "IfNotPresent"
    kustomization = yaml.safe_load((KUBERNETES / "kustomization.yaml").read_text(encoding="utf-8"))
    assert "cloudflared-tunnel.yaml" in kustomization["resources"]
    assert not (KUBERNETES / "cloudflared-quick-tunnel.yaml").exists()


def test_named_tunnel_runs_from_its_token_secret_and_is_routed_by_cloudflare() -> None:
    (container,) = _tunnel()["spec"]["template"]["spec"]["containers"]
    assert container["args"] == [
        "tunnel",
        "--no-autoupdate",
        "--loglevel",
        "info",
        "--metrics",
        "0.0.0.0:2000",
        "run",
    ]
    # Hostname, origin and Host header are the tunnel's remote configuration in
    # Cloudflare, not flags that could drift from it.
    assert not {"--url", "--http-host-header", "--hostname", "--token"} & set(container["args"])
    assert container["env"] == [
        {
            "name": "TUNNEL_TOKEN",
            "valueFrom": {
                "secretKeyRef": {"name": "cloudflared-tunnel-token", "key": "token"},
            },
        }
    ]
    source = (KUBERNETES / "cloudflared-tunnel.yaml").read_text(encoding="utf-8")
    # A tunnel token is base64-encoded JSON ("eyJ..."); none is committed.
    assert "eyJ" not in source
    assert "kind: Secret" not in source
    assert container["ports"] == [{"name": "metrics", "containerPort": 2000, "protocol": "TCP"}]
    for probe in ("readinessProbe", "livenessProbe"):
        assert container[probe]["httpGet"] == {"path": "/ready", "port": "metrics"}


def test_public_hostname_serves_only_the_api_behind_the_tunnel_visitor_limit() -> None:
    public = next(
        item for item in _documents("ingress.yaml") if item["metadata"]["name"] == "cpdi-public-api"
    )
    assert public["metadata"]["namespace"] == "cpdi"
    annotation = "traefik.ingress.kubernetes.io/router.middlewares"
    assert public["metadata"]["annotations"] == {
        annotation: "cpdi-tunnel-public-read-rate-limit@kubernetescrd"
    }
    # Traefik names a CRD middleware <namespace>-<name>; this one keys on the visitor
    # address that Cloudflare's edge sets.
    middleware = _middlewares()["tunnel-public-read-rate-limit"]
    assert middleware["metadata"]["namespace"] == "cpdi"
    assert middleware["spec"]["rateLimit"]["sourceCriterion"] == {
        "requestHeaderName": "CF-Connecting-IP"
    }
    # One "/" rule: every path on the hostname reaches the API (which answers 404
    # outside /v1 and /health), none falls through to the web application, and each
    # visitor has a single bucket for the hostname.
    routes = _ingress_routes()
    assert routes["cpdi-public-api"] == [{"host": TUNNEL_HOST, "path": "/", "service": "api"}]
    (rule,) = public["spec"]["rules"]
    (path,) = rule["http"]["paths"]
    assert path["pathType"] == "Prefix"
    assert path["backend"]["service"]["port"] == {"name": "http"}
    # Cloudflare terminates HTTPS; the LAN ingresses never name the public hostname.
    assert "tls" not in public["spec"]
    for name in LAN_INGRESSES:
        assert {item["host"] for item in routes[name]} == {"cpdi.local", "*"}, name


def test_traefik_never_trusts_client_forwarded_headers() -> None:
    # The API's trusted-proxy chain (CEN-141) relies on Traefik dropping the
    # X-Forwarded-For a client sends, so no manifest or script may configure
    # forwardedHeaders.trustedIPs or forwardedHeaders.insecure.
    for path in sorted([*KUBERNETES.glob("*.yaml"), *KUBERNETES.glob("*.sh")]):
        assert "forwardedheaders" not in path.read_text(encoding="utf-8").casefold(), path.name


def test_readme_explains_how_to_run_rotate_and_check_the_tunnel() -> None:
    readme = (KUBERNETES / "README.md").read_text(encoding="utf-8")
    (container,) = _tunnel()["spec"]["template"]["spec"]["containers"]
    for fragment in (
        TUNNEL_HOST,
        "cloudflared-tunnel-token",
        container["image"].split("@", 1)[1],
        "kubectl -n cpdi rollout restart deployment/cloudflared-tunnel",
        "Rotate token",
        "1033",
        "CPDI_ENVIRONMENT=development",
    ):
        assert fragment in readme, fragment


def test_dagster_probes_do_not_spawn_slow_cli_processes() -> None:
    by_name = {item["metadata"]["name"]: item for item in _deployments()}
    code = by_name["dagster-code"]["spec"]["template"]["spec"]["containers"][0]
    for probe_name in ("startupProbe", "readinessProbe", "livenessProbe"):
        probe = code[probe_name]
        assert probe["grpc"] == {"port": 4000}
        assert "exec" not in probe

    daemon = by_name["dagster-daemon"]["spec"]["template"]["spec"]["containers"][0]
    assert "startupProbe" not in daemon
    assert "readinessProbe" not in daemon
    assert "livenessProbe" not in daemon


def test_verifier_selects_one_ipv4_address_on_dual_stack_nodes() -> None:
    verifier = (KUBERNETES / "verify.sh").read_text(encoding="utf-8")
    assert 'ipaddress.ip_address(item["address"]).version == 4' in verifier
    assert "len(addresses) != 1" in verifier


def test_verifier_enforces_data_and_edge_placement_separately() -> None:
    verifier = (KUBERNETES / "verify.sh").read_text(encoding="utf-8")
    thinker = {
        item["spec"]["template"]["metadata"]["labels"]["app.kubernetes.io/name"]
        for name in ("web.yaml", "clamd.yaml", "cloudflared-tunnel.yaml")
        for item in _documents(name)
        if item["kind"] == "Deployment"
    }
    assert thinker == {"cpdi-web", "clamd", "cloudflared-tunnel"}
    assert 'thinker_applications = {"cloudflared-tunnel", "cpdi-web", "clamd"}' in verifier
    assert 'expected_node = "thinker" if application in thinker_applications' in verifier
    assert 'else "pegasus"' in verifier
    assert "cloudflared-quick-tunnel" not in verifier
    assert "CPDI_POD_PLACEMENT_INVALID" in verifier


def test_verifier_enforces_catalog_reconciliation_invariants() -> None:
    verifier = (KUBERNETES / "verify.sh").read_text(encoding="utf-8")
    assert "CPDI_CATALOG_RECONCILIATION_PASS" in verifier
    assert "SOCRATA_ACTIVE_COUNT_MISMATCH" in verifier
    assert "EXTERNAL_ACTIVE_COUNT_MISMATCH" in verifier
    assert "SOCRATA_ACTIVE_ALIAS_OVERLAP" in verifier
    assert "SOCRATA_LEGACY_DATASETS_STILL_ACTIVE" in verifier


def test_manifest_images_are_release_scoped_and_no_secret_value_is_committed() -> None:
    rendered = "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(KUBERNETES.glob("*.yaml"))
    )
    release_images = re.findall(
        r"ghcr\.io/nicoceron/col-data-engine/(api|dagster|web):sha-([0-9a-f]{40})",
        rendered,
    )
    assert {image for image, _sha in release_images} == {"api", "dagster", "web"}
    # The documented UI-only release lane is independent. Backend/worker
    # activation must still share one exact release, never a mixed Gold reader.
    backend_shas = {sha for image, sha in release_images if image in {"api", "dagster"}}
    web_shas = {sha for image, sha in release_images if image == "web"}
    assert len(backend_shas) == len(web_shas) == 1
    runtime = next(x for x in _documents("config.yaml") if x["metadata"]["name"] == "cpdi-runtime")
    assert runtime["data"]["CPDI_RELEASE_ID"] == f"sha-{next(iter(backend_shas))}"
    importer = (KUBERNETES / "import-release-images.sh").read_text(encoding="utf-8")
    assert f"\nrelease_sha={next(iter(backend_shas))}\n" in importer
    assert f"\nweb_release_sha={next(iter(web_shas))}\n" in importer
    assert len(release_images) == 7
    assert "RELEASE_SHA" not in rendered
    assert "imagePullSecrets" not in rendered
    assert "kind: Secret" not in rendered
    assert "stringData:" not in rendered
    assert "password:" not in rendered.casefold()
    assert "gho_" not in rendered

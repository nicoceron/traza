# Oracle Always Free pilot

This runbook defines the optional Oracle Always Free contingency profile. The
active deployment remains the two-node home K3s pilot documented in
`docs/PILOT_OPERATING_PROFILE.md`; Oracle becomes an active host only after a
live VM passes every acceptance receipt below. It is not a production-readiness
claim.

## Fixed host profile

- Region: Colombia Central (Bogota)
- Shape: `VM.Standard.A1.Flex`, 2 ARM OCPUs, 12 GB RAM
- Image: Canonical Ubuntu 24.04 Minimal aarch64
- Boot volume: image default (approximately 47 GB), Oracle-managed encryption,
  in-transit encryption enabled
- Network: one VCN and public subnet; the API is exposed through Nginx only
- Runtime: native `linux/arm64`; emulation is prohibited

The Compose overlay caps five processes at 8,448 MiB combined: public API
1,536 MiB, internal API 1,536 MiB, Dagster code 3,072 MiB, Dagster web 768 MiB
and daemon 1,536 MiB. The internal listener is a separate process and counts
against the host budget. These static limits leave headroom on the specified
12 GB host but do not prove workload capacity; live acceptance below is required.

The tenancy must have no conflicting Always Free A1 or block-volume allocation.
Oracle's estimate panel does not apply Free Tier unit pricing, so inventory and
the Always Free eligibility label are checked before creation.

## Provisioning receipts

On 2026-09-01 the Bogotá tenancy inventory contained no compute instance, VCN,
or boot volume. The creation form showed zero of two Standard A1 cores and zero
of 12 GB Standard A1 memory in use. A launch was attempted with the exact fixed
host profile above, a new `cpdi-pilot-vcn`, a new
`cpdi-pilot-public-subnet` (`10.0.0.0/24`), and the prepared CPDI public SSH
key. Oracle rejected it with:

> Out of capacity for shape VM.Standard.A1.Flex in availability domain AD-1.

Post-failure inventory again showed no instance, VCN, or boot volume. No paid
shape, account upgrade, custom volume, or other fallback was selected. The
bounded Always Free retry remains active; capacity is established only by a
successful launch, never by the shape appearing in the form.

## Host bootstrap

Install Docker Engine and the Compose plugin from Docker's signed Ubuntu apt
repository. Install Nginx from Ubuntu. Do not use a curl-to-shell installer.
Keep SSH key-only, disable password and root login, and allow only ports 22 and
80 during bootstrap. Port 443 stays closed until a domain and valid certificate
exist.

Create the runtime account and directories:

```sh
sudo groupadd --system --gid 10001 cpdi
sudo useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin cpdi
sudo install -d -o 10001 -g 10001 -m 0750 /srv/cpdi/state /srv/cpdi/work /srv/cpdi/cache
sudo install -d -o root -g root -m 0700 /etc/cpdi/secrets
sudo install -d -o root -g root -m 0755 /opt/cpdi
```

Copy the exact clean source revision to `/opt/cpdi`; do not copy `.git`, local
outputs, credentials, or caches. Generate `internal_callback_secret` and
`app_token_pepper` on the host with 32 random bytes each, mode `0600`. Set
`CPDI_SECRETS_DIR=/etc/cpdi/secrets` in `/etc/cpdi/compose.env` with the exact
release ID and host paths.

Build on the native ARM host and record the architecture and immutable image IDs:

```sh
cd /opt/cpdi
sudo --preserve-env=CPDI_RELEASE_ID docker compose \
  --file compose.yaml --file ops/oracle/compose.pilot.yaml build --pull
docker image inspect cpdi-api:${CPDI_RELEASE_ID} cpdi-dagster:${CPDI_RELEASE_ID} \
  --format '{{.RepoTags}} {{.Architecture}} {{.Id}}'
```

Every reported architecture must be `arm64`. Install
`ops/oracle/cpdi-pilot.service` as `/etc/systemd/system/cpdi-pilot.service`,
install `ops/nginx/oracle-pilot-http.conf`, validate both configurations, then
enable the services.

## Acceptance receipts

The pilot is connected only after all of these pass on the live VM:

```sh
docker compose --file compose.yaml --file ops/oracle/compose.pilot.yaml config --quiet
sudo systemctl is-active cpdi-pilot nginx docker
curl --fail --silent --show-error http://127.0.0.1:8000/health/ready
curl --fail --silent --show-error http://127.0.0.1/health/ready
docker stats --no-stream
df -h / /srv/cpdi
```

Also verify from outside Oracle that the public IP serves the health endpoint,
that Dagster ports are not public, and that SSH accepts only the generated key.
Record the source commit, image IDs, VM OCID, public IP, timestamp, and command
results without retaining private keys, API tokens, raw rows, or PII.

## Explicit non-production gates

This host has no off-host backup, client data, production SLA, legal release,
or valid-domain TLS yet. Loss of the VM means rebuilding it. The upgrade triggers
and prohibited workloads in `docs/PILOT_OPERATING_PROFILE.md` are mandatory.

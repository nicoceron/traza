#!/bin/bash
# On Thinker only. Separate public volume, no application state or account keys.
set -euo pipefail
cd /srv/traza
image=$(docker compose config --images | grep -E '^traza:[a-z0-9.-]+$')
year=$(TZ=America/Bogota date +%Y)
years=("$year" "$((year-1))")
if [[ $# == 1 && $1 =~ ^20[0-9]{2}$ ]]; then years=("$1"); fi
root="$HOME/traza-buyer-index"
mkdir -p -m 755 "$root"
docker image inspect "$image" --format '{{.Id}}'
failure=0
for y in "${years[@]}"; do
  for stage in contracts plans processes; do
    docker run --rm --user "$(id -u):$(id -g)" --cpus=1 --memory=1500m --memory-swap=1500m \
      --cap-drop=ALL --security-opt=no-new-privileges --read-only --tmpfs /tmp:size=128m \
      -e CPDI_HEAVY_JOB_LOCK=/index/.heavy.lock -v "$root:/index" \
      --entrypoint python "$image" -m ops.runtime.buyer_index /index "$y" "$stage" || failure=1
  done
done
exit "$failure"

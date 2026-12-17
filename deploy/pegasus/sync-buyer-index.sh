#!/bin/bash
# Mac relay for two hosts without direct SSH trust. No credentials or app state
# cross the hosts. Only verified, closed SQLite files travel over the pipe.
set -euo pipefail
umask 077
export PATH="/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export TZ=America/Bogota
year=$(date +%Y)
stage_dir="$HOME/.local/share/traza-ops/public-index"
mkdir -p "$stage_dir"
cd "$stage_dir"
remote() {
  ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 "$@"
}
sync_file() {
  local name=$1 origin replica digest peer
  origin=$(remote thinker "cd traza-buyer-index && stat -c '%Y:%s' '$name'") || return 1
  replica=$(remote pegasus "cd traza-buyer-index && (stat -c '%Y:%s' '$name' 2>/dev/null || echo missing)") || return 1
  if [[ "$origin" == "$replica" && -f "$name.sent" && "$origin" == "$(cat "$name.sent")" ]]; then
    return 0
  fi
  digest=$(remote thinker "cd traza-buyer-index && sha256sum '$name'" | cut -d' ' -f1) || return 1
  [[ "$digest" =~ ^[a-f0-9]{64}$ && "$origin" =~ ^[0-9]+:[0-9]+$ ]] || return 1
  if [[ "$replica" == "$origin" ]]; then
    peer=$(remote pegasus "cd traza-buyer-index && sha256sum '$name'" | cut -d' ' -f1) || return 1
    if [[ "$peer" == "$digest" ]]; then
      echo "$origin" >"$name.sent" || return 1
      return 0
    fi
  fi
  remote thinker "cd traza-buyer-index && gzip -1 -c '$name'" |
    remote pegasus "set -e; cd traza-buyer-index; umask 077
      gzip -dc >'.$name.next'
      echo '$digest  .$name.next' | sha256sum -c -
      touch -d '@${origin%:*}' '.$name.next'
      chmod 644 '.$name.next'
      mv -f '.$name.next' '$name'" || return 1
  echo "$origin" >"$name.sent" || return 1
}
failed=0
for y in "$year" "$((year-1))"; do
  for stage in contracts plans processes; do
    sync_file "$stage-$y.sqlite" || failed=1
  done
done
exit "$failed"

#!/bin/bash
# Install the monitor outside a disposable worktree. Uses existing Wrangler authorization.
set -euo pipefail
umask 077
root="$HOME/.local/share/traza-ops"
label="dev.nicocerond.traza-ops"
agent="$HOME/Library/LaunchAgents/$label.plist"
domain="gui/$(id -u)"
mkdir -p "$root" "$HOME/Library/LaunchAgents"
npm install --prefix "$root" --no-audit --no-fund --save-exact wrangler@4.172.1
(cd "$root" && ./node_modules/.bin/wrangler whoami --json | python3 -c 'import json, sys; sys.exit(json.load(sys.stdin).get("loggedIn") is not True)')
install -m 600 "$(dirname "$0")/../cloudflare/private_files.py" "$root/private_files.py"
install -m 600 "$(dirname "$0")/watch.py" "$root/watch.py"
python3 - "$root" "$agent" "$label" "$(command -v python3)" "$(dirname "$(command -v node)")" <<'PY'
import plistlib, sys
from pathlib import Path
root, path, label, python, node = sys.argv[1:]
Path(path).write_bytes(plistlib.dumps({
    "Label": label, "ProgramArguments": [python, root+"/watch.py"],
    "WorkingDirectory": root, "EnvironmentVariables": {
        "PATH": node+":/usr/bin:/bin:/usr/sbin:/sbin",
        "WRANGLER_SEND_METRICS": "false"
    },
    "RunAtLoad": True, "StartInterval": 300, "ProcessType": "Standard",
    "StandardErrorPath": root+"/agent-errors.log"
}))
PY
plutil -lint "$agent"
if launchctl print "$domain/$label" >/dev/null 2>&1; then
    launchctl bootout "$domain/$label"
fi
launchctl bootstrap "$domain" "$agent"

#!/bin/bash
set -euo pipefail
umask 077
root="$HOME/.local/share/traza-ops"
label="dev.nicocerond.traza-index-sync"
agent="$HOME/Library/LaunchAgents/$label.plist"
domain="gui/$(id -u)"
mkdir -p "$root" "$HOME/Library/LaunchAgents"
install -m 700 "$(dirname "$0")/sync-buyer-index.sh" "$root/sync-buyer-index.sh"
python3 - "$root" "$agent" "$label" <<'PY'
import plistlib,sys
from pathlib import Path
root,path,label=sys.argv[1:]
Path(path).write_bytes(plistlib.dumps({
    "Label":label, "ProgramArguments":["/bin/bash",root+"/sync-buyer-index.sh"],
    "WorkingDirectory":root, "RunAtLoad": True, "StartInterval":3600,
    "StandardErrorPath":root+"/index-sync.errors", "StandardOutPath":root+"/index-sync.log"
}))
PY
plutil -lint "$agent"
if launchctl print "$domain/$label" >/dev/null 2>&1; then
    launchctl bootout "$domain/$label"
fi
launchctl bootstrap "$domain" "$agent"

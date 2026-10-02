#!/usr/bin/env bash
# Sequential, bounded refresh with retained UID-bound Job evidence.
set -euo pipefail
root_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
command -v python3 >/dev/null 2>&1 || { echo CPDI_GEO_REFRESH_PYTHON_MISSING >&2; exit 1; }
command -v kubectl >/dev/null 2>&1 || { echo CPDI_GEO_REFRESH_KUBECTL_MISSING >&2; exit 1; }
cd "${root_dir}"
exec python3 -m ops.kubernetes.geo_refresh "$@"

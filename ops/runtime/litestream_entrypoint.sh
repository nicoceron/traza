#!/bin/sh
set -eu

read_secret() {
    secret_path="$1"
    if [ ! -f "$secret_path" ] || [ -L "$secret_path" ]; then
        return 1
    fi
    if ! secret_value=$(cat "$secret_path"); then
        return 1
    fi
    case "$secret_value" in
        *[![:space:]]*) ;;
        *) return 1 ;;
    esac
    printf '%s' "$secret_value"
}

if ! access_key_id=$(read_secret /run/secrets/hetzner_s3_access_key_id); then
    printf '%s\n' 'Litestream access-key secret is missing, empty, or not a regular file' >&2
    exit 1
fi
if ! secret_access_key=$(read_secret /run/secrets/hetzner_s3_secret_access_key); then
    printf '%s\n' 'Litestream secret-key secret is missing, empty, or not a regular file' >&2
    exit 1
fi
export LITESTREAM_ACCESS_KEY_ID="$access_key_id"
export LITESTREAM_SECRET_ACCESS_KEY="$secret_access_key"
exec /usr/local/bin/litestream "$@"

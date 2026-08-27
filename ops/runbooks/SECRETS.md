# Secret provisioning and rotation

Generate secrets through a password manager or `python -m getpass` workflow; never place values in environment files, Compose labels, Dagster tags, logs, shell history, or release bundles. Required files are `internal_callback_secret`, `app_token_pepper`, and object-store credentials when storage is enabled. Use absolute paths, mode `0600`, and reject placeholders.

Rotate one credential at a time: provision a new file atomically, drain affected work, restart the minimum affected services, verify signed callbacks/auth/storage, then revoke the old credential. Rotation receipts record only a secret name, timestamp, operator, and cryptographic fingerprint—not the value.

"""Integrity-protected cursor helper shared by P15 read services."""

import base64
import hashlib
import hmac
import json

from cpdi_contracts import ContractViolation


class CursorCodec:
    def __init__(self, secret: bytes) -> None:
        if len(secret) < 16:
            raise ContractViolation("Cursor secret is too short.", code="CURSOR_SECRET_WEAK")
        self._secret = secret

    def encode(self, offset: int, fingerprint: str) -> str:
        body = json.dumps(
            {"fingerprint": fingerprint, "offset": offset},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        signature = hmac.new(self._secret, body, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(body + signature).decode().rstrip("=")

    def decode(self, token: str, fingerprint: str) -> int:
        try:
            payload = base64.urlsafe_b64decode((token + "=" * (-len(token) % 4)).encode())
            body, signature = payload[:-32], payload[-32:]
            expected = hmac.new(self._secret, body, hashlib.sha256).digest()
            decoded = json.loads(body)
        except (ValueError, TypeError, json.JSONDecodeError):
            raise ContractViolation("Cursor is malformed.", code="CURSOR_INVALID") from None
        if not hmac.compare_digest(signature, expected):
            raise ContractViolation("Cursor integrity check failed.", code="CURSOR_INVALID")
        if decoded.get("fingerprint") != fingerprint:
            raise ContractViolation(
                "Cursor belongs to another query.", code="CURSOR_QUERY_MISMATCH"
            )
        offset = decoded.get("offset")
        if not isinstance(offset, int) or offset < 0:
            raise ContractViolation("Cursor offset is invalid.", code="CURSOR_INVALID")
        return offset


__all__ = ["CursorCodec"]

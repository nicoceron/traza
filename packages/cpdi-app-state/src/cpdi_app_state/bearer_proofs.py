"""Bounded successful verifier proofs; never cache credentials or authorization."""

from __future__ import annotations

import hmac
import json
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from cpdi_contracts import DependencyUnavailable


class BearerProofCache:
    MAX_ENTRIES = 256
    TTL_SECONDS = 30.0
    MAX_PENDING = 16
    WAIT_SECONDS = 5.0

    def __init__(self, *, monotonic: Callable[[], float] = time.monotonic):
        self._clock = monotonic
        self._key = secrets.token_bytes(32)
        self._proofs: OrderedDict[bytes, float] = OrderedDict()
        self._pending: dict[bytes, threading.Event] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _busy():
        return DependencyUnavailable(
            "Credential verification is busy; retry shortly.", code="BEARER_VERIFICATION_BUSY"
        )

    def verify(self, credential_id, verifier_input, verifier, verify: Callable[[], bool]) -> bool:
        # Only the fixed-length keyed digest survives this call. A process-local
        # secret also prevents dictionary keys from exposing presented input hashes.
        key = hmac.digest(
            self._key,
            json.dumps([credential_id, verifier_input, verifier], separators=(",", ":")).encode(),
            "sha256",
        )
        deadline = self._clock() + self.WAIT_SECONDS
        while True:
            with self._lock:
                now = self._clock()
                for expired in [k for k, until in self._proofs.items() if until <= now]:
                    del self._proofs[expired]
                if key in self._proofs:
                    self._proofs.move_to_end(key)
                    return True
                pending = self._pending.get(key)
                if pending is None:
                    if len(self._pending) >= self.MAX_PENDING:
                        raise self._busy()
                    pending = threading.Event()
                    self._pending[key] = pending
                    break
            remaining = deadline - self._clock()
            if remaining <= 0 or not pending.wait(timeout=remaining):
                raise self._busy()
        try:
            valid = verify()
            if valid:
                with self._lock:
                    self._proofs[key] = self._clock() + self.TTL_SECONDS
                    self._proofs.move_to_end(key)
                    while len(self._proofs) > self.MAX_ENTRIES:
                        self._proofs.popitem(last=False)
            return valid
        finally:
            with self._lock:
                del self._pending[key]
                pending.set()

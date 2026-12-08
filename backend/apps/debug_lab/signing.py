"""The two signed messages between this app and Debug Lab, both HMAC-SHA256 with the shared
`DEBUG_LAB_SECRET` (Debug Lab's `ONBOARDING_SECRET`).

Sign-in link (this app → Debug Lab, through the person's browser):
    token = base64url(json payload, no padding) + "." + hex HMAC of that base64 text
    payload = {v, sub, email, name, username, role, next, exp, jti}
Debug Lab refuses it after `exp` (60 s) and accepts each `jti` once.

Results (Debug Lab's server → this app): the JSON body is signed with its timestamp,
    X-DebugLab-Timestamp: <unix seconds>
    X-DebugLab-Signature: hex HMAC of "<timestamp>." + body
and refused if the timestamp is more than `MAX_SKEW` seconds from now.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from django.conf import settings

TOKEN_SECONDS = 60
MAX_SKEW = 300


def _key() -> bytes:
    return settings.DEBUG_LAB_SECRET.encode()


def _mac(data: bytes) -> str:
    return hmac.new(_key(), data, hashlib.sha256).hexdigest()


def launch_token(claims: dict[str, Any], *, now: float | None = None) -> str:
    now = time.time() if now is None else now
    payload = {**claims, "v": 1, "exp": int(now) + TOKEN_SECONDS, "jti": secrets.token_hex(16)}
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    encoded = base64.urlsafe_b64encode(body).rstrip(b"=")
    return f"{encoded.decode()}.{_mac(encoded)}"


def read_launch_token(token: str) -> dict[str, Any]:
    """The payload of a token this app signed (used by tests and to check the format)."""
    encoded, _, sig = token.partition(".")
    if not hmac.compare_digest(_mac(encoded.encode()), sig):
        raise ValueError("bad signature")
    padded = encoded + "=" * (-len(encoded) % 4)
    return json.loads(base64.urlsafe_b64decode(padded))


def sign_body(body: bytes, timestamp: int) -> str:
    return _mac(f"{timestamp}.".encode() + body)


def check_body(
    body: bytes, timestamp: str | None, signature: str | None, *, now: float | None = None
) -> bool:
    """Is this a fresh report signed with the shared secret?"""
    if not settings.DEBUG_LAB_SECRET or not timestamp or not signature:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    now = time.time() if now is None else now
    if abs(now - ts) > MAX_SKEW:
        return False
    return hmac.compare_digest(sign_body(body, ts), signature)

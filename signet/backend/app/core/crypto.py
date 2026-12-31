"""Password hashing, tokens and authenticated encryption, all from established libraries."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import decode_key, settings

_ph = PasswordHasher(time_cost=4, memory_cost=65536, parallelism=2)
_DUMMY = _ph.hash(secrets.token_urlsafe(16))
CHUNK = 1024 * 1024
OVERHEAD = 16


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, hashed: str | None) -> bool:
    """Always does the same amount of work, so timing does not reveal unknown accounts."""
    try:
        ok = _ph.verify(hashed or _DUMMY, password)
    except (VerificationError, InvalidHashError):
        return False
    return ok and hashed is not None


def new_token(prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(32)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def keyed_digest(purpose: str, value: str) -> str:
    """HMAC for short secrets such as one-time codes, which a plain hash would not protect."""
    return hmac.new(_master_keys()[0], f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def _master_keys() -> list[bytes]:
    old = [k.strip() for k in settings.previous_master_keys.split(",") if k.strip()]
    return [decode_key(k, "SIGNET_MASTER_KEY") for k in [settings.master_key, *old]]


def seal_bytes(data: bytes, purpose: str) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(_master_keys()[0]).encrypt(nonce, data, purpose.encode())
    return base64.b64encode(nonce + ct).decode()


def open_bytes(token: str, purpose: str) -> bytes:
    raw = base64.b64decode(token)
    for key in _master_keys():
        try:
            return AESGCM(key).decrypt(raw[:12], raw[12:], purpose.encode())
        except InvalidTag:
            continue
    raise ValueError("Stored secret cannot be decrypted with the configured master key")


def seal_json(value: Any, purpose: str) -> str:
    return seal_bytes(json.dumps(value).encode(), purpose)


def open_json(token: str, purpose: str) -> Any:
    return json.loads(open_bytes(token, purpose))


class ObjectCipher:
    """Chunked AES-256-GCM with one random key per object, so ranges can be read alone.

    The chunk number is the nonce and the number of chunks is authenticated, which rules out
    reordering and truncation. A key is only ever used for one object.
    """

    def __init__(self, key: bytes, size: int):
        self._aead, self.size = AESGCM(key), size
        self.chunks = max(1, -(-size // CHUNK))

    def _aad(self) -> bytes:
        return f"signet-object:{self.size}".encode()

    def encrypt(self, data: bytes) -> bytes:
        return b"".join(
            self._aead.encrypt(
                i.to_bytes(12, "big"), data[i * CHUNK : (i + 1) * CHUNK], self._aad()
            )
            for i in range(self.chunks)
        )

    def stored_range(self, first: int, last: int) -> tuple[int, int]:
        """Encrypted byte range [start, end) holding chunks ``first``..``last``."""
        full = CHUNK + OVERHEAD
        total = self.size + self.chunks * OVERHEAD
        return first * full, min((last + 1) * full, total)

    def decrypt(self, data: bytes, first: int) -> bytes:
        full, out = CHUNK + OVERHEAD, []
        for n, pos in enumerate(range(0, len(data), full)):
            nonce = (first + n).to_bytes(12, "big")
            out.append(self._aead.decrypt(nonce, data[pos : pos + full], self._aad()))
        return b"".join(out)

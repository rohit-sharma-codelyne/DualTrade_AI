"""AES-256-GCM authenticated encryption for broker credentials and worker secrets.

Ciphertext format: "<key_id>:<b64(nonce|ciphertext|tag)>". The key id allows key rotation:
add the new key, re-encrypt, then retire the old key.
"""
from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import get_settings


class CredentialCipherError(Exception):
    pass


class CredentialCipher:
    def __init__(self, keys: dict[str, bytes], active_key_id: str):
        for kid, key in keys.items():
            if len(key) != 32:
                raise CredentialCipherError(f"encryption key {kid} must be 32 bytes")
        if active_key_id not in keys:
            raise CredentialCipherError("active key id missing")
        self._keys = keys
        self._active = active_key_id

    def encrypt(self, plaintext: str, associated_data: str = "") -> str:
        nonce = os.urandom(12)
        ct = AESGCM(self._keys[self._active]).encrypt(nonce, plaintext.encode(), associated_data.encode())
        return f"{self._active}:{base64.b64encode(nonce + ct).decode()}"

    def decrypt(self, token: str, associated_data: str = "") -> str:
        try:
            kid, payload = token.split(":", 1)
            raw = base64.b64decode(payload)
            return AESGCM(self._keys[kid]).decrypt(raw[:12], raw[12:], associated_data.encode()).decode()
        except Exception:  # never include the token or plaintext in errors
            raise CredentialCipherError("unable to decrypt credential") from None


_cipher: CredentialCipher | None = None


def get_cipher() -> CredentialCipher:
    global _cipher
    if _cipher is None:
        s = get_settings()
        if not s.credential_encryption_key:
            if s.is_production:
                raise CredentialCipherError("DT_CREDENTIAL_ENCRYPTION_KEY must be set in production")
            # Dev only: ephemeral key; stored broker passwords become undecryptable after a restart.
            import logging
            logging.getLogger("dualtrade.crypto").warning(
                "DT_CREDENTIAL_ENCRYPTION_KEY not set: using an ephemeral key. Saved MT5 passwords will not "
                "survive a restart (accounts will fail to reconnect and recovery will block trading).")
            key = os.urandom(32)
        else:
            key = base64.b64decode(s.credential_encryption_key)
        _cipher = CredentialCipher({s.credential_key_id: key}, s.credential_key_id)
    return _cipher


def generate_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()

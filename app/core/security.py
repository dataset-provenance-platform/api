"""Passwords, session tokens, stored node keys and signed job tokens."""

import hashlib
import secrets
import string
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet

_hasher = PasswordHasher()
_PSEUDONYM_ALPHABET = string.ascii_uppercase + string.digits
# Verified when an email is unknown, so both answers take the same time.
_UNKNOWN_ACCOUNT_HASH = _hasher.hash(secrets.token_hex(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    try:
        return _hasher.verify(stored_hash or _UNKNOWN_ACCOUNT_HASH, password) and bool(stored_hash)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def same_secret(first: str, second: str) -> bool:
    return secrets.compare_digest(first.encode(), second.encode())


def new_pseudonym(prefix: str) -> str:
    return f"{prefix}-{''.join(secrets.choice(_PSEUDONYM_ALPHABET) for _ in range(6))}"


class SecretBox:
    """Encrypts node API keys before they are stored."""

    def __init__(self, key: str) -> None:
        self._fernet = Fernet(key.encode())

    def seal(self, value: str) -> bytes:
        return self._fernet.encrypt(value.encode())

    def open(self, sealed: bytes) -> str:
        return self._fernet.decrypt(sealed).decode()


@dataclass(frozen=True)
class JobGrant:
    """Exactly what one node may do for one job."""

    job_id: uuid.UUID
    request_id: uuid.UUID
    agent_id: str
    dataset_handle: str
    template_id: str
    hyperparameters: dict[str, Any]


class JobTokenSigner:
    """Signs job tokens with a private key that only the backend holds (Ed25519)."""

    issuer = "dataset-provenance-platform"

    def __init__(self, private_key_pem: str, lifetime_minutes: int) -> None:
        self._key = private_key_pem
        self._lifetime = timedelta(minutes=lifetime_minutes)

    def sign(self, grant: JobGrant, now: datetime) -> str:
        claims = {
            "iss": self.issuer,
            "aud": grant.agent_id,
            "iat": now,
            "exp": now + self._lifetime,
            "jobId": str(grant.job_id),
            "requestId": str(grant.request_id),
            "datasetHandle": grant.dataset_handle,
            "templateId": grant.template_id,
            "hyperparameters": grant.hyperparameters,
        }
        return jwt.encode(claims, self._key, algorithm="EdDSA")

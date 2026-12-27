"""Canonical JSON and the SHA-256 references recorded on-chain."""

import hashlib
import json
import uuid
from typing import Any


def sha256_hex(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def canonical_hash(fields: dict[str, Any]) -> str:
    """Hash of UTF-8 JSON with sorted keys and no insignificant whitespace (FR-021)."""
    encoded = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256_hex(encoded)


def pseudonym_hash(pseudonym: str) -> str:
    return sha256_hex(pseudonym)


def chain_id(identifier: uuid.UUID) -> str:
    """A UUID as the 32-byte value used by the smart contract."""
    return identifier.bytes.rjust(32, b"\0").hex()

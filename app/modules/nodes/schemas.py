import uuid
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, SecretStr

from app.core.schemas import Body, Schema, UtcTime
from app.core.states import NodeState
from app.core.text import text


def _check_url(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.username:
        raise ValueError("Enter an address such as https://node-1.example:7001.")
    return value.rstrip("/")


class NodeRegistration(Body):
    name: text(2, 100)  # type: ignore[valid-type]
    base_url: Annotated[text(8, 300), AfterValidator(_check_url)]
    api_key: SecretStr = Field(min_length=16, max_length=200)
    owner_pseudonym: str = Field(pattern=r"^\s*(?i:OWN)-[A-Za-z0-9]{6}\s*$")


class NodeView(Schema):
    """A node as seen by an Administrator. The API key is never returned."""

    id: uuid.UUID
    name: str
    base_url: str
    owner_pseudonym: str
    state: NodeState
    last_checked_at: UtcTime | None
    last_error: str | None
    agent_version: str | None
    free_disk_bytes: int | None


class OwnNodeView(Schema):
    """A node as seen by its owner."""

    id: uuid.UUID
    name: str
    state: NodeState


class HandleView(Schema):
    """A dataset file reported by the owner's node (Table 3.5)."""

    handle: str
    file_format: str
    file_size_bytes: int
    example_count: int
    label_names: list[str]

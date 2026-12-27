import uuid

from pydantic import Field

from app.core.schemas import Body, Schema, UtcTime
from app.core.states import Role
from app.core.text import text


class IdentityLookup(Body):
    pseudonym: str = Field(pattern=r"^\s*(?i:OWN|RES|ADM)-[A-Za-z0-9]{6}\s*$")
    reason: text(20, 500)  # type: ignore[valid-type]


class IdentityView(Schema):
    account_id: uuid.UUID
    pseudonym: str
    full_name: str
    email: str
    institution: str | None
    role: Role
    state: str
    created_at: UtcTime

"""Base classes for request and response bodies."""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer
from pydantic.alias_generators import to_camel

PAGE_SIZE = 20

UtcTime = Annotated[
    datetime,
    PlainSerializer(
        lambda value: value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        return_type=str,
        when_used="json",
    ),
]


class Schema(BaseModel):
    """JSON uses camelCase; Python uses snake_case."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class Body(Schema):
    """A request body. Unknown fields are refused rather than silently ignored."""

    model_config = ConfigDict(extra="forbid")


class Page[Item](Schema):
    items: list[Item]
    page: int
    page_size: int = PAGE_SIZE
    total: int


class ErrorDetail(Schema):
    field: str | None = None
    message: str


class ErrorBody(Schema):
    code: str = Field(examples=["conflict"])
    message: str
    details: list[ErrorDetail] = []
    correlation_id: str


class Message(Schema):
    message: str


class ChainView(Schema):
    """The blockchain state shown next to every action that writes to the chain (UI-7)."""

    state: str
    transaction_hash: str | None = None
    block_number: int | None = None
    confirmed_at: UtcTime | None = None
    failure_reason: str | None = None


class Created(Schema):
    id: uuid.UUID

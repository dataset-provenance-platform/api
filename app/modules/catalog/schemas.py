import uuid
from enum import StrEnum

from pydantic import Field

from app.core.schemas import Body, ChainView, Schema, UtcTime
from app.core.states import DatasetState, Language
from app.modules.licenses.schemas import LicenseView


class Sort(StrEnum):
    NEWEST = "newest"
    TITLE = "title"
    EXAMPLES = "examples"


class CatalogQuery(Body):
    keyword: str | None = Field(default=None, max_length=100)
    language: Language | None = None
    subject: str | None = Field(default=None, max_length=40)
    license: str | None = Field(default=None, max_length=20, description="License template code")
    min_examples: int | None = Field(default=None, ge=0, le=2_000_000_000)
    sort: Sort = Sort.NEWEST
    page: int = Field(default=1, ge=1, le=10_000)


class CatalogItem(Schema):
    """One search result. It holds nothing that identifies the owner (FR-040)."""

    id: uuid.UUID
    title: str
    excerpt: str
    languages: list[str]
    subject_area: str
    example_count: int
    license_name: str
    owner_pseudonym: str
    version_no: int
    registered_at: UtcTime


class OpenRequest(Schema):
    """Why the Request access button is disabled (FR-042)."""

    id: uuid.UUID
    state: str
    reason: str


class CatalogDataset(Schema):
    """A dataset page. The declared owner, node and handle are deliberately absent (FR-041)."""

    id: uuid.UUID
    state: DatasetState
    title: str
    description: str
    languages: list[str]
    subject_area: str
    task_type: str
    provenance_notes: str
    file_format: str
    file_size_bytes: int
    example_count: int
    label_names: list[str]
    version_no: int
    version_note: str | None
    fingerprint: str
    owner_pseudonym: str
    registered_at: UtcTime
    license: LicenseView
    chain: ChainView | None
    can_request: bool
    open_request: OpenRequest | None


class FilterOption(Schema):
    value: str
    label: str


class CatalogFilters(Schema):
    languages: list[FilterOption]
    subjects: list[FilterOption]
    licenses: list[FilterOption]

import uuid
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from app.core.schemas import Body, ChainView, Schema, UtcTime
from app.core.states import DatasetState, Language
from app.core.text import shared_text, text
from app.modules.licenses.schemas import LicenseView

TASK_TYPE = "Text classification"


def _unique(values: list[Language]) -> list[Language]:
    return list(dict.fromkeys(values))


class DatasetForm(Body):
    title: shared_text(5, 200)  # type: ignore[valid-type]
    description: shared_text(50, 5_000)  # type: ignore[valid-type]
    languages: Annotated[list[Language], Field(min_length=1), AfterValidator(_unique)]
    subject_code: str = Field(min_length=1, max_length=40)
    task_type: Literal["Text classification"] = TASK_TYPE
    provenance_notes: shared_text(20, 2_000)  # type: ignore[valid-type]
    declared_owner_name: text(2, 150)  # type: ignore[valid-type]
    dataset_handle: str = Field(min_length=1, max_length=120)
    license_template_id: uuid.UUID
    additional_conditions: shared_text(0, 1_000) | None = None  # type: ignore[valid-type]


class DatasetRegistration(DatasetForm):
    node_id: uuid.UUID


class DatasetEdit(DatasetForm):
    version_note: shared_text(5, 500)  # type: ignore[valid-type]


class DatasetWithdrawal(Body):
    reason: shared_text(0, 500) | None = None  # type: ignore[valid-type]


class DatasetSaved(Schema):
    id: uuid.UUID
    version_no: int
    state: DatasetState
    fingerprint: str


class OwnDatasetSummary(Schema):
    """A row of the owner's list (FR-028)."""

    id: uuid.UUID
    title: str
    version_no: int
    state: DatasetState
    pending_requests: int
    updated_at: UtcTime


class OwnVersionView(Schema):
    """One version with every registered field, for its owner and Administrators."""

    version_no: int
    state: DatasetState
    title: str
    description: str
    languages: list[str]
    subject_code: str
    subject_area: str
    task_type: str
    provenance_notes: str
    declared_owner_name: str
    dataset_handle: str
    file_format: str
    file_size_bytes: int
    example_count: int
    label_names: list[str]
    version_note: str | None
    fingerprint: str
    license: LicenseView
    chain: ChainView | None
    created_at: UtcTime


class OwnDatasetView(Schema):
    id: uuid.UUID
    owner_pseudonym: str
    state: DatasetState
    node_id: uuid.UUID
    node_name: str
    withdrawal_reason: str | None
    withdrawal_chain: ChainView | None
    created_at: UtcTime
    updated_at: UtcTime
    current_version_no: int
    versions: list[OwnVersionView]

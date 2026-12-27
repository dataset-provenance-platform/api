import uuid

from pydantic import Field

from app.core.schemas import Body, Schema, UtcTime
from app.core.states import TemplateState
from app.core.text import text

ORIGINAL_DATA_NOTICE = (
    "The original dataset is not released to the Researcher. It stays with its owner; only "
    "trained model parameters and aggregate metrics are returned."
)


class LicenseTerms(Body):
    name: text(3, 120)  # type: ignore[valid-type]
    summary: text(10, 500)  # type: ignore[valid-type]
    full_text: text(20, 10_000)  # type: ignore[valid-type]
    attribution_required: bool
    publication_permitted: bool
    model_sharing_permitted: bool


class LicenseTemplateCreation(LicenseTerms):
    code: str = Field(pattern=r"^[A-Z][A-Z0-9-]{2,19}$", description="Such as AR-ATTR")


class LicenseTemplateView(Schema):
    id: uuid.UUID
    code: str
    version: int
    name: str
    summary: str
    full_text: str
    attribution_required: bool
    publication_permitted: bool
    model_sharing_permitted: bool
    state: TemplateState
    created_at: UtcTime


class LicenseView(Schema):
    """The license of one dataset version, as every reader sees it (FR-050, FR-051)."""

    template_version_id: uuid.UUID
    code: str
    version: int
    name: str
    summary: str
    full_text: str
    conditions: list[str]
    attribution_statement: str | None
    additional_conditions: str | None
    license_reference: str
    original_data_notice: str = ORIGINAL_DATA_NOTICE

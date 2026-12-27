import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, PrimaryKey, Timestamp, choice
from app.core.states import TemplateState


class LicenseTemplateVersion(Base):
    """One immutable version of a license template (FR-046a)."""

    __tablename__ = "license_template_version"

    id: Mapped[PrimaryKey]
    code: Mapped[str] = mapped_column(String(20))
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(120))
    summary: Mapped[str] = mapped_column(String(500))
    full_text: Mapped[str] = mapped_column(Text)
    attribution_required: Mapped[bool] = mapped_column(Boolean)
    publication_permitted: Mapped[bool] = mapped_column(Boolean)
    model_sharing_permitted: Mapped[bool] = mapped_column(Boolean)
    state: Mapped[TemplateState] = mapped_column(
        choice(TemplateState, "state"), default=TemplateState.ACTIVE
    )
    created_at: Mapped[Timestamp]

    __table_args__ = (
        UniqueConstraint("code", "version"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("char_length(full_text) <= 10000", name="full_text_length"),
    )


class DatasetLicense(Base):
    """The license an owner chose for one dataset version."""

    __tablename__ = "dataset_license"

    dataset_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("dataset_version.id"), primary_key=True
    )
    template_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("license_template_version.id"), index=True
    )
    attribution_statement: Mapped[str | None] = mapped_column(String(500))
    additional_conditions: Mapped[str | None] = mapped_column(String(1000))
    license_reference: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[Timestamp]

    template: Mapped[LicenseTemplateVersion] = relationship(lazy="joined")

    __table_args__ = (
        CheckConstraint("license_reference ~ '^[0-9a-f]{64}$'", name="license_reference_format"),
    )

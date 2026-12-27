import uuid

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base, PrimaryKey, Timestamp, choice
from app.core.states import DatasetState
from app.modules.licenses.models import DatasetLicense


class Dataset(Base):
    __tablename__ = "dataset"

    id: Mapped[PrimaryKey]
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"), index=True)
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("owner_node.id"))
    state: Mapped[DatasetState] = mapped_column(choice(DatasetState, "state"))
    # The latest version confirmed on-chain, or version 1 while registration is pending.
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("dataset_version.id", use_alter=True)
    )
    withdrawal_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]

    __table_args__ = (Index("ix_dataset_state_created", "state", "created_at"),)


class DatasetVersion(Base):
    """An immutable description of a dataset at one point in time."""

    __tablename__ = "dataset_version"

    id: Mapped[PrimaryKey]
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dataset.id"))
    version_no: Mapped[int] = mapped_column(Integer)
    # Pending Chain, Active or Registration Failed: whether this version is on-chain.
    state: Mapped[DatasetState] = mapped_column(choice(DatasetState, "state"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    languages: Mapped[list[str]] = mapped_column(ARRAY(String(20)))
    subject_code: Mapped[str] = mapped_column(ForeignKey("subject_area.code"))
    task_type: Mapped[str] = mapped_column(String(40))
    provenance_notes: Mapped[str] = mapped_column(Text)
    declared_owner_name: Mapped[str] = mapped_column(String(150))
    dataset_handle: Mapped[str] = mapped_column(String(120))
    file_format: Mapped[str] = mapped_column(String(20))
    file_size_bytes: Mapped[int] = mapped_column(BigInteger)
    example_count: Mapped[int] = mapped_column(Integer)
    label_names: Mapped[list[str]] = mapped_column(ARRAY(String(100)))
    file_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    version_note: Mapped[str | None] = mapped_column(String(500))
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    duplicate_key: Mapped[str] = mapped_column(String(400), index=True)
    created_at: Mapped[Timestamp]

    license: Mapped[DatasetLicense] = relationship(lazy="joined", uselist=False)

    __table_args__ = (
        UniqueConstraint("dataset_id", "version_no"),
        CheckConstraint("version_no >= 1", name="version_positive"),
        CheckConstraint("fingerprint ~ '^[0-9a-f]{64}$'", name="fingerprint_format"),
        CheckConstraint("char_length(title) BETWEEN 5 AND 200", name="title_length"),
        CheckConstraint("char_length(description) BETWEEN 50 AND 5000", name="description_length"),
        CheckConstraint(
            "char_length(provenance_notes) BETWEEN 20 AND 2000", name="provenance_length"
        ),
        Index("ix_dataset_version_filters", "title", "subject_code"),
        Index("ix_dataset_version_languages", "languages", postgresql_using="gin"),
    )

import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    String,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, PrimaryKey, Timestamp, choice
from app.core.states import ChainEvent, ChainState


class BlockchainRecord(Base):
    """One write to the smart contract, saved before it is sent (FR-069a).

    `transaction_hash` is set as soon as the transaction is signed, so a restart can
    look for its receipt instead of sending the same write twice.
    """

    __tablename__ = "blockchain_record"

    id: Mapped[PrimaryKey]
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    event: Mapped[ChainEvent] = mapped_column(choice(ChainEvent, "event"))
    dataset_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("dataset_version.id"))
    access_request_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("access_request.id"))
    training_job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("training_job.id"))
    # Every event concerns one dataset. Events of a dataset are sent strictly in order.
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dataset.id"))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB)
    state: Mapped[ChainState] = mapped_column(
        choice(ChainState, "state"), default=ChainState.PENDING
    )
    transaction_hash: Mapped[str | None] = mapped_column(String(66), unique=True)
    signed_transaction: Mapped[bytes | None] = mapped_column(LargeBinary)
    nonce: Mapped[int | None] = mapped_column(Integer)
    block_number: Mapped[int | None] = mapped_column(BigInteger)
    gas_used: Mapped[int | None] = mapped_column(BigInteger)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[Timestamp]
    submitted_at: Mapped[Timestamp | None]
    confirmed_at: Mapped[Timestamp | None]
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[Timestamp]

    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(dataset_version_id, access_request_id, training_job_id) = 1",
            name="exactly_one_target",
        ),
        Index("ix_blockchain_record_work", "state", "next_attempt_at"),
        Index("ix_blockchain_record_filters", "event", "state", "created_at"),
        Index("ix_blockchain_record_dataset", "dataset_id", "sequence"),
        Index("ix_blockchain_record_version", "dataset_version_id"),
        Index("ix_blockchain_record_request", "access_request_id"),
        Index("ix_blockchain_record_job", "training_job_id"),
    )

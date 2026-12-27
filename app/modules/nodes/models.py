import uuid

from sqlalchemy import BigInteger, ForeignKey, Index, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, PrimaryKey, Timestamp, choice
from app.core.states import NodeState


class OwnerNode(Base):
    """A data-owner node. Its API key is stored encrypted and never returned by the API."""

    __tablename__ = "owner_node"

    id: Mapped[PrimaryKey]
    name: Mapped[str] = mapped_column(String(100), unique=True)
    base_url: Mapped[str] = mapped_column(String(300), unique=True)
    api_key_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    state: Mapped[NodeState] = mapped_column(choice(NodeState, "state"))
    last_checked_at: Mapped[Timestamp | None]
    last_error: Mapped[str | None] = mapped_column(String(300))
    # The ID the node gives for itself. Job tokens are addressed to it.
    agent_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    agent_version: Mapped[str | None] = mapped_column(String(40))
    free_disk_bytes: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[Timestamp]

    __table_args__ = (Index("ix_owner_node_owner_state", "owner_id", "state"),)

    @property
    def is_deactivated(self) -> bool:
        return self.state is NodeState.DEACTIVATED

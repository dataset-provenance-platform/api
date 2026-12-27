import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, PrimaryKey, Timestamp, choice
from app.core.states import AccountState, Role


class UserAccount(Base):
    """A real person. Workflow records refer to the account by ID and show only its pseudonym."""

    __tablename__ = "user_account"

    id: Mapped[PrimaryKey]
    full_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(254))
    email_normalized: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    institution: Mapped[str | None] = mapped_column(String(150))
    role: Mapped[Role] = mapped_column(choice(Role, "role"))
    pseudonym: Mapped[str] = mapped_column(String(12), unique=True)
    state: Mapped[AccountState] = mapped_column(
        choice(AccountState, "state"), default=AccountState.ACTIVE, index=True
    )
    failed_sign_ins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[Timestamp | None]
    state_reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]

    __table_args__ = (
        CheckConstraint("char_length(full_name) >= 2", name="full_name_length"),
        CheckConstraint("pseudonym ~ '^(OWN|RES|ADM)-[A-Z0-9]{6}$'", name="pseudonym_format"),
    )


class UserSession(Base):
    """A server-side session, checked on every call so it can be ended at once (FR-006b)."""

    __tablename__ = "user_session"

    id: Mapped[PrimaryKey]
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[Timestamp]
    expires_at: Mapped[Timestamp]
    ended_at: Mapped[Timestamp | None]

    __table_args__ = (Index("ix_user_session_open", "account_id", "ended_at"),)

    def is_open(self, now: datetime) -> bool:
        return self.ended_at is None and now < self.expires_at

import uuid

from sqlalchemy import ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, PrimaryKey, Timestamp


class Notification(Base):
    __tablename__ = "notification"

    id: Mapped[PrimaryKey]
    recipient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    event: Mapped[str] = mapped_column(String(60))
    message: Mapped[str] = mapped_column(String(800))
    # What the notification is about, so the page can link to it.
    related_type: Mapped[str | None] = mapped_column(String(30))
    related_id: Mapped[uuid.UUID | None]
    created_at: Mapped[Timestamp]
    read_at: Mapped[Timestamp | None]

    __table_args__ = (Index("ix_notification_recipient", "recipient_id", "read_at", "created_at"),)

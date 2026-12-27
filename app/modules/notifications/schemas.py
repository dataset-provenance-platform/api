import uuid

from app.core.schemas import Page, Schema, UtcTime


class NotificationView(Schema):
    id: uuid.UUID
    event: str
    message: str
    related_type: str | None
    related_id: uuid.UUID | None
    created_at: UtcTime
    read_at: UtcTime | None


class NotificationPage(Page[NotificationView]):
    unread: int


class UnreadCount(Schema):
    unread: int

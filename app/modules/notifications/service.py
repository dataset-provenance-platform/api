import logging
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.context import Context
from app.core.errors import NotFound
from app.core.pagination import paginate
from app.modules.notifications.events import Event
from app.modules.notifications.models import Notification
from app.modules.notifications.schemas import NotificationPage, NotificationView

logger = logging.getLogger(__name__)


class NotificationService:
    def __init__(self, context: Context) -> None:
        self._context = context
        self._session = context.session

    def notify(
        self,
        recipient_id: uuid.UUID,
        event: Event,
        message: str,
        *,
        related_type: str | None = None,
        related_id: uuid.UUID | None = None,
    ) -> None:
        """Tell one user about an event. A failure is logged and never blocks the caller."""
        try:
            with self._session.begin_nested():
                self._session.add(
                    Notification(
                        recipient_id=recipient_id,
                        event=event,
                        message=message,
                        related_type=related_type,
                        related_id=related_id,
                        created_at=self._context.now,
                    )
                )
        except SQLAlchemyError:
            logger.exception("Could not create the notification %s", event)

    def notify_administrators(self, event: Event, message: str, **related: object) -> None:
        for account_id in self._context.services.accounts.administrator_ids():
            self.notify(account_id, event, message, **related)  # type: ignore[arg-type]

    def page(self, page: int) -> NotificationPage:
        query = self._mine().order_by(Notification.created_at.desc(), Notification.id)
        rows, total = paginate(self._session, query, page)
        items = [NotificationView.model_validate(item) for (item,) in rows]
        return NotificationPage(items=items, page=page, total=total, unread=self.unread())

    def unread(self) -> int:
        query = self._mine().where(Notification.read_at.is_(None)).subquery()
        return self._session.scalar(select(func.count()).select_from(query)) or 0

    def mark_read(self, notification_id: uuid.UUID) -> None:
        found = self._session.scalar(self._mine().where(Notification.id == notification_id))
        if found is None:
            raise NotFound("This notification does not exist.")
        found.read_at = found.read_at or self._context.now

    def mark_all_read(self) -> None:
        self._session.execute(
            update(Notification)
            .where(Notification.recipient_id == self._context.caller.account_id)
            .where(Notification.read_at.is_(None))
            .values(read_at=self._context.now)
        )

    def _mine(self):  # noqa: ANN202 - a select of the caller's own notifications
        return select(Notification).where(
            Notification.recipient_id == self._context.caller.account_id
        )

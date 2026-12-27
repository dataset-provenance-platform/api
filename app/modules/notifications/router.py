import uuid

from fastapi import APIRouter

from app.core.http import UserContext
from app.core.pagination import PageNumber
from app.modules.notifications.schemas import NotificationPage, UnreadCount

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", summary="List the caller's notifications, newest first")
def list_notifications(context: UserContext, page: PageNumber = 1) -> NotificationPage:
    return context.services.notifications.page(page)


@router.get("/unread", summary="Count unread notifications")
def unread(context: UserContext) -> UnreadCount:
    return UnreadCount(unread=context.services.notifications.unread())


@router.post("/read-all", summary="Mark every notification as read")
def mark_all_read(context: UserContext) -> UnreadCount:
    context.services.notifications.mark_all_read()
    return UnreadCount(unread=0)


@router.post("/{notification_id}/read", summary="Mark one notification as read")
def mark_read(notification_id: uuid.UUID, context: UserContext) -> UnreadCount:
    context.services.notifications.mark_read(notification_id)
    context.session.flush()
    return UnreadCount(unread=context.services.notifications.unread())

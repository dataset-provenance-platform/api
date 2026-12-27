from pydantic import Field

from app.core.schemas import Body, Schema, UtcTime
from app.core.states import ChainState, RequestState
from app.core.text import text


class ReasonBody(Body):
    reason: text(20, 500)  # type: ignore[valid-type]


class SubjectAreaCreation(Body):
    code: str = Field(pattern=r"^[a-z][a-z0-9-]{1,39}$", description="Such as news-media")
    name: text(2, 100)  # type: ignore[valid-type]


class SubjectAreaChange(Body):
    name: text(2, 100)  # type: ignore[valid-type]
    active: bool


class SubjectAreaView(Schema):
    code: str
    name: str
    active: bool


class PlatformSettings(Body):
    max_runtime_minutes: int = Field(ge=10, le=240)


class ComponentStatus(Schema):
    name: str
    state: str
    last_checked_at: UtcTime | None
    details: dict[str, str]


class SystemStatus(Schema):
    components: list[ComponentStatus]
    nodes: list[ComponentStatus]
    transactions: dict[ChainState, int]


class Dashboard(Schema):
    """Counts for the first page after sign-in. Only the caller's role is filled."""

    datasets: dict[str, int] = {}
    requests: dict[RequestState, int] = {}
    jobs: dict[str, int] = {}
    users: dict[str, int] = {}
    transactions: dict[ChainState, int] = {}
    unread_notifications: int = 0

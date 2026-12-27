"""Authentication, permissions and the unit of work of each request."""

import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from fastapi.dependencies.models import Dependant
from fastapi.security import OAuth2PasswordBearer

from app.core.context import Container, Context
from app.core.errors import Forbidden, Unauthenticated
from app.core.security import same_secret
from app.core.states import Role

SESSION_COOKIE = "session"
CSRF_COOKIE = "csrf"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

bearer = OAuth2PasswordBearer(tokenUrl="/api/auth/token", auto_error=False)


def get_container(request: Request) -> Container:
    return request.app.state.container


def public(
    request: Request, container: Annotated[Container, Depends(get_container)]
) -> Iterator[Context]:
    """A unit of work for operations that need no sign-in."""
    with container.context(
        source_ip=request.client.host if request.client else None,
        correlation_id=request.state.correlation_id,
    ) as context:
        yield context


PublicContext = Annotated[Context, Depends(public, scope="function")]


class Allow:
    """Admits signed-in callers with one of the given roles and refuses everyone else.

    Every route declares one of these, or `PublicContext`. A test checks that none is missing.
    """

    def __init__(self, *roles: Role) -> None:
        self.roles = roles

    def __call__(
        self,
        request: Request,
        context: PublicContext,
        bearer_token: Annotated[str | None, Depends(bearer)],
    ) -> Context:
        cookie_token = request.cookies.get(SESSION_COOKIE)
        token = bearer_token or cookie_token
        if not token:
            raise Unauthenticated("Sign in to continue.")
        context.actor, session = context.services.accounts.authenticate(token)
        request.state.actor = context.actor
        # Browsers send cookies by themselves, so a change also needs the session's CSRF token.
        if not bearer_token and request.method not in SAFE_METHODS:
            sent = request.headers.get(CSRF_HEADER, "")
            if not same_secret(sent, session.csrf_token):
                raise Forbidden("Reload the page and try again.", code="csrf_failed")
        if context.actor.role not in self.roles:
            raise Forbidden("Your role does not permit this operation.", code="role_not_permitted")
        return context


def roles_of(dependant: Dependant) -> tuple[Role, ...] | None:
    """The roles that a route admits, or None when it needs no sign-in."""
    if isinstance(dependant.call, Allow):
        return dependant.call.roles
    return next(filter(None, map(roles_of, dependant.dependencies)), None)


OwnerContext = Annotated[Context, Depends(Allow(Role.OWNER), scope="function")]
ResearcherContext = Annotated[Context, Depends(Allow(Role.RESEARCHER), scope="function")]
AdminContext = Annotated[Context, Depends(Allow(Role.ADMIN), scope="function")]
OwnerOrAdminContext = Annotated[Context, Depends(Allow(Role.OWNER, Role.ADMIN), scope="function")]
UserContext = Annotated[Context, Depends(Allow(*Role), scope="function")]


def new_correlation_id() -> str:
    return str(uuid.uuid4())

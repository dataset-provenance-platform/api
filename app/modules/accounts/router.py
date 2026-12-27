from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import SecretStr

from app.core.config import Settings
from app.core.http import CSRF_COOKIE, SESSION_COOKIE, PublicContext, UserContext
from app.core.schemas import Message
from app.modules.accounts.schemas import (
    AccessToken,
    PasswordChange,
    ProfileView,
    Registered,
    Registration,
    SessionView,
    SignIn,
)
from app.modules.accounts.service import NewSession

router = APIRouter(tags=["Accounts"])


def _set_cookies(response: Response, session: NewSession, settings: Settings) -> None:
    shared = {
        "max_age": settings.session_minutes * 60,
        "secure": settings.cookie_secure,
        "samesite": "strict",
        "path": "/",
    }
    response.set_cookie(SESSION_COOKIE, session.token, httponly=True, **shared)
    # Read by the web application, which returns it in a header with every change.
    response.set_cookie(CSRF_COOKIE, session.record.csrf_token, httponly=False, **shared)


@router.post("/auth/register", status_code=201, summary="Create an Owner or Researcher account")
def register(form: Registration, context: PublicContext) -> Registered:
    account = context.services.accounts.register(form)
    return Registered(pseudonym=account.pseudonym, role=account.role)


@router.post("/auth/sign-in", summary="Sign in from the web application")
def sign_in(form: SignIn, response: Response, context: PublicContext) -> SessionView:
    session = context.services.accounts.sign_in(form.email, form.password)
    _set_cookies(response, session, context.settings)
    return SessionView(
        pseudonym=session.account.pseudonym,
        role=session.account.role,
        expires_at=session.record.expires_at,
        csrf_token=session.record.csrf_token,
    )


@router.post("/auth/token", summary="Get a bearer token for API clients")
def token(
    form: Annotated[OAuth2PasswordRequestForm, Depends()], context: PublicContext
) -> dict[str, str | int]:
    """OAuth 2 password form, as used by the Authorize button of this documentation."""
    session = context.services.accounts.sign_in(form.username, SecretStr(form.password))
    body = AccessToken(access_token=session.token, expires_in=context.settings.session_minutes * 60)
    return body.model_dump()


@router.post("/auth/sign-out", summary="End the current session")
def sign_out(response: Response, context: UserContext) -> Message:
    context.services.accounts.sign_out()
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return Message(message="You are signed out.")


@router.get("/auth/session", summary="Show who is signed in")
def current_session(request: Request, context: UserContext) -> SessionView:
    token_ = request.cookies.get(SESSION_COOKIE) or request.headers["Authorization"].split()[-1]
    actor, session = context.services.accounts.authenticate(token_)
    return SessionView(
        pseudonym=actor.pseudonym,
        role=actor.role,
        expires_at=session.expires_at,
        csrf_token=session.csrf_token,
    )


@router.get("/profile", summary="Show the caller's own account")
def profile(context: UserContext) -> ProfileView:
    account = context.services.accounts.get(context.caller.account_id)
    return ProfileView.model_validate(account)


@router.post("/profile/password", summary="Change the caller's password")
def change_password(form: PasswordChange, context: UserContext) -> Message:
    context.services.accounts.change_password(form.current_password, form.new_password)
    return Message(message="Your password was changed. Other sessions were ended.")

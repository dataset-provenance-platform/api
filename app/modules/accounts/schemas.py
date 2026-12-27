import re
import uuid
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, SecretStr

from app.core.schemas import Body, Schema, UtcTime
from app.core.states import AccountState, Role
from app.core.text import text

_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]{2,}")


def _check_email(value: str) -> str:
    if not _EMAIL.fullmatch(value):
        raise ValueError("Enter a valid email address, such as name@example.com.")
    return value


def _check_password(value: SecretStr) -> SecretStr:
    password = value.get_secret_value()
    if not 8 <= len(password) <= 64:
        raise ValueError("Use 8 to 64 characters.")
    if not re.search(r"[^\W\d_]", password) or not re.search(r"\d", password):
        raise ValueError("Use at least one letter and one digit.")
    return value


Email = Annotated[text(3, 254), AfterValidator(_check_email)]
NewPassword = Annotated[SecretStr, AfterValidator(_check_password)]


class Registration(Body):
    full_name: text(2, 100)  # type: ignore[valid-type]
    email: Email
    password: NewPassword
    institution: text(0, 150) | None = None  # type: ignore[valid-type]
    role: Literal[Role.OWNER, Role.RESEARCHER]


class AdministratorCreation(Body):
    full_name: text(2, 100)  # type: ignore[valid-type]
    email: Email
    password: NewPassword
    institution: text(0, 150) | None = None  # type: ignore[valid-type]


class SignIn(Body):
    email: text(1, 254)  # type: ignore[valid-type]
    password: SecretStr = Field(max_length=200)


class PasswordChange(Body):
    current_password: SecretStr = Field(max_length=200)
    new_password: NewPassword


class Registered(Schema):
    pseudonym: str
    role: Role


class SessionView(Schema):
    pseudonym: str
    role: Role
    expires_at: UtcTime
    csrf_token: str


class AccessToken(Schema):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class ProfileView(Schema):
    """The caller's own account."""

    full_name: str
    email: str
    institution: str | None
    role: Role
    pseudonym: str
    created_at: UtcTime


class AccountView(Schema):
    """An account as seen by an Administrator."""

    id: uuid.UUID
    full_name: str
    email: str
    institution: str | None
    role: Role
    pseudonym: str
    state: AccountState
    state_reason: str | None
    locked_until: UtcTime | None
    created_at: UtcTime

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta

from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError

from app.core.context import Actor, Context
from app.core.errors import AppError, Conflict, Forbidden, NotFound, Unauthenticated, field_error
from app.core.pagination import paginate
from app.core.schemas import Page
from app.core.security import hash_password, new_token, token_hash, verify_password
from app.core.states import AccountState, Role, move
from app.modules.accounts.models import UserAccount, UserSession
from app.modules.accounts.repository import AccountRepository, normalize_email
from app.modules.accounts.schemas import AccountView, AdministratorCreation, Registration
from app.modules.audit.actions import Action


@dataclass(frozen=True)
class NewSession:
    token: str
    record: UserSession
    account: UserAccount


class AccountService:
    def __init__(self, context: Context) -> None:
        self._context = context
        self._accounts = AccountRepository(context.session)

    # Registration

    def register(self, form: Registration) -> UserAccount:
        """Create an Owner or Researcher account (FR-001a)."""
        return self._create(form, form.role)

    def create_administrator(self, form: AdministratorCreation) -> UserAccount:
        """Create an Administrator; only Administrators and the installer call this (FR-001b)."""
        account = self._create(form, Role.ADMIN)
        self._context.services.audit.record(Action.ACCOUNT_CREATE, target=account.pseudonym)
        return account

    def _create(self, form: Registration | AdministratorCreation, role: Role) -> UserAccount:
        taken = Conflict(
            "An account with this email already exists",
            code="email_taken",
            details=[{"field": "email", "message": "An account with this email already exists"}],
        )
        if self._accounts.by_email(form.email):
            raise taken
        now = self._context.now
        account = UserAccount(
            full_name=form.full_name,
            email=form.email,
            email_normalized=normalize_email(form.email),
            password_hash=hash_password(form.password.get_secret_value()),
            institution=form.institution or None,
            role=role,
            pseudonym=self._context.services.identity.assign_pseudonym(role),
            state=AccountState.ACTIVE,
            created_at=now,
            updated_at=now,
        )
        try:
            with self._context.session.begin_nested():
                self._context.session.add(account)
        except IntegrityError as error:
            raise taken from error
        return account

    # Sessions

    def sign_in(self, email: str, password: SecretStr) -> NewSession:
        """Check the credentials and open a 60-minute session (FR-004, FR-005, FR-009)."""
        account = self._accounts.by_email(email)
        if account and self._still_locked(account):
            self._refuse_sign_in(account, "Account locked", self._locked_error(account))
        if not verify_password(
            password.get_secret_value(), account.password_hash if account else None
        ):
            self._refuse_wrong_password(account)
        assert account is not None
        if account.state is AccountState.SUSPENDED:
            self._refuse_sign_in(
                account,
                "Account suspended",
                Forbidden("This account is suspended. Contact an Administrator.", code="suspended"),
            )
        now = self._context.now
        move(account, AccountState.ACTIVE)
        account.failed_sign_ins, account.locked_until = 0, None
        token = new_token()
        record = UserSession(
            id=uuid.uuid4(),
            account_id=account.id,
            token_hash=token_hash(token),
            csrf_token=new_token(),
            created_at=now,
            expires_at=now + timedelta(minutes=self._context.settings.session_minutes),
        )
        self._context.session.add(record)
        self._context.services.audit.record(Action.SIGN_IN, actor_pseudonym=account.pseudonym)
        return NewSession(token, record, account)

    def authenticate(self, token: str) -> tuple[Actor, UserSession]:
        """Resolve a token against the server-side session on every call (FR-006b, FR-007)."""
        found = self._accounts.session_by_hash(token_hash(token))
        if (
            found is None
            or not found[0].is_open(self._context.now)
            or found[1].state is AccountState.SUSPENDED
        ):
            raise Unauthenticated("Your session has ended. Sign in again.")
        record, account = found
        return Actor(account.id, account.role, account.pseudonym, record.id), record

    def sign_out(self) -> None:
        self._accounts.end_session(self._context.caller.session_id, self._context.now)
        self._context.services.audit.record(Action.SIGN_OUT)

    def change_password(self, current: SecretStr, new: SecretStr) -> None:
        """Change the password and end the account's other sessions (FR-008)."""
        account = self.get(self._context.caller.account_id)
        if not verify_password(current.get_secret_value(), account.password_hash):
            self._context.services.audit.record_refusal(Action.PASSWORD_CHANGE)
            raise field_error("currentPassword", "The current password is not correct.")
        account.password_hash = hash_password(new.get_secret_value())
        account.updated_at = self._context.now
        self._accounts.end_sessions(
            account.id, self._context.now, keep=self._context.caller.session_id
        )
        self._context.services.audit.record(Action.PASSWORD_CHANGE)

    def unlock_expired(self) -> None:
        for account in self._accounts.expired_locks(self._context.now):
            move(account, AccountState.ACTIVE)
            account.failed_sign_ins, account.locked_until = 0, None

    def _still_locked(self, account: UserAccount) -> bool:
        until = account.locked_until
        return (
            account.state is AccountState.LOCKED
            and until is not None
            and (self._context.now < until)
        )

    def _locked_error(self, account: UserAccount) -> Forbidden:
        assert account.locked_until is not None
        seconds = (account.locked_until - self._context.now).total_seconds()
        minutes = max(1, math.ceil(seconds / 60))
        unit = "minute" if minutes == 1 else "minutes"
        return Forbidden(
            f"This account is locked after too many failed sign-ins. Try again in {minutes} "
            f"{unit}, or contact an Administrator.",
            code="locked",
        )

    def _refuse_wrong_password(self, account: UserAccount | None) -> None:
        """Count the failure in its own transaction, because this one is rolled back."""
        if account and account.state is not AccountState.SUSPENDED:
            with self._context.separate() as separate:
                locked = AccountRepository(separate.session).get(account.id, lock=True)
                assert locked is not None
                now, settings = self._context.now, self._context.settings
                if locked.state is AccountState.LOCKED and not self._still_locked(locked):
                    move(locked, AccountState.ACTIVE)
                    locked.failed_sign_ins, locked.locked_until = 0, None
                locked.failed_sign_ins += 1
                if locked.failed_sign_ins >= settings.max_failed_sign_ins:
                    move(locked, AccountState.LOCKED)
                    locked.locked_until = now + timedelta(minutes=settings.lock_minutes)
        self._refuse_sign_in(
            account,
            "Incorrect email or password",
            Unauthenticated("Incorrect email or password", code="bad_credentials"),
        )

    def _refuse_sign_in(self, account: UserAccount | None, reason: str, error: AppError) -> None:
        self._context.services.audit.record_refusal(
            Action.SIGN_IN, reason=reason, actor_pseudonym=account.pseudonym if account else None
        )
        error.audited = True
        raise error

    # Lookups used by other features

    def get(self, account_id: uuid.UUID) -> UserAccount:
        account = self._accounts.get(account_id)
        if account is None:
            raise NotFound("This account does not exist.")
        return account

    def pseudonym(self, account_id: uuid.UUID) -> str:
        return self.get(account_id).pseudonym

    def find_by_pseudonym(self, pseudonym: str) -> UserAccount | None:
        return self._accounts.by_pseudonym(pseudonym)

    def is_suspended(self, account_id: uuid.UUID) -> bool:
        return self.get(account_id).state is AccountState.SUSPENDED

    def administrator_ids(self) -> Sequence[uuid.UUID]:
        return self._accounts.ids_with_role(Role.ADMIN)

    # Administration

    def search(
        self, term: str | None, role: Role | None, state: AccountState | None, page: int
    ) -> Page[AccountView]:
        rows, total = paginate(
            self._context.session, self._accounts.search(term, role, state), page
        )
        items = [AccountView.model_validate(account) for (account,) in rows]
        return Page(items=items, page=page, total=total)

    def suspend(self, account_id: uuid.UUID, reason: str) -> UserAccount:
        """Suspend an account and everything that depends on it (FR-112)."""
        services = self._context.services
        if account_id == self._context.caller.account_id:
            raise Conflict("You cannot suspend your own account.", code="own_account")
        account = self._accounts.get(account_id, lock=True)
        if account is None:
            raise NotFound("This account does not exist.")
        if account.state is AccountState.SUSPENDED:
            raise Conflict("This account is already suspended.", code="already_suspended")
        move(account, AccountState.SUSPENDED)
        account.state_reason, account.locked_until = reason, None
        account.failed_sign_ins, account.updated_at = 0, self._context.now
        self._accounts.end_sessions(account.id, self._context.now)
        if account.role is Role.RESEARCHER:
            services.jobs.cancel_all_of(account.id)
            services.requests.close_all_of(account.id)
        services.audit.record(Action.ACCOUNT_SUSPEND, target=account.pseudonym, reason=reason)
        return account

    def reactivate(self, account_id: uuid.UUID, reason: str) -> UserAccount:
        account = self._accounts.get(account_id, lock=True)
        if account is None:
            raise NotFound("This account does not exist.")
        if account.state is not AccountState.SUSPENDED:
            raise Conflict("This account is not suspended.", code="not_suspended")
        move(account, AccountState.ACTIVE)
        account.state_reason, account.updated_at = reason, self._context.now
        self._context.services.audit.record(
            Action.ACCOUNT_REACTIVATE, target=account.pseudonym, reason=reason
        )
        return account

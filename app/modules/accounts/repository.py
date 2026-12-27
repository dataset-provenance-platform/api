import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Select, or_, select, update
from sqlalchemy.orm import Session

from app.core.states import AccountState, Role
from app.core.text import like_pattern
from app.modules.accounts.models import UserAccount, UserSession


def normalize_email(email: str) -> str:
    return email.strip().casefold()


class AccountRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, account_id: uuid.UUID, *, lock: bool = False) -> UserAccount | None:
        return self._session.get(
            UserAccount, account_id, with_for_update=lock, populate_existing=lock
        )

    def by_email(self, email: str, *, lock: bool = False) -> UserAccount | None:
        query = select(UserAccount).where(UserAccount.email_normalized == normalize_email(email))
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        return self._session.scalar(query)

    def by_pseudonym(self, pseudonym: str) -> UserAccount | None:
        return self._session.scalar(select(UserAccount).where(UserAccount.pseudonym == pseudonym))

    def ids_with_role(self, role: Role) -> Sequence[uuid.UUID]:
        return self._session.scalars(
            select(UserAccount.id)
            .where(UserAccount.role == role)
            .where(UserAccount.state != AccountState.SUSPENDED)
        ).all()

    def expired_locks(self, now: datetime) -> Sequence[UserAccount]:
        return self._session.scalars(
            select(UserAccount)
            .where(UserAccount.state == AccountState.LOCKED)
            .where(UserAccount.locked_until <= now)
            .with_for_update(skip_locked=True)
        ).all()

    def search(
        self, term: str | None, role: Role | None, state: AccountState | None
    ) -> Select[tuple[UserAccount]]:
        query = select(UserAccount).order_by(UserAccount.created_at.desc(), UserAccount.id)
        if term and term.strip():
            pattern = like_pattern(term)
            fields = (UserAccount.full_name, UserAccount.email, UserAccount.pseudonym)
            query = query.where(or_(*(field.ilike(pattern) for field in fields)))
        if role:
            query = query.where(UserAccount.role == role)
        if state:
            query = query.where(UserAccount.state == state)
        return query

    def session_by_hash(self, token_hash: str) -> tuple[UserSession, UserAccount] | None:
        row = self._session.execute(
            select(UserSession, UserAccount)
            .join(UserAccount, UserAccount.id == UserSession.account_id)
            .where(UserSession.token_hash == token_hash)
        ).first()
        return (row[0], row[1]) if row else None

    def end_sessions(
        self, account_id: uuid.UUID, now: datetime, *, keep: uuid.UUID | None = None
    ) -> None:
        query = (
            update(UserSession)
            .where(UserSession.account_id == account_id)
            .where(UserSession.ended_at.is_(None))
            .values(ended_at=now)
        )
        if keep:
            query = query.where(UserSession.id != keep)
        self._session.execute(query)

    def end_session(self, session_id: uuid.UUID, now: datetime) -> None:
        self._session.execute(
            update(UserSession).where(UserSession.id == session_id).values(ended_at=now)
        )

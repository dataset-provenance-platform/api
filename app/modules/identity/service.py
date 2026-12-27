from app.core.context import Context
from app.core.errors import InternalError, NotFound
from app.core.security import new_pseudonym
from app.core.states import Role
from app.modules.audit.actions import Action
from app.modules.identity.schemas import IdentityView

PREFIXES = {Role.OWNER: "OWN", Role.RESEARCHER: "RES", Role.ADMIN: "ADM"}
MAX_ATTEMPTS = 5


class IdentityService:
    """The only place where a pseudonym is linked to a real identity (3.2.2)."""

    def __init__(self, context: Context) -> None:
        self._context = context

    def assign_pseudonym(self, role: Role) -> str:
        """A new pseudonym. Accounts are never deleted, so none is ever used twice (FR-011)."""
        accounts = self._context.services.accounts
        for _ in range(MAX_ATTEMPTS):
            pseudonym = new_pseudonym(PREFIXES[role])
            if accounts.find_by_pseudonym(pseudonym) is None:
                return pseudonym
        raise InternalError("A pseudonym could not be created. Try again.")

    def look_up(self, pseudonym: str, reason: str) -> IdentityView:
        """Reveal the account behind a pseudonym to an Administrator, with a trace (FR-017)."""
        pseudonym = pseudonym.strip().upper()
        services = self._context.services
        account = services.accounts.find_by_pseudonym(pseudonym)
        if account is None:
            services.audit.record_refusal(Action.IDENTITY_LOOKUP, target=pseudonym, reason=reason)
            raise NotFound("No account has this pseudonym.")
        services.audit.record(Action.IDENTITY_LOOKUP, target=pseudonym, reason=reason)
        return IdentityView(
            account_id=account.id,
            pseudonym=account.pseudonym,
            full_name=account.full_name,
            email=account.email,
            institution=account.institution,
            role=account.role,
            state=account.state,
            created_at=account.created_at,
        )

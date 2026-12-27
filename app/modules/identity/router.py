from fastapi import APIRouter

from app.core.http import AdminContext
from app.modules.identity.schemas import IdentityLookup, IdentityView

router = APIRouter(prefix="/admin/identity-lookup", tags=["Administration"])


@router.post("", summary="Find the account behind a pseudonym, with a recorded reason")
def look_up(form: IdentityLookup, context: AdminContext) -> IdentityView:
    return context.services.identity.look_up(form.pseudonym, form.reason)

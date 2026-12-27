import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.core.http import AdminContext, UserContext
from app.core.pagination import PageNumber
from app.core.schemas import Page
from app.modules.provenance.schemas import (
    ChainCheck,
    RecordFilter,
    RecordView,
    Timeline,
    Verification,
)

router = APIRouter(tags=["Provenance"])


@router.get("/provenance/{dataset_id}", summary="Show the on-chain history of a dataset")
def timeline(dataset_id: uuid.UUID, context: UserContext, page: PageNumber = 1) -> Timeline:
    return context.services.provenance.timeline(dataset_id, page)


@router.post("/provenance/{dataset_id}/verify", summary="Compare stored data with the blockchain")
def verify(dataset_id: uuid.UUID, context: UserContext) -> Verification:
    return context.services.provenance.verify(dataset_id)


class RecordQuery(RecordFilter):
    page: PageNumber = 1


@router.get("/admin/blockchain-records", summary="List blockchain records")
def records(query: Annotated[RecordQuery, Query()], context: AdminContext) -> Page[RecordView]:
    return context.services.provenance.records(query, query.page)


@router.post("/admin/blockchain-records/{record_id}/retry", summary="Retry a Failed transaction")
def retry(record_id: uuid.UUID, context: AdminContext) -> RecordView:
    provenance = context.services.provenance
    return provenance.record_view(provenance.retry(record_id))


@router.post("/admin/blockchain-check", summary="Compare all records with the blockchain")
def compare(context: AdminContext) -> ChainCheck:
    return context.services.provenance.compare_with_chain()

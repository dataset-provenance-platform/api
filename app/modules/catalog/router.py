import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.core.http import UserContext
from app.core.schemas import Page
from app.modules.catalog.schemas import (
    CatalogDataset,
    CatalogFilters,
    CatalogItem,
    CatalogQuery,
)

router = APIRouter(prefix="/catalog", tags=["Catalog"])


@router.get("", summary="Search Active datasets")
def search(query: Annotated[CatalogQuery, Query()], context: UserContext) -> Page[CatalogItem]:
    return context.services.catalog.search(query)


@router.get("/filters", summary="List the values of the search filters")
def filters(context: UserContext) -> CatalogFilters:
    return context.services.catalog.filters()


@router.get("/{dataset_id}", summary="Show a dataset and its license")
def dataset(dataset_id: uuid.UUID, context: UserContext) -> CatalogDataset:
    return context.services.catalog.dataset(dataset_id)

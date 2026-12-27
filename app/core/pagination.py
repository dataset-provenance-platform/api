from typing import Annotated, Any

from fastapi import Query
from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.schemas import PAGE_SIZE

PageNumber = Annotated[int, Query(ge=1, le=10_000, description="Page number, 20 items per page")]


def paginate(session: Session, statement: Select[Any], page: int) -> tuple[list[Any], int]:
    """Return one page of rows and the total number of rows."""
    total = session.scalar(select(func.count()).select_from(statement.order_by(None).subquery()))
    rows = session.execute(statement.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)).all()
    return list(rows), total or 0

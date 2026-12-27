from typing import Any

from sqlalchemy import Boolean, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, Timestamp


class SubjectArea(Base):
    __tablename__ = "subject_area"

    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp]


class PlatformSetting(Base):
    """A value an Administrator can change while the platform runs."""

    __tablename__ = "platform_setting"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[Timestamp]


class ServiceHealth(Base):
    """The latest health check of a component, written by the worker (FR-117)."""

    __tablename__ = "service_health"

    component: Mapped[str] = mapped_column(String(40), primary_key=True)
    reachable: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    checked_at: Mapped[Timestamp]

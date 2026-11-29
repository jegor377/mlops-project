from __future__ import annotations

import enum
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import String, Integer, Boolean

from src.ml_server.models.base import Base


class PlanName(str, enum.Enum):
    """Canonical plan identifiers — used instead of raw string literals."""

    free = "free"
    pro = "pro"
    enterprise = "enterprise"


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    # PlanName enum value: "free" | "pro" | "enterprise"
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    stripe_price_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # None = unlimited; 0 = no access
    api_quota: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pat_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # cents (USD); 0 for Free, None - undefined price
    price_amount: Mapped[int] = mapped_column(
        Integer, nullable=True, default=0
    )
    requires_sales_contact: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    is_self_serve: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

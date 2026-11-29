from __future__ import annotations

import enum
from datetime import datetime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, ForeignKey, DateTime, Enum, func

from src.ml_server.models.base import Base
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.ml_server.models.plan import Plan
    from src.ml_server.models.user import User


class CheckoutStatus(str, enum.Enum):
    pending = "pending"
    completed = "completed"
    canceled = "canceled"
    expired = "expired"


class CheckoutSession(Base):
    __tablename__ = "checkout_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stripe_session_id: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False, index=True
    )
    checkout_url: Mapped[str] = mapped_column(String(2048), nullable=False, default="")
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"), nullable=False)
    status: Mapped[CheckoutStatus] = mapped_column(
        Enum(CheckoutStatus), nullable=False, default=CheckoutStatus.pending
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    plan: Mapped["Plan"] = relationship("Plan")
    user: Mapped["User"] = relationship("User")

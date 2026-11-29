from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Annotated

from src.ml_server.dependencies.current_user import get_current_user
from src.ml_server.dependencies.db import get_session
from src.ml_server.models.plan import Plan
from src.ml_server.models.user import User
from src.ml_server.services.billing import BillingService


async def get_effective_plan(
    session: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> Plan:
    """
    Dependency to resolve the effective plan for the current user.
    Returns the user's current plan if they have an active subscription,
    or the Free plan if they have no subscription or an inactive subscription.
    """
    billing_service = BillingService()
    return await billing_service.get_effective_plan(session, current_user.id)

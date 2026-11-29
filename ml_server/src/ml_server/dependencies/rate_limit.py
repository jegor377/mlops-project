# dependencies/rate_limit.py
from __future__ import annotations

from datetime import timezone, datetime, timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from src.ml_server.models.pat import PersonalAccessToken
from src.ml_server.dependencies.pat_token import get_pat
from src.ml_server.dependencies.settings import get_settings
from src.ml_server.dependencies.db import get_session
from src.ml_server.conf.settings import Settings
from src.ml_server.services.billing import BillingService


def _redis(request: Request) -> Redis:
    return request.app.state.redis


def _next_midnight() -> datetime:
    now = datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return tomorrow


def first_day_of_next_month() -> datetime:
    now = datetime.now(timezone.utc)

    if now.month == 12:
        next_month = 1
        next_year = now.year + 1
    else:
        next_month = now.month + 1
        next_year = now.year

    return datetime(
        year=next_year,
        month=next_month,
        day=1,
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
        tzinfo=timezone.utc
    )


async def check_rate_limit(
    pat: Annotated[PersonalAccessToken, Depends(get_pat(scopes=["inference:basic"]))],
    settings: Annotated[Settings, Depends(get_settings)],
    session: Annotated[AsyncSession, Depends(get_session)],
    request: Request,
) -> PersonalAccessToken:
    """
    Enforce monthly per-plan quota via Redis.

    - Maintains daily rt:{user_id} counter for stats endpoint
    - Enforces monthly rtm:{user_id} quota against user's effective_plan.api_quota
    - If api_quota is None (unlimited), skips the quota check
    - Uses atomic Redis pipeline: INCR then compare (intentional over-count by 1 at boundary)
    - Attaches rl_count / rl_remaining / rl_limit to request.state for response headers
    """
    redis: Redis = _redis(request)
    daily_limit: int = settings.daily_request_limit

    # Resolve the user's effective plan via billing service
    billing_service = BillingService()
    effective_plan = await billing_service.get_effective_plan(session, pat.user_id)

    # If plan has no quota (unlimited), set to a large value to avoid rejection
    # but still track it for compatibility with existing stats tracking
    monthly_quota = effective_plan.api_quota if effective_plan.api_quota is not None else 2**31 - 1

    # Atomic pipeline: INCR daily and monthly counters
    pipe = redis.pipeline()

    requests_today_key = f"rt:{pat.user_id}"
    pipe.incr(requests_today_key)
    pipe.expireat(requests_today_key, _next_midnight())

    requests_this_month_key = f"rtm:{pat.user_id}"
    pipe.incr(requests_this_month_key)
    pipe.expireat(requests_this_month_key, first_day_of_next_month())

    daily_count, _, monthly_count, _ = await pipe.execute()

    # Attach stats for response headers (daily stats for compatibility)
    daily_remaining = max(0, daily_limit - daily_count)
    request.state.rl_count = daily_count
    request.state.rl_remaining = daily_remaining
    request.state.rl_limit = daily_limit

    # Check monthly quota (intentional: INCR first, then compare)
    # If we exceed quota, the request itself is still counted (over-count by 1)
    if effective_plan.api_quota is not None and monthly_count > monthly_quota:
        next_month_ts = int(first_day_of_next_month().timestamp())
        raise HTTPException(
            status_code=429,
            detail="Monthly API quota exceeded. Resets on first day of next month.",
            headers={
                "X-RateLimit-Limit": str(monthly_quota),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(next_month_ts),
                "Retry-After": str(next_month_ts - int(datetime.now(timezone.utc).timestamp())),
            },
        )

    return pat

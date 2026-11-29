"""Property-based tests for subscription billing using Hypothesis.

Feature: scrum-2-subscriptions
Each test below implements one correctness property from design.md.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from hypothesis import HealthCheck, given, settings, strategies as st
from sqlalchemy import select

from src.ml_server.dependencies.rate_limit import (
    check_rate_limit,
    first_day_of_next_month,
)
from src.ml_server.models.checkout_session import CheckoutSession
from src.ml_server.models.plan import Plan, PlanName
from src.ml_server.models.stripe_event import StripeEvent
from src.ml_server.models.subscription import Subscription, SubscriptionStatus
from src.ml_server.schemas.billing import PlanResponse
from src.ml_server.services.billing import BillingService, PAID_ACCESS_STATUSES
from src.ml_server.services.stripe_client import StripeClient
from src.tests.conftest import (
    make_classic_user,
    make_pat,
    make_session,
    make_subscription,
)


_ids = itertools.count(1)


def unique_email() -> str:
    return f"property-{next(_ids)}@example.com"


def plan_named(plans, name: PlanName) -> Plan:
    return next(plan for plan in plans if plan.name == name)


def stripe_event(event_id: str, event_type: str, obj: dict) -> MagicMock:
    event = MagicMock()
    event.id = event_id
    event.type = event_type
    event.data = {"object": obj}
    return event


def sign_body(payload: bytes, secret: str) -> str:
    timestamp = int(time.time())
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={digest}"


# Feature: scrum-2-subscriptions, Property 1: Plan serialization round-trip
# **Validates: Requirements 1.2**
@given(
    name=st.sampled_from(["free", "pro", "enterprise"]),
    display_name=st.text(min_size=1, max_size=100),
    stripe_price_id=st.one_of(st.none(), st.text(min_size=1, max_size=255)),
    api_quota=st.one_of(st.none(), st.integers(min_value=0, max_value=100000)),
    pat_limit=st.one_of(st.none(), st.integers(min_value=0, max_value=100)),
    price_amount=st.integers(min_value=0, max_value=100000),
    is_self_serve=st.booleans(),
    requires_sales_contact=st.booleans(),
)
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_plan_serialization_roundtrip(
    name: str,
    display_name: str,
    stripe_price_id: str | None,
    api_quota: int | None,
    pat_limit: int | None,
    price_amount: int,
    is_self_serve: bool,
    requires_sales_contact: bool,
) -> None:
    plan = Plan(
        id=1,
        name=name,
        display_name=display_name,
        stripe_price_id=stripe_price_id,
        api_quota=api_quota,
        pat_limit=pat_limit,
        price_amount=price_amount,
        is_self_serve=is_self_serve,
        requires_sales_contact=requires_sales_contact,
    )

    response = PlanResponse.model_validate(plan)

    assert response.id == plan.id
    assert response.name == plan.name
    assert response.display_name == plan.display_name
    assert response.api_quota == plan.api_quota
    assert response.pat_limit == plan.pat_limit
    assert response.price_amount == plan.price_amount
    assert response.is_self_serve == plan.is_self_serve
    assert response.requires_sales_contact == plan.requires_sales_contact


# Feature: scrum-2-subscriptions, Property 2: Effective plan is Free for any
# non-paid-access status
# **Validates: Requirements 9.1, 9.2, 9.3, 9.4, 9.5, 9.6**
@given(
    status=st.one_of(
        st.none(),
        st.sampled_from(
            [status for status in SubscriptionStatus if status not in PAID_ACCESS_STATUSES]
        ),
    ),
    plan_name=st.sampled_from([PlanName.pro, PlanName.enterprise]),
)
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_effective_plan_is_free_for_non_paid_status(
    status: SubscriptionStatus | None, plan_name: PlanName, db_session, seed_plans
) -> None:
    user = await make_classic_user(db_session, email=unique_email())
    subscribed_plan = plan_named(seed_plans, plan_name)
    await make_subscription(db_session, user, subscribed_plan, status=status)
    await db_session.commit()

    effective_plan = await BillingService().get_effective_plan(db_session, user.id)

    assert effective_plan.name == PlanName.free
    assert effective_plan.id == plan_named(seed_plans, PlanName.free).id


# Feature: scrum-2-subscriptions, Property 3: cancel_at_period_end does not
# downgrade effective plan
# **Validates: Requirements 8.4**
@given(
    status=st.sampled_from(sorted(PAID_ACCESS_STATUSES, key=lambda item: item.value)),
    cancel_at_period_end=st.booleans(),
    plan_name=st.sampled_from([PlanName.pro, PlanName.enterprise]),
)
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_cancel_at_period_end_preserves_effective_plan(
    status: SubscriptionStatus,
    cancel_at_period_end: bool,
    plan_name: PlanName,
    db_session,
    seed_plans,
) -> None:
    user = await make_classic_user(db_session, email=unique_email())
    subscribed_plan = plan_named(seed_plans, plan_name)
    await make_subscription(
        db_session,
        user,
        subscribed_plan,
        status=status,
        cancel_at_period_end=cancel_at_period_end,
    )
    await db_session.commit()

    effective_plan = await BillingService().get_effective_plan(db_session, user.id)

    assert effective_plan.id == subscribed_plan.id
    assert effective_plan.name == plan_name
    assert effective_plan.name != PlanName.free


# Feature: scrum-2-subscriptions, Property 4: Monthly quota enforcement
# **Validates: Requirements 10.3, 10.4**
@given(quota=st.integers(min_value=0, max_value=1000))
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_monthly_quota_enforcement_returns_429_with_retry_after(
    quota: int, db_session, seed_plans, app, test_settings
) -> None:
    user = await make_classic_user(db_session, email=unique_email())
    pro_plan = plan_named(seed_plans, PlanName.pro)
    pro_plan.api_quota = quota
    await make_subscription(
        db_session, user, pro_plan, status=SubscriptionStatus.active
    )
    await db_session.commit()
    await app.state.redis.set(f"rtm:{user.id}", quota)
    request = MagicMock()
    request.app.state.redis = app.state.redis

    with pytest.raises(HTTPException) as exc_info:
        await check_rate_limit(
            pat=SimpleNamespace(user_id=user.id),
            settings=test_settings,
            session=db_session,
            request=request,
        )

    error = exc_info.value
    assert error.status_code == 429
    assert error.headers["X-RateLimit-Limit"] == str(quota)
    assert error.headers["X-RateLimit-Remaining"] == "0"
    expected_retry_after = int(first_day_of_next_month().timestamp()) - int(
        datetime.now(timezone.utc).timestamp()
    )
    assert abs(int(error.headers["Retry-After"]) - expected_retry_after) <= 2


# Feature: scrum-2-subscriptions, Property 5: PAT limit enforcement
# **Validates: Requirements 10.5, 10.6**
@given(pat_limit=st.integers(min_value=0, max_value=5))
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_pat_limit_enforcement_returns_400_at_limit(
    pat_limit: int, client, db_session, seed_plans
) -> None:
    user = await make_classic_user(db_session, email=unique_email())
    us = await make_session(db_session, user)
    client.cookies.set("session", us.token)
    free_plan = plan_named(seed_plans, PlanName.free)
    free_plan.pat_limit = pat_limit
    await db_session.commit()
    for index in range(pat_limit):
        await make_pat(db_session, user, name=f"Existing {index}")
    body = {"name": "One too many", "scopes": ["inference:basic"]}

    with patch(
        "src.ml_server.routes.pat.send_pat_creation_email", new_callable=AsyncMock
    ) as mock_send:
        response = await client.post("/api/tokens", json=body)

    assert response.status_code == 400
    assert response.json()["detail"] == (
        f"PAT limit reached ({pat_limit}/{pat_limit}) for your Free plan."
    )
    mock_send.assert_not_awaited()


# Feature: scrum-2-subscriptions, Property 6: Webhook idempotency
# **Validates: Requirements 5.9**
@given(
    event_suffix=st.text(
        min_size=1, max_size=40, alphabet=st.characters(whitelist_categories=("L", "N"))
    ),
    status=st.sampled_from(["active", "trialing"]),
    period_start=st.integers(min_value=1600000000, max_value=1800000000),
)
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_webhook_idempotency(
    event_suffix: str, status: str, period_start: int, db_session, seed_plans
) -> None:
    user = await make_classic_user(db_session, email=unique_email())
    event_id = f"evt_{next(_ids)}_{event_suffix}"
    event = stripe_event(
        event_id,
        "customer.subscription.created",
        {
            "id": f"sub_{next(_ids)}",
            "customer": f"cus_{next(_ids)}",
            "status": status,
            "current_period_start": period_start,
            "current_period_end": period_start + 86400,
            "metadata": {"user_id": str(user.id)},
        },
    )
    service = BillingService()

    await service.handle_webhook_event(db_session, event)
    event.data["object"]["status"] = "canceled"
    await service.handle_webhook_event(db_session, event)

    subscription = (
        await db_session.execute(
            select(Subscription).where(Subscription.user_id == user.id)
        )
    ).scalar_one()
    assert subscription.status == SubscriptionStatus(status)
    events = (
        await db_session.execute(
            select(StripeEvent).where(StripeEvent.stripe_event_id == event_id)
        )
    ).scalars().all()
    assert len(events) == 1
    assert events[0].event_type == "customer.subscription.created"


# Feature: scrum-2-subscriptions, Property 7: Invalid HMAC signature always
# rejected
# **Validates: Requirements 5.2, 5.3**
@given(body=st.text(max_size=200))
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_invalid_hmac_signature_is_always_rejected(body: str, client, db_session):
    payload = body.encode()
    header = sign_body(payload, "whsec_definitely_wrong")

    response = await client.post(
        "/api/webhooks/stripe",
        content=payload,
        headers={"stripe-signature": header},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid signature"
    events = (await db_session.execute(select(StripeEvent))).scalars().all()
    assert events == []


# Feature: scrum-2-subscriptions, Property 8: Webhook event parsing preserves
# all fields
# **Validates: Requirements 13.1, 13.2, 13.3**
@given(
    event_id=st.text(
        min_size=1, max_size=50, alphabet=st.characters(whitelist_categories=("L", "N"))
    ),
    event_type=st.sampled_from(
        [
            "checkout.session.completed",
            "customer.subscription.created",
            "customer.subscription.updated",
            "customer.subscription.deleted",
            "invoice.payment_failed",
        ]
    ),
    object_id=st.text(min_size=1, max_size=50),
    customer_id=st.text(min_size=1, max_size=50),
)
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_webhook_event_parsing_preserves_all_fields(
    event_id: str,
    event_type: str,
    object_id: str,
    customer_id: str,
    test_settings,
) -> None:
    obj = {"id": object_id, "customer": customer_id}
    payload = json.dumps(
        {"id": event_id, "type": event_type, "data": {"object": obj}}
    ).encode()
    secret = test_settings.stripe.webhook_secret.get_secret_value()
    client = StripeClient(api_key="sk_test_key")

    event = client.construct_webhook_event(payload, sign_body(payload, secret), secret)

    assert event.id == event_id
    assert event.type == event_type
    assert event.data["object"].to_dict() == obj


# Feature: scrum-2-subscriptions, Property 9: Contact sales validation rejects
# any empty field
# **Validates: Requirements 11.3**
@given(
    field=st.sampled_from(["name", "email", "company", "message"]),
    blank=st.one_of(st.just(""), st.text(alphabet=" \t\n", min_size=1, max_size=5)),
)
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_contact_sales_validation_rejects_empty_fields(
    field: str, blank: str, client, db_session
) -> None:
    user = await make_classic_user(db_session, email=unique_email())
    us = await make_session(db_session, user)
    client.cookies.set("session", us.token)
    body = {
        "name": "Alice",
        "email": "alice@example.com",
        "company": "Acme",
        "message": "Custom SLA required",
        field: blank,
    }

    with patch(
        "src.ml_server.routes.billing.send_sales_inquiry_email",
        new_callable=AsyncMock,
    ) as mock_send:
        response = await client.post("/api/billing/contact-sales", json=body)

    assert response.status_code == 422
    mock_send.assert_not_awaited()
    checkouts = (await db_session.execute(select(CheckoutSession))).scalars().all()
    assert checkouts == []


# Feature: scrum-2-subscriptions, Property 10: Checkout URL construction
# **Validates: Requirements 3.3, 3.5, 3.6**
@given(
    hostname=st.from_regex(r"https://example[0-9]{1,3}\.com", fullmatch=True)
)
@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_checkout_url_construction(
    hostname: str, db_session, seed_plans, test_settings
) -> None:
    user = await make_classic_user(db_session, email=unique_email())
    settings = test_settings.model_copy(update={"frontend_hostname": hostname})
    stripe_session_id = f"cs_property_{next(_ids)}"
    stripe_client = AsyncMock()
    stripe_client.create_checkout_session.return_value = MagicMock(
        id=stripe_session_id,
        url=f"https://checkout.stripe.com/{stripe_session_id}",
    )

    await BillingService().create_checkout_session(
        db_session, user.id, stripe_client, settings
    )

    kwargs = stripe_client.create_checkout_session.await_args.kwargs
    assert kwargs["success_url"] == (
        f"{hostname}/dashboard?billing_status=success&tab=billing"
    )
    assert kwargs["cancel_url"] == (
        f"{hostname}/dashboard?billing_status=cancelled&tab=billing"
    )

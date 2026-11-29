"""Integration tests for the billing REST endpoints."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import stripe
from pydantic import SecretStr
from sqlalchemy import select

from src.ml_server.dependencies.settings import get_settings
from src.ml_server.models.checkout_session import CheckoutSession, CheckoutStatus
from src.ml_server.models.plan import PlanName
from src.ml_server.models.subscription import SubscriptionStatus
from src.tests.conftest import (
    make_classic_user,
    make_session,
    make_subscription,
)


async def authenticated_user(client, db_session, email="billing@example.com"):
    user = await make_classic_user(db_session, email=email)
    us = await make_session(db_session, user)
    client.cookies.set("session", us.token)
    return user


def mock_stripe_client(**overrides):
    client = MagicMock()
    client.create_checkout_session = AsyncMock(
        return_value=MagicMock(
            id="cs_test_new", url="https://checkout.stripe.com/cs_test_new"
        )
    )
    client.cancel_subscription_at_period_end = AsyncMock()
    client.reactivate_subscription = AsyncMock()
    for name, value in overrides.items():
        setattr(client, name, value)
    return client


class TestPlansAndSubscriptionRoutes:
    async def test_plans_endpoint_is_public(self, client, db_session, seed_plans):
        response = await client.get("/api/billing/plans")

        assert response.status_code == 200
        plans = response.json()
        assert {plan["name"] for plan in plans} == {"free", "pro", "enterprise"}
        free_plan = next(plan for plan in plans if plan["name"] == "free")
        pro_plan = next(plan for plan in plans if plan["name"] == "pro")
        enterprise = next(plan for plan in plans if plan["name"] == "enterprise")
        assert free_plan["price_amount"] == 0
        assert free_plan["api_quota"] == 1000
        assert free_plan["pat_limit"] == 2
        assert pro_plan["is_self_serve"] is True
        assert pro_plan["price_amount"] == 2900
        assert enterprise["requires_sales_contact"] is True
        assert enterprise["api_quota"] is None

    async def test_subscription_endpoint_returns_free_for_new_user(
        self, client, db_session, seed_plans
    ):
        await authenticated_user(client, db_session)

        response = await client.get("/api/billing/subscription")

        assert response.status_code == 200
        data = response.json()
        assert data["plan"]["name"] == "free"
        assert data["effective_plan"]["name"] == "free"
        assert data["status"] is None
        assert data["current_period_start"] is None
        assert data["scheduled_cancellation_date"] is None
        assert data["pending_checkout"] is None

    async def test_subscription_endpoint_returns_pending_checkout(
        self, client, db_session, seed_plans
    ):
        user = await authenticated_user(client, db_session)
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        checkout = CheckoutSession(
            user_id=user.id,
            stripe_session_id="cs_pending",
            checkout_url="https://checkout.stripe.com/pay/cs_pending",
            plan_id=pro_plan.id,
            status=CheckoutStatus.pending,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=6),
        )
        db_session.add(checkout)
        await db_session.commit()
        await db_session.refresh(checkout)

        response = await client.get("/api/billing/subscription")

        assert response.status_code == 200
        pending = response.json()["pending_checkout"]
        assert pending["stripe_session_id"] == "cs_pending"
        assert pending["plan_name"] == "pro"
        assert datetime.fromisoformat(
            pending["created_at"].replace("Z", "+00:00")
        ) == checkout.created_at

    async def test_subscription_endpoint_returns_period_and_cancel_date(
        self, client, db_session, seed_plans
    ):
        user = await authenticated_user(client, db_session)
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        period_start = datetime.now(timezone.utc) - timedelta(days=1)
        period_end = datetime.now(timezone.utc) + timedelta(days=29)
        await make_subscription(
            db_session,
            user,
            pro_plan,
            status=SubscriptionStatus.active,
            stripe_subscription_id="sub_active",
            current_period_start=period_start,
            current_period_end=period_end,
            cancel_at_period_end=True,
        )
        await db_session.commit()

        response = await client.get("/api/billing/subscription")

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "active"
        assert data["plan"]["name"] == "pro"
        assert data["effective_plan"]["name"] == "pro"
        assert data["cancel_at_period_end"] is True
        assert datetime.fromisoformat(data["scheduled_cancellation_date"]) == period_end


class TestCheckoutRoutes:
    async def test_checkout_creates_pending_session(
        self, client, db_session, seed_plans
    ):
        user = await authenticated_user(client, db_session)
        stripe_client = mock_stripe_client()

        with patch(
            "src.ml_server.routes.billing.StripeClient", return_value=stripe_client
        ):
            response = await client.post("/api/billing/checkout", json={})

        assert response.status_code == 200
        assert response.json()["checkout_url"] == (
            "https://checkout.stripe.com/cs_test_new"
        )
        kwargs = stripe_client.create_checkout_session.await_args.kwargs
        assert kwargs["metadata"] == {"user_id": str(user.id)}
        checkout = (await db_session.execute(select(CheckoutSession))).scalar_one()
        assert checkout.user_id == user.id
        assert checkout.checkout_url == "https://checkout.stripe.com/cs_test_new"
        assert checkout.status == CheckoutStatus.pending

    async def test_checkout_resumes_existing_pending_session(
        self, client, db_session, seed_plans
    ):
        user = await authenticated_user(client, db_session)
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        db_session.add(
            CheckoutSession(
                user_id=user.id,
                stripe_session_id="cs_existing",
                checkout_url="https://checkout.stripe.com/pay/cs_existing",
                plan_id=pro_plan.id,
                status=CheckoutStatus.pending,
                expires_at=datetime.now(timezone.utc) + timedelta(hours=6),
            )
        )
        await db_session.commit()
        stripe_client = mock_stripe_client()

        with patch(
            "src.ml_server.routes.billing.StripeClient", return_value=stripe_client
        ):
            response = await client.post("/api/billing/checkout", json={})

        assert response.status_code == 200
        assert response.json()["checkout_url"] == (
            "https://checkout.stripe.com/pay/cs_existing"
        )
        stripe_client.create_checkout_session.assert_not_awaited()

    async def test_checkout_rejects_paid_user(self, client, db_session, seed_plans):
        user = await authenticated_user(client, db_session)
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        await make_subscription(
            db_session, user, pro_plan, status=SubscriptionStatus.active
        )
        await db_session.commit()

        response = await client.post("/api/billing/checkout", json={})

        assert response.status_code == 400
        assert response.json()["detail"] == "Already on Pro or Enterprise plan."

    async def test_checkout_returns_503_when_stripe_is_misconfigured(
        self, client, db_session, seed_plans, app, test_settings
    ):
        await authenticated_user(client, db_session)
        misconfigured = test_settings.model_copy(
            update={
                "stripe": test_settings.stripe.model_copy(
                    update={"secret_key": SecretStr("")}
                )
            }
        )
        app.dependency_overrides[get_settings] = lambda: misconfigured

        response = await client.post("/api/billing/checkout", json={})

        assert response.status_code == 503
        assert response.json()["detail"] == (
            "Stripe payment processing is not available. Please contact support."
        )

    async def test_checkout_returns_503_on_connection_error(
        self, client, db_session, seed_plans
    ):
        await authenticated_user(client, db_session)
        stripe_client = mock_stripe_client(
            create_checkout_session=AsyncMock(
                side_effect=stripe.APIConnectionError("Stripe is down")
            )
        )

        with patch(
            "src.ml_server.routes.billing.StripeClient", return_value=stripe_client
        ):
            response = await client.post("/api/billing/checkout", json={})

        assert response.status_code == 503
        assert response.json()["detail"] == (
            "Unable to connect to payment processor. Please try again later."
        )
        checkouts = (await db_session.execute(select(CheckoutSession))).scalars().all()
        assert checkouts == []

    async def test_delete_checkout_returns_204_and_removes_row(
        self, client, db_session, seed_plans
    ):
        user = await authenticated_user(client, db_session)
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        db_session.add(
            CheckoutSession(
                user_id=user.id,
                stripe_session_id="cs_to_delete",
                checkout_url="https://checkout.stripe.com/pay/cs_to_delete",
                plan_id=pro_plan.id,
                status=CheckoutStatus.pending,
                expires_at=datetime.now(timezone.utc) + timedelta(hours=6),
            )
        )
        await db_session.commit()

        response = await client.delete("/api/billing/checkout")

        assert response.status_code == 204
        assert response.content == b""
        checkouts = (await db_session.execute(select(CheckoutSession))).scalars().all()
        assert checkouts == []


class TestCancellationRoutes:
    async def test_cancel_schedules_cancellation(
        self, client, db_session, seed_plans
    ):
        user = await authenticated_user(client, db_session)
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        period_end = datetime.now(timezone.utc) + timedelta(days=30)
        subscription = await make_subscription(
            db_session,
            user,
            pro_plan,
            status=SubscriptionStatus.active,
            stripe_subscription_id="sub_cancel",
            current_period_end=period_end,
        )
        await db_session.commit()
        stripe_client = mock_stripe_client()

        with patch(
            "src.ml_server.routes.billing.StripeClient", return_value=stripe_client
        ):
            response = await client.post("/api/billing/cancel", json={})

        assert response.status_code == 200
        assert response.json()["scheduled_cancellation_date"] == period_end.isoformat()
        stripe_client.cancel_subscription_at_period_end.assert_awaited_once_with(
            "sub_cancel"
        )
        await db_session.refresh(subscription)
        assert subscription.cancel_at_period_end is True

    async def test_cancel_without_subscription_returns_400(
        self, client, db_session, seed_plans
    ):
        await authenticated_user(client, db_session)

        response = await client.post("/api/billing/cancel", json={})

        assert response.status_code == 400
        assert response.json()["detail"] == "No active subscription to cancel."

    async def test_reactivate_returns_204_and_clears_flag(
        self, client, db_session, seed_plans
    ):
        user = await authenticated_user(client, db_session)
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        subscription = await make_subscription(
            db_session,
            user,
            pro_plan,
            status=SubscriptionStatus.active,
            stripe_subscription_id="sub_reactivate",
            cancel_at_period_end=True,
        )
        await db_session.commit()
        stripe_client = mock_stripe_client()

        with patch(
            "src.ml_server.routes.billing.StripeClient", return_value=stripe_client
        ):
            response = await client.post("/api/billing/reactivate", json={})

        assert response.status_code == 204
        assert response.content == b""
        stripe_client.reactivate_subscription.assert_awaited_once_with("sub_reactivate")
        await db_session.refresh(subscription)
        assert subscription.cancel_at_period_end is False

    async def test_reactivate_without_pending_cancellation_returns_400(
        self, client, db_session, seed_plans
    ):
        user = await authenticated_user(client, db_session)
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        await make_subscription(
            db_session, user, pro_plan, status=SubscriptionStatus.active
        )
        await db_session.commit()

        response = await client.post("/api/billing/reactivate", json={})

        assert response.status_code == 400
        assert response.json()["detail"] == (
            "Subscription is not in a cancellable-pending state."
        )


class TestContactSalesAndAuth:
    async def test_contact_sales_sends_email_without_checkout(
        self, client, db_session, seed_plans, test_settings
    ):
        await authenticated_user(client, db_session)
        body = {
            "name": "Alice Smith",
            "email": "alice@example.com",
            "company": "Acme Corp",
            "message": "We need custom SLAs",
        }

        with patch(
            "src.ml_server.routes.billing.send_sales_inquiry_email",
            new_callable=AsyncMock,
        ) as mock_send:
            response = await client.post("/api/billing/contact-sales", json=body)

        assert response.status_code == 204
        assert response.content == b""
        mock_send.assert_awaited_once_with(
            name=body["name"],
            email=body["email"],
            company=body["company"],
            message=body["message"],
            settings=test_settings,
        )
        checkouts = (await db_session.execute(select(CheckoutSession))).scalars().all()
        assert checkouts == []

    async def test_contact_sales_rejects_blank_fields(
        self, client, db_session, seed_plans
    ):
        await authenticated_user(client, db_session)
        body = {
            "name": "Alice",
            "email": "alice@example.com",
            "company": "   ",
            "message": "Hello",
        }

        with patch(
            "src.ml_server.routes.billing.send_sales_inquiry_email",
            new_callable=AsyncMock,
        ) as mock_send:
            response = await client.post("/api/billing/contact-sales", json=body)

        assert response.status_code == 422
        mock_send.assert_not_awaited()

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/api/billing/subscription"),
            ("POST", "/api/billing/checkout"),
            ("DELETE", "/api/billing/checkout"),
            ("POST", "/api/billing/cancel"),
            ("POST", "/api/billing/reactivate"),
            ("POST", "/api/billing/contact-sales"),
        ],
    )
    async def test_billing_actions_require_authentication(
        self, client, db_session, seed_plans, method, path
    ):
        kwargs = {"json": {}} if method == "POST" else {}
        response = await client.request(method, path, **kwargs)

        assert response.status_code == 401
        assert response.json()["detail"] == "Not authenticated"

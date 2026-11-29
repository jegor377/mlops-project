"""Integration tests for the Stripe webhook endpoint."""

import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from src.ml_server.models.checkout_session import CheckoutSession, CheckoutStatus
from src.ml_server.models.plan import PlanName
from src.ml_server.models.stripe_event import StripeEvent
from src.ml_server.models.subscription import Subscription, SubscriptionStatus
from src.tests.conftest import make_classic_user


def signed_headers(payload: bytes, secret: str) -> dict[str, str]:
    timestamp = int(time.time())
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return {"stripe-signature": f"t={timestamp},v1={digest}"}


def event_payload(event_id: str, event_type: str, obj: dict) -> bytes:
    return json.dumps(
        {"id": event_id, "type": event_type, "data": {"object": obj}}
    ).encode()


async def post_event(client, payload: bytes, secret: str):
    return await client.post(
        "/api/webhooks/stripe", content=payload, headers=signed_headers(payload, secret)
    )


class TestWebhookEndpoint:
    async def test_checkout_completed_updates_checkout_and_subscription(
        self, client, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session, email="webhook@example.com")
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        checkout = CheckoutSession(
            user_id=user.id,
            stripe_session_id="cs_webhook",
            checkout_url="https://checkout.stripe.com/pay/cs_webhook",
            plan_id=pro_plan.id,
            status=CheckoutStatus.pending,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=6),
        )
        db_session.add(checkout)
        await db_session.commit()
        secret = test_settings.stripe.webhook_secret.get_secret_value()
        payload = event_payload(
            "evt_checkout_webhook",
            "checkout.session.completed",
            {
                "id": "cs_webhook",
                "customer": "cus_webhook",
                "subscription": "sub_webhook",
            },
        )

        response = await post_event(client, payload, secret)

        assert response.status_code == 200
        await db_session.refresh(checkout)
        assert checkout.status == CheckoutStatus.completed
        subscription = (
            await db_session.execute(
                select(Subscription).where(Subscription.user_id == user.id)
            )
        ).scalar_one()
        assert subscription.stripe_customer_id == "cus_webhook"
        assert subscription.stripe_subscription_id == "sub_webhook"
        assert subscription.status is None
        events = (await db_session.execute(select(StripeEvent))).scalars().all()
        assert len(events) == 1
        assert events[0].stripe_event_id == "evt_checkout_webhook"

    async def test_subscription_created_persists_plan_status_and_period(
        self, client, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session, email="webhook_created@example.com")
        secret = test_settings.stripe.webhook_secret.get_secret_value()
        payload = event_payload(
            "evt_subscription_created",
            "customer.subscription.created",
            {
                "id": "sub_webhook",
                "customer": "cus_webhook",
                "status": "active",
                "current_period_start": 1704067200,
                "current_period_end": 1706745600,
                "metadata": {"user_id": str(user.id)},
            },
        )

        response = await post_event(client, payload, secret)

        assert response.status_code == 200
        subscription = (
            await db_session.execute(
                select(Subscription).where(Subscription.user_id == user.id)
            )
        ).scalar_one()
        pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
        assert subscription.plan_id == pro_plan.id
        assert subscription.status == SubscriptionStatus.active
        assert subscription.stripe_subscription_id == "sub_webhook"
        assert subscription.current_period_end.isoformat() == "2024-02-01T00:00:00+00:00"

    async def test_invalid_signature_returns_401(
        self, client, db_session, seed_plans, test_settings
    ):
        payload = event_payload("evt_invalid", "customer.subscription.deleted", {"id": "sub_x"})

        response = await post_event(client, payload, "whsec_wrong_secret")

        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid signature"
        events = (await db_session.execute(select(StripeEvent))).scalars().all()
        assert events == []

    async def test_missing_signature_returns_401(self, client, db_session, seed_plans):
        response = await client.post(
            "/api/webhooks/stripe", content=b'{"id": "evt_no_sig"}'
        )

        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid signature"

    async def test_unparseable_body_returns_400(
        self, client, db_session, seed_plans, test_settings
    ):
        secret = test_settings.stripe.webhook_secret.get_secret_value()

        response = await post_event(client, b"not a json payload", secret)

        assert response.status_code == 400
        assert response.json()["detail"] == "Parse error"
        events = (await db_session.execute(select(StripeEvent))).scalars().all()
        assert events == []

    async def test_replaying_event_does_not_change_state(
        self, client, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session, email="webhook_replay@example.com")
        secret = test_settings.stripe.webhook_secret.get_secret_value()
        obj = {
            "id": "sub_replay",
            "customer": "cus_replay",
            "status": "active",
            "current_period_start": 1704067200,
            "current_period_end": 1706745600,
            "metadata": {"user_id": str(user.id)},
        }
        payload = event_payload(
            "evt_replay", "customer.subscription.created", obj
        )

        assert (await post_event(client, payload, secret)).status_code == 200
        changed_payload = event_payload(
            "evt_replay",
            "customer.subscription.created",
            {**obj, "status": "canceled"},
        )
        assert (await post_event(client, changed_payload, secret)).status_code == 200

        subscription = (
            await db_session.execute(
                select(Subscription).where(Subscription.user_id == user.id)
            )
        ).scalar_one()
        assert subscription.status == SubscriptionStatus.active
        events = (
            await db_session.execute(
                select(StripeEvent).where(StripeEvent.stripe_event_id == "evt_replay")
            )
        ).scalars().all()
        assert len(events) == 1

    async def test_handler_failure_returns_500_for_stripe_retry(
        self, client, db_session, seed_plans, test_settings
    ):
        secret = test_settings.stripe.webhook_secret.get_secret_value()
        payload = event_payload(
            "evt_handler_failure",
            "customer.subscription.deleted",
            {"id": "sub_missing"},
        )

        with patch(
            "src.ml_server.routes.webhooks.BillingService.handle_webhook_event",
            new_callable=AsyncMock,
            side_effect=RuntimeError("database unavailable"),
        ):
            response = await post_event(client, payload, secret)

        assert response.status_code == 500
        events = (await db_session.execute(select(StripeEvent))).scalars().all()
        assert events == []


async def test_webhook_needs_no_session_cookie(
    client, db_session, seed_plans, test_settings
):
    secret = test_settings.stripe.webhook_secret.get_secret_value()
    payload = event_payload(
        "evt_no_cookie", "some.unknown.event", {"id": "unknown"}
    )

    response = await post_event(client, payload, secret)

    assert response.status_code == 200
    event = (await db_session.execute(select(StripeEvent))).scalar_one()
    assert event.event_type == "some.unknown.event"

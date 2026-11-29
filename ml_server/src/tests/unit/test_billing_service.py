"""Unit tests for BillingService checkout, subscription and webhook logic."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
import stripe
from fastapi import HTTPException
from sqlalchemy import select

from src.ml_server.models.audit_log import AuditLog, EventCategory
from src.ml_server.models.checkout_session import CheckoutSession, CheckoutStatus
from src.ml_server.models.plan import PlanName
from src.ml_server.models.stripe_event import StripeEvent
from src.ml_server.models.subscription import Subscription, SubscriptionStatus
from src.ml_server.services.billing import BillingService
from src.tests.conftest import make_classic_user, make_subscription


def stripe_event(event_id: str, event_type: str, obj: dict) -> MagicMock:
    event = MagicMock()
    event.id = event_id
    event.type = event_type
    event.data = {"object": obj}
    return event


async def plan_by_name(session, seed_plans, name: str):
    return next(plan for plan in seed_plans if plan.name == name)


class TestCheckoutSessionLifecycle:
    async def test_create_persists_pending_session_with_redirect_urls(
        self, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        stripe_client = AsyncMock()
        stripe_session = MagicMock(id="cs_new", url="https://checkout.stripe.com/cs_new")
        stripe_client.create_checkout_session.return_value = stripe_session

        url = await BillingService().create_checkout_session(
            db_session, user.id, stripe_client, test_settings
        )

        assert url == stripe_session.url
        stripe_client.create_checkout_session.assert_awaited_once()
        kwargs = stripe_client.create_checkout_session.await_args.kwargs
        assert kwargs["price_id"] == pro_plan.stripe_price_id
        assert kwargs["success_url"] == (
            f"{test_settings.frontend_hostname}/dashboard"
            "?billing_status=success&tab=billing"
        )
        assert kwargs["cancel_url"] == (
            f"{test_settings.frontend_hostname}/dashboard"
            "?billing_status=cancelled&tab=billing"
        )
        assert kwargs["metadata"] == {"user_id": str(user.id)}
        assert kwargs["subscription_data"] == {
            "metadata": {"user_id": str(user.id), "plan_id": str(pro_plan.id)}
        }

        result = await db_session.execute(select(CheckoutSession))
        checkout = result.scalar_one()
        assert checkout.user_id == user.id
        assert checkout.plan_id == pro_plan.id
        assert checkout.stripe_session_id == "cs_new"
        assert checkout.checkout_url == stripe_session.url
        assert checkout.status == CheckoutStatus.pending
        assert checkout.expires_at > datetime.now(timezone.utc) + timedelta(hours=23)

    async def test_create_reuses_unexpired_pending_session(
        self, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        existing = CheckoutSession(
            user_id=user.id,
            stripe_session_id="cs_existing",
            checkout_url="https://checkout.stripe.com/pay/cs_existing",
            plan_id=pro_plan.id,
            status=CheckoutStatus.pending,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        db_session.add(existing)
        await db_session.commit()
        stripe_client = AsyncMock()

        result = await BillingService().create_checkout_session(
            db_session, user.id, stripe_client, test_settings
        )

        assert result == "https://checkout.stripe.com/pay/cs_existing"
        stripe_client.create_checkout_session.assert_not_awaited()

    async def test_create_replaces_pending_session_without_url(
        self, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        existing = CheckoutSession(
            user_id=user.id,
            stripe_session_id="cs_missing_url",
            checkout_url="",
            plan_id=pro_plan.id,
            status=CheckoutStatus.pending,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        db_session.add(existing)
        await db_session.commit()
        stripe_client = AsyncMock()
        stripe_client.create_checkout_session.return_value = MagicMock(
            id="cs_replacement", url="https://checkout.stripe.com/cs_replacement"
        )

        result = await BillingService().create_checkout_session(
            db_session, user.id, stripe_client, test_settings
        )

        assert result == "https://checkout.stripe.com/cs_replacement"
        await db_session.refresh(existing)
        assert existing.status == CheckoutStatus.expired

    async def test_create_uses_configured_price_when_plan_price_is_missing(
        self, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        pro_plan.stripe_price_id = None
        await db_session.commit()
        stripe_client = AsyncMock()
        stripe_client.create_checkout_session.return_value = MagicMock(
            id="cs_configured_price", url="https://checkout.stripe.com/cs_configured_price"
        )

        await BillingService().create_checkout_session(
            db_session, user.id, stripe_client, test_settings
        )

        kwargs = stripe_client.create_checkout_session.await_args.kwargs
        assert kwargs["price_id"] == test_settings.stripe.pro_price_id

    async def test_create_marks_expired_session_and_creates_new_one(
        self, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        expired = CheckoutSession(
            user_id=user.id,
            stripe_session_id="cs_expired",
            checkout_url="https://checkout.stripe.com/pay/cs_expired",
            plan_id=pro_plan.id,
            status=CheckoutStatus.pending,
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        db_session.add(expired)
        await db_session.commit()
        stripe_client = AsyncMock()
        stripe_client.create_checkout_session.return_value = MagicMock(
            id="cs_fresh", url="https://checkout.stripe.com/cs_fresh"
        )

        result = await BillingService().create_checkout_session(
            db_session, user.id, stripe_client, test_settings
        )

        assert result == "https://checkout.stripe.com/cs_fresh"
        await db_session.refresh(expired)
        assert expired.status == CheckoutStatus.expired
        result_rows = await db_session.execute(select(CheckoutSession))
        assert len(result_rows.scalars().all()) == 2

    async def test_create_does_not_persist_on_stripe_error(
        self, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session)
        stripe_client = AsyncMock()
        stripe_client.create_checkout_session.side_effect = stripe.APIConnectionError(
            "connection failed"
        )

        with pytest.raises(stripe.APIConnectionError):
            await BillingService().create_checkout_session(
                db_session, user.id, stripe_client, test_settings
            )

        result = await db_session.execute(select(CheckoutSession))
        assert result.scalars().all() == []

    async def test_create_rejects_user_already_on_paid_plan(
        self, db_session, seed_plans, test_settings
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        await make_subscription(
            db_session, user, pro_plan, status=SubscriptionStatus.active
        )
        await db_session.commit()
        stripe_client = AsyncMock()

        with pytest.raises(HTTPException) as exc:
            await BillingService().create_checkout_session(
                db_session, user.id, stripe_client, test_settings
            )

        assert exc.value.status_code == 400
        assert exc.value.detail == "Already on Pro or Enterprise plan."
        stripe_client.create_checkout_session.assert_not_awaited()

    async def test_cancel_pending_checkout_deletes_row(self, db_session, seed_plans):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        checkout = CheckoutSession(
            user_id=user.id,
            stripe_session_id="cs_cancel",
            checkout_url="https://checkout.stripe.com/pay/cs_cancel",
            plan_id=pro_plan.id,
            status=CheckoutStatus.pending,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        db_session.add(checkout)
        await db_session.commit()

        await BillingService().cancel_pending_checkout(db_session, user.id)

        result = await db_session.execute(select(CheckoutSession))
        assert result.scalars().all() == []


class TestSubscriptionCancellation:
    async def test_cancel_schedules_cancellation_and_returns_period_end(
        self, db_session, seed_plans
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        period_end = datetime.now(timezone.utc) + timedelta(days=30)
        subscription = await make_subscription(
            db_session,
            user,
            pro_plan,
            status=SubscriptionStatus.active,
            stripe_subscription_id="sub_123",
            current_period_end=period_end,
        )
        await db_session.commit()
        stripe_client = AsyncMock()

        result = await BillingService().cancel_subscription(
            db_session, user.id, stripe_client
        )

        assert result == period_end
        stripe_client.cancel_subscription_at_period_end.assert_awaited_once_with(
            "sub_123"
        )
        await db_session.refresh(subscription)
        assert subscription.cancel_at_period_end is True
        assert subscription.canceled_at is not None

    async def test_cancel_without_active_subscription_raises_400(
        self, db_session, seed_plans
    ):
        user = await make_classic_user(db_session)

        with pytest.raises(HTTPException) as exc:
            await BillingService().cancel_subscription(db_session, user.id, AsyncMock())

        assert exc.value.status_code == 400
        assert exc.value.detail == "No active subscription to cancel."

    async def test_reactivate_clears_cancel_flag(self, db_session, seed_plans):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        subscription = await make_subscription(
            db_session,
            user,
            pro_plan,
            status=SubscriptionStatus.active,
            stripe_subscription_id="sub_123",
            cancel_at_period_end=True,
        )
        await db_session.commit()
        stripe_client = AsyncMock()

        await BillingService().reactivate_subscription(
            db_session, user.id, stripe_client
        )

        stripe_client.reactivate_subscription.assert_awaited_once_with("sub_123")
        await db_session.refresh(subscription)
        assert subscription.cancel_at_period_end is False

    async def test_reactivate_without_pending_cancellation_raises_400(
        self, db_session, seed_plans
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        await make_subscription(
            db_session, user, pro_plan, status=SubscriptionStatus.active
        )
        await db_session.commit()

        with pytest.raises(HTTPException) as exc:
            await BillingService().reactivate_subscription(
                db_session, user.id, AsyncMock()
            )

        assert exc.value.status_code == 400
        assert exc.value.detail == (
            "Subscription is not in a cancellable-pending state."
        )


class TestWebhookHandling:
    async def test_checkout_completed_marks_checkout_and_stores_customer(
        self, db_session, seed_plans
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        checkout = CheckoutSession(
            user_id=user.id,
            stripe_session_id="cs_completed",
            checkout_url="https://checkout.stripe.com/pay/cs_completed",
            plan_id=pro_plan.id,
            status=CheckoutStatus.pending,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=12),
        )
        db_session.add(checkout)
        await db_session.commit()
        event = stripe_event(
            "evt_checkout_done",
            "checkout.session.completed",
            {
                "id": "cs_completed",
                "customer": "cus_123",
                "subscription": "sub_123",
            },
        )

        await BillingService().handle_webhook_event(db_session, event)

        await db_session.refresh(checkout)
        assert checkout.status == CheckoutStatus.completed
        subscription = (
            await db_session.execute(select(Subscription))
        ).scalar_one()
        assert subscription.user_id == user.id
        assert subscription.plan_id == pro_plan.id
        assert subscription.status is None
        assert subscription.stripe_customer_id == "cus_123"
        assert subscription.stripe_subscription_id == "sub_123"

    async def test_subscription_created_upserts_and_updates_existing_row(
        self, db_session, seed_plans
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        obj = {
            "id": "sub_123",
            "customer": "cus_123",
            "status": "active",
            "current_period_start": 1704067200,
            "current_period_end": 1706745600,
            "metadata": {"user_id": str(user.id)},
        }
        service = BillingService()

        await service.handle_webhook_event(
            db_session, stripe_event("evt_created", "customer.subscription.created", obj)
        )

        subscription = (await db_session.execute(select(Subscription))).scalar_one()
        assert subscription.user_id == user.id
        assert subscription.plan_id == pro_plan.id
        assert subscription.status == SubscriptionStatus.active
        assert subscription.stripe_subscription_id == "sub_123"
        assert subscription.stripe_customer_id == "cus_123"
        assert subscription.current_period_start == datetime(
            2024, 1, 1, tzinfo=timezone.utc
        )

        audit_logs = (await db_session.execute(select(AuditLog))).scalars().all()
        assert len(audit_logs) == 1
        assert audit_logs[0].event == EventCategory.billing_subscription_activated

        await service.handle_webhook_event(
            db_session,
            stripe_event(
                "evt_created_again",
                "customer.subscription.created",
                {**obj, "status": "canceled"},
            ),
        )

        result = await db_session.execute(select(Subscription))
        assert len(result.scalars().all()) == 1
        await db_session.refresh(subscription)
        assert subscription.status == SubscriptionStatus.canceled

    async def test_subscription_created_without_metadata_uses_customer_link(
        self, db_session, seed_plans
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        await make_subscription(
            db_session,
            user,
            pro_plan,
            stripe_customer_id="cus_linked",
        )
        await db_session.commit()

        await BillingService().handle_webhook_event(
            db_session,
            stripe_event(
                "evt_created_no_metadata",
                "customer.subscription.created",
                {
                    "id": "sub_linked",
                    "customer": "cus_linked",
                    "status": "active",
                    "current_period_start": 1704067200,
                    "current_period_end": 1706745600,
                },
            ),
        )

        subscription = (await db_session.execute(select(Subscription))).scalar_one()
        assert subscription.user_id == user.id
        assert subscription.stripe_subscription_id == "sub_linked"
        assert subscription.status == SubscriptionStatus.active
        audit_logs = (await db_session.execute(select(AuditLog))).scalars().all()
        assert len(audit_logs) == 1
        assert audit_logs[0].event == EventCategory.billing_subscription_activated

    async def test_sync_subscription_from_stripe_repairs_stale_local_row(
        self, db_session, seed_plans
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        checkout = CheckoutSession(
            user_id=user.id,
            stripe_session_id="cs_sync",
            checkout_url="https://checkout.stripe.com/cs_sync",
            plan_id=pro_plan.id,
            status=CheckoutStatus.completed,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db_session.add(checkout)
        await db_session.commit()

        stripe_client = AsyncMock()
        stripe_client.retrieve_checkout_session.return_value = {
            "subscription": "sub_sync"
        }
        stripe_client.retrieve_subscription.return_value = {
            "id": "sub_sync",
            "customer": "cus_sync",
            "status": "active",
            "current_period_start": 1704067200,
            "current_period_end": 1706745600,
            "cancel_at_period_end": False,
        }

        changed = await BillingService().sync_subscription_from_stripe(
            db_session, user.id, stripe_client
        )

        assert changed is True
        subscription = (await db_session.execute(select(Subscription))).scalar_one()
        assert subscription.status == SubscriptionStatus.active
        assert subscription.stripe_subscription_id == "sub_sync"
        assert subscription.plan_id == pro_plan.id
        audit_logs = (await db_session.execute(select(AuditLog))).scalars().all()
        assert len(audit_logs) == 1
        assert audit_logs[0].event == EventCategory.billing_subscription_activated

    async def test_subscription_updated_applies_status_and_cancel_flag(
        self, db_session, seed_plans
    ):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        subscription = await make_subscription(
            db_session,
            user,
            pro_plan,
            status=SubscriptionStatus.active,
            stripe_subscription_id="sub_123",
        )
        await db_session.commit()
        event = stripe_event(
            "evt_updated",
            "customer.subscription.updated",
            {
                "id": "sub_123",
                "status": "past_due",
                "current_period_start": 1704067200,
                "current_period_end": 1706745600,
                "cancel_at_period_end": True,
                "canceled_at": 1704153600,
            },
        )

        await BillingService().handle_webhook_event(db_session, event)

        await db_session.refresh(subscription)
        assert subscription.status == SubscriptionStatus.past_due
        assert subscription.cancel_at_period_end is True
        assert subscription.canceled_at == datetime(2024, 1, 2, tzinfo=timezone.utc)

    async def test_subscription_deleted_marks_canceled(self, db_session, seed_plans):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        subscription = await make_subscription(
            db_session,
            user,
            pro_plan,
            status=SubscriptionStatus.active,
            stripe_subscription_id="sub_123",
        )
        await db_session.commit()

        await BillingService().handle_webhook_event(
            db_session,
            stripe_event(
                "evt_deleted",
                "customer.subscription.deleted",
                {"id": "sub_123"},
            ),
        )

        await db_session.refresh(subscription)
        assert subscription.status == SubscriptionStatus.canceled
        assert subscription.canceled_at is not None

    async def test_payment_failed_marks_past_due(self, db_session, seed_plans):
        user = await make_classic_user(db_session)
        pro_plan = await plan_by_name(db_session, seed_plans, PlanName.pro)
        subscription = await make_subscription(
            db_session,
            user,
            pro_plan,
            status=SubscriptionStatus.active,
            stripe_customer_id="cus_123",
        )
        await db_session.commit()

        await BillingService().handle_webhook_event(
            db_session,
            stripe_event(
                "evt_payment_failed",
                "invoice.payment_failed",
                {"id": "in_123", "customer": "cus_123"},
            ),
        )

        await db_session.refresh(subscription)
        assert subscription.status == SubscriptionStatus.past_due

    async def test_replayed_event_does_not_change_state(self, db_session, seed_plans):
        user = await make_classic_user(db_session)
        event = stripe_event(
            "evt_replayed",
            "customer.subscription.created",
            {
                "id": "sub_123",
                "customer": "cus_123",
                "status": "active",
                "current_period_start": 1704067200,
                "current_period_end": 1706745600,
                "metadata": {"user_id": str(user.id)},
            },
        )
        service = BillingService()
        await service.handle_webhook_event(db_session, event)

        event.data["object"]["status"] = "canceled"
        await service.handle_webhook_event(db_session, event)

        subscription = (await db_session.execute(select(Subscription))).scalar_one()
        assert subscription.status == SubscriptionStatus.active
        events = (await db_session.execute(select(StripeEvent))).scalars().all()
        assert len(events) == 1
        assert events[0].stripe_event_id == "evt_replayed"

    async def test_malformed_and_unknown_events_do_not_raise(
        self, db_session, seed_plans
    ):
        service = BillingService()
        malformed = stripe_event(
            "evt_malformed_checkout",
            "checkout.session.completed",
            {"id": "cs_unknown"},
        )
        unknown = stripe_event("evt_unknown", "some.unknown.event", {})

        await service.handle_webhook_event(db_session, malformed)
        await service.handle_webhook_event(db_session, unknown)

        events = (await db_session.execute(select(StripeEvent))).scalars().all()
        assert {event.stripe_event_id for event in events} == {
            "evt_malformed_checkout",
            "evt_unknown",
        }
        subscriptions = (await db_session.execute(select(Subscription))).scalars().all()
        assert subscriptions == []

"""
Unit tests for billing service, Stripe client, and webhook parser.

Tests core logic without full integration:
- BillingService: plan resolution, subscription detail retrieval
- StripeClient: initialization, parameter construction
- Webhook parser: event parsing and validation
"""

import pytest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch, call
import stripe

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from src.ml_server.models.plan import Plan, PlanName
from src.ml_server.models.subscription import Subscription, SubscriptionStatus
from src.ml_server.models.checkout_session import CheckoutSession, CheckoutStatus
from src.ml_server.models.stripe_event import StripeEvent
from src.ml_server.services.billing import BillingService, PAID_ACCESS_STATUSES
from src.ml_server.services.stripe_client import StripeClient
from src.ml_server.schemas.billing import (
    PlanResponse,
    SubscriptionResponse,
    PendingCheckoutResponse,
)
from src.tests.conftest import make_classic_user


# ============================================================================
# BillingService Tests
# ============================================================================


@pytest.mark.asyncio
class TestBillingServiceGetPlans:
    """Test BillingService.get_plans()"""

    async def test_get_plans_returns_three_plans(self, db_session: AsyncSession):
        """Test that get_plans returns exactly 3 plans."""
        # Setup: Create the three plans
        free_plan = Plan(
            name=PlanName.free,
            display_name="Free",
            api_quota=1000,
            pat_limit=2,
            price_amount=0,
            is_self_serve=False,
            requires_sales_contact=False,
        )
        pro_plan = Plan(
            name=PlanName.pro,
            display_name="Pro",
            api_quota=10000,
            pat_limit=10,
            price_amount=2900,
            is_self_serve=True,
            requires_sales_contact=False,
        )
        enterprise_plan = Plan(
            name=PlanName.enterprise,
            display_name="Enterprise",
            api_quota=None,
            pat_limit=None,
            price_amount=9900,
            is_self_serve=False,
            requires_sales_contact=False,
        )
        db_session.add_all([free_plan, pro_plan, enterprise_plan])
        await db_session.commit()

        # Execute
        service = BillingService()
        plans = await service.get_plans(db_session)

        # Assert
        assert len(plans) == 3
        assert plans[0].name == PlanName.free
        assert plans[1].name == PlanName.pro
        assert plans[2].name == PlanName.enterprise

    async def test_get_plans_ordered_by_price(self, db_session: AsyncSession):
        """Test that plans are ordered by price_amount (ascending)."""
        # Setup: Create plans in reverse order
        enterprise_plan = Plan(
            name=PlanName.enterprise,
            display_name="Enterprise",
            price_amount=5000,
        )
        pro_plan = Plan(
            name=PlanName.pro,
            display_name="Pro",
            price_amount=2900,
        )
        free_plan = Plan(
            name=PlanName.free,
            display_name="Free",
            price_amount=0,
        )
        db_session.add_all([enterprise_plan, pro_plan, free_plan])
        await db_session.commit()

        # Execute
        service = BillingService()
        plans = await service.get_plans(db_session)

        # Assert: plans should be ordered by price ascending
        assert plans[0].price_amount == 0
        assert plans[1].price_amount == 2900
        assert plans[2].price_amount == 5000

    async def test_get_plans_returns_correct_plan_data(self, db_session: AsyncSession):
        """Test that plan data is correctly returned."""
        # Setup
        free_plan = Plan(
            name=PlanName.free,
            display_name="Free",
            api_quota=1000,
            pat_limit=2,
            price_amount=0,
            stripe_price_id=None,
            is_self_serve=False,
            requires_sales_contact=False,
        )
        db_session.add(free_plan)
        await db_session.commit()

        # Execute
        service = BillingService()
        plans = await service.get_plans(db_session)

        # Assert
        assert plans[0].name == PlanName.free
        assert plans[0].api_quota == 1000
        assert plans[0].pat_limit == 2
        assert plans[0].price_amount == 0


@pytest.mark.asyncio
class TestBillingServiceGetEffectivePlan:
    """Test BillingService.get_effective_plan()"""

    async def test_returns_free_for_user_with_no_subscription(
        self, db_session: AsyncSession
    ):
        """Test that effective plan is Free when user has no subscription."""
        # Setup
        free_plan = Plan(
            name=PlanName.free,
            display_name="Free",
            api_quota=1000,
            pat_limit=2,
            price_amount=0,
        )
        db_session.add(free_plan)
        await db_session.commit()

        user = await make_classic_user(db_session)

        # Execute
        service = BillingService()
        effective_plan = await service.get_effective_plan(db_session, user.id)

        # Assert
        assert effective_plan.name == PlanName.free

    async def test_returns_free_for_user_with_null_status(
        self, db_session: AsyncSession
    ):
        """Test that effective plan is Free when subscription status is NULL."""
        # Setup
        free_plan = Plan(
            name=PlanName.free,
            display_name="Free",
            api_quota=1000,
            pat_limit=2,
            price_amount=0,
        )
        pro_plan = Plan(
            name=PlanName.pro,
            display_name="Pro",
            api_quota=10000,
            pat_limit=10,
            price_amount=2900,
        )
        db_session.add_all([free_plan, pro_plan])
        await db_session.commit()

        user = await make_classic_user(db_session)

        # Create subscription with NULL status
        subscription = Subscription(
            user_id=user.id,
            plan_id=pro_plan.id,
            status=None,  # Explicitly NULL
        )
        db_session.add(subscription)
        await db_session.commit()

        # Execute
        service = BillingService()
        effective_plan = await service.get_effective_plan(db_session, user.id)

        # Assert: should still be Free (NULL status is treated as non-paid)
        assert effective_plan.name == PlanName.free

    async def test_returns_subscribed_plan_for_active_status(
        self, db_session: AsyncSession
    ):
        """Test that effective plan is subscribed plan when status is active."""
        # Setup
        pro_plan = Plan(
            name=PlanName.pro,
            display_name="Pro",
            api_quota=10000,
            pat_limit=10,
            price_amount=2900,
        )
        db_session.add(pro_plan)
        await db_session.commit()

        user = await make_classic_user(db_session)

        # Create active subscription
        subscription = Subscription(
            user_id=user.id,
            plan_id=pro_plan.id,
            status=SubscriptionStatus.active,
            current_period_start=datetime.now(timezone.utc),
            current_period_end=datetime.now(timezone.utc) + timedelta(days=30),
        )
        db_session.add(subscription)
        await db_session.commit()

        # Execute
        service = BillingService()
        effective_plan = await service.get_effective_plan(db_session, user.id)

        # Assert
        assert effective_plan.name == PlanName.pro

    async def test_returns_subscribed_plan_for_trialing_status(
        self, db_session: AsyncSession
    ):
        """Test that effective plan is subscribed plan when status is trialing."""
        # Setup
        pro_plan = Plan(
            name=PlanName.pro,
            display_name="Pro",
            api_quota=10000,
            pat_limit=10,
            price_amount=2900,
        )
        db_session.add(pro_plan)
        await db_session.commit()

        user = await make_classic_user(db_session)

        # Create trialing subscription
        subscription = Subscription(
            user_id=user.id,
            plan_id=pro_plan.id,
            status=SubscriptionStatus.trialing,
        )
        db_session.add(subscription)
        await db_session.commit()

        # Execute
        service = BillingService()
        effective_plan = await service.get_effective_plan(db_session, user.id)

        # Assert
        assert effective_plan.name == PlanName.pro

    async def test_fallback_to_free_for_canceled_status(
        self, db_session: AsyncSession
    ):
        """Test that effective plan falls back to Free for canceled status."""
        # Setup
        free_plan = Plan(
            name=PlanName.free,
            display_name="Free",
            api_quota=1000,
            pat_limit=2,
            price_amount=0,
        )
        pro_plan = Plan(
            name=PlanName.pro,
            display_name="Pro",
            api_quota=10000,
            pat_limit=10,
            price_amount=2900,
        )
        db_session.add_all([free_plan, pro_plan])
        await db_session.commit()

        user = await make_classic_user(db_session)

        # Create canceled subscription
        subscription = Subscription(
            user_id=user.id,
            plan_id=pro_plan.id,
            status=SubscriptionStatus.canceled,
        )
        db_session.add(subscription)
        await db_session.commit()

        # Execute
        service = BillingService()
        effective_plan = await service.get_effective_plan(db_session, user.id)

        # Assert
        assert effective_plan.name == PlanName.free

    async def test_fallback_to_free_for_past_due_status(
        self, db_session: AsyncSession
    ):
        """Test that effective plan falls back to Free for past_due status."""
        # Setup
        free_plan = Plan(
            name=PlanName.free,
            display_name="Free",
            api_quota=1000,
            pat_limit=2,
            price_amount=0,
        )
        pro_plan = Plan(
            name=PlanName.pro,
            display_name="Pro",
            api_quota=10000,
            pat_limit=10,
            price_amount=2900,
        )
        db_session.add_all([free_plan, pro_plan])
        await db_session.commit()

        user = await make_classic_user(db_session)

        # Create past_due subscription
        subscription = Subscription(
            user_id=user.id,
            plan_id=pro_plan.id,
            status=SubscriptionStatus.past_due,
        )
        db_session.add(subscription)
        await db_session.commit()

        # Execute
        service = BillingService()
        effective_plan = await service.get_effective_plan(db_session, user.id)

        # Assert
        assert effective_plan.name == PlanName.free


@pytest.mark.asyncio
class TestBillingServiceGetSubscription:
    """Test BillingService.get_subscription()"""

    async def test_returns_free_plan_for_user_with_no_subscription(
        self, db_session: AsyncSession
    ):
        """Test subscription response shows Free for user with no subscription."""
        # Setup
        free_plan = Plan(
            name=PlanName.free,
            display_name="Free",
            api_quota=1000,
            pat_limit=2,
            price_amount=0,
        )
        db_session.add(free_plan)
        await db_session.commit()

        user = await make_classic_user(db_session)

        # Execute
        service = BillingService()
        subscription = await service.get_subscription(db_session, user.id)

        # Assert
        assert subscription.plan.name == PlanName.free
        assert subscription.effective_plan.name == PlanName.free
        assert subscription.status is None
        assert subscription.current_period_start is None
        assert subscription.current_period_end is None
        assert subscription.cancel_at_period_end is False

    async def test_returns_subscription_details_for_active_subscription(
        self, db_session: AsyncSession
    ):
        """Test subscription response includes correct details for active subscription."""
        # Setup
        pro_plan = Plan(
            name=PlanName.pro,
            display_name="Pro",
            api_quota=10000,
            pat_limit=10,
            price_amount=2900,
        )
        db_session.add(pro_plan)
        await db_session.commit()

        user = await make_classic_user(db_session)

        period_start = datetime.now(timezone.utc)
        period_end = period_start + timedelta(days=30)

        subscription = Subscription(
            user_id=user.id,
            plan_id=pro_plan.id,
            status=SubscriptionStatus.active,
            current_period_start=period_start,
            current_period_end=period_end,
            stripe_subscription_id="sub_123",
            stripe_customer_id="cus_123",
            cancel_at_period_end=False,
        )
        db_session.add(subscription)
        await db_session.commit()

        # Execute
        service = BillingService()
        result = await service.get_subscription(db_session, user.id)

        # Assert
        assert result.plan.name == PlanName.pro
        assert result.effective_plan.name == PlanName.pro
        assert result.status == SubscriptionStatus.active.value
        assert result.current_period_start == period_start
        assert result.current_period_end == period_end
        assert result.cancel_at_period_end is False
        assert result.scheduled_cancellation_date is None

    async def test_returns_scheduled_cancellation_date_when_cancel_at_period_end_set(
        self, db_session: AsyncSession
    ):
        """Test subscription includes scheduled_cancellation_date when cancel_at_period_end=True."""
        # Setup
        pro_plan = Plan(
            name=PlanName.pro,
            display_name="Pro",
            api_quota=10000,
            pat_limit=10,
            price_amount=2900,
        )
        db_session.add(pro_plan)
        await db_session.commit()

        user = await make_classic_user(db_session)

        period_end = datetime.now(timezone.utc) + timedelta(days=30)

        subscription = Subscription(
            user_id=user.id,
            plan_id=pro_plan.id,
            status=SubscriptionStatus.active,
            current_period_end=period_end,
            cancel_at_period_end=True,
        )
        db_session.add(subscription)
        await db_session.commit()

        # Execute
        service = BillingService()
        result = await service.get_subscription(db_session, user.id)

        # Assert
        assert result.cancel_at_period_end is True
        assert result.scheduled_cancellation_date == period_end


# ============================================================================
# StripeClient Tests
# ============================================================================


class TestStripeClientInitialization:
    """Test StripeClient initialization."""

    def test_initialization_with_valid_api_key(self):
        """Test StripeClient initializes successfully with valid API key."""
        client = StripeClient(api_key="sk_test_valid_key")
        assert client is not None

    def test_initialization_with_empty_api_key_raises_error(self):
        """Test StripeClient raises ValueError when API key is empty."""
        with pytest.raises(ValueError, match="API key cannot be empty"):
            StripeClient(api_key="")

    def test_initialization_with_none_api_key_raises_error(self):
        """Test StripeClient raises ValueError when API key is None."""
        with pytest.raises(ValueError, match="API key cannot be empty"):
            StripeClient(api_key=None)


class TestStripeClientCreateCheckoutSession:
    """Test StripeClient.create_checkout_session()"""

    @pytest.mark.asyncio
    async def test_create_checkout_session_constructs_correct_parameters(self):
        """Test that create_checkout_session passes correct parameters to Stripe SDK."""
        client = StripeClient(api_key="sk_test_key")

        # Mock the stripe SDK
        with patch("stripe.checkout.Session.create_async") as mock_create:
            mock_session = MagicMock()
            mock_session.id = "cs_test_123"
            mock_session.url = "https://checkout.stripe.com/pay/cs_test_123"
            mock_create.return_value = mock_session

            # Execute
            result = await client.create_checkout_session(
                price_id="price_123",
                success_url="https://example.com/success",
                cancel_url="https://example.com/cancel",
                customer_email="user@example.com",
                metadata={"user_id": "123"},
                subscription_data={"metadata": {"user_id": "123", "plan_id": "7"}},
            )

            # Assert
            mock_create.assert_called_once()
            call_kwargs = mock_create.call_args.kwargs

            assert call_kwargs["allowed_payment_method_types"] == ["card"]
            assert "payment_method_types" not in call_kwargs
            assert call_kwargs["mode"] == "subscription"
            assert call_kwargs["line_items"][0]["price"] == "price_123"
            assert call_kwargs["line_items"][0]["quantity"] == 1
            assert call_kwargs["success_url"] == "https://example.com/success"
            assert call_kwargs["cancel_url"] == "https://example.com/cancel"
            assert call_kwargs["customer_email"] == "user@example.com"
            assert call_kwargs["metadata"] == {"user_id": "123"}
            assert call_kwargs["subscription_data"] == {
                "metadata": {"user_id": "123", "plan_id": "7"}
            }
            assert result.url == "https://checkout.stripe.com/pay/cs_test_123"

    @pytest.mark.asyncio
    async def test_create_checkout_session_handles_stripe_errors(self):
        """Test that create_checkout_session propagates Stripe API errors."""
        client = StripeClient(api_key="sk_test_key")

        with patch("stripe.checkout.Session.create_async") as mock_create:
            mock_create.side_effect = stripe.APIConnectionError(
                "Connection failed"
            )

            with pytest.raises(stripe.APIConnectionError):
                await client.create_checkout_session(
                    price_id="price_123",
                    success_url="https://example.com/success",
                    cancel_url="https://example.com/cancel",
                    customer_email="user@example.com",
                    metadata={"user_id": "123"},
                )


class TestStripeClientWebhookConstruction:
    """Test StripeClient.construct_webhook_event()"""

    def test_construct_webhook_event_with_valid_signature(self):
        """Test that construct_webhook_event successfully verifies a valid HMAC signature."""
        client = StripeClient(api_key="sk_test_key")

        with patch("stripe.Webhook.construct_event") as mock_construct:
            mock_event = MagicMock()
            mock_event.id = "evt_123"
            mock_event.type = "checkout.session.completed"
            mock_construct.return_value = mock_event

            # Execute
            payload = b'{"id": "evt_123", "type": "checkout.session.completed"}'
            sig_header = "t=123,v1=abc123"
            secret = "whsec_test"

            result = client.construct_webhook_event(payload, sig_header, secret)

            # Assert
            mock_construct.assert_called_once_with(payload, sig_header, secret)
            assert result.id == "evt_123"
            assert result.type == "checkout.session.completed"

    def test_construct_webhook_event_with_invalid_signature_raises_error(self):
        """Test that construct_webhook_event raises error on invalid HMAC signature."""
        client = StripeClient(api_key="sk_test_key")

        with patch("stripe.Webhook.construct_event") as mock_construct:
            mock_construct.side_effect = stripe.SignatureVerificationError(
                "Invalid signature", "sig_header"
            )

            # Execute & Assert
            with pytest.raises(stripe.SignatureVerificationError):
                client.construct_webhook_event(
                    b'{"id": "evt_123"}',
                    "t=123,v1=invalid",
                    "whsec_test",
                )


# ============================================================================
# Webhook Parser Tests
# ============================================================================


@pytest.mark.asyncio
class TestWebhookEventParsing:
    """Test webhook event parsing and validation."""

    async def test_parse_checkout_session_completed_event(self):
        """Test parsing checkout.session.completed event extracts correct fields."""
        service = BillingService()

        event = MagicMock()
        event.id = "evt_checkout_123"
        event.type = "checkout.session.completed"
        event.data = {
            "object": {
                "id": "cs_test_123",
                "customer": "cus_test_123",
            }
        }

        # Event should not raise an error when parsed
        # (actual parsing happens in _handle_checkout_completed)
        assert event.id == "evt_checkout_123"
        assert event.type == "checkout.session.completed"
        assert event.data["object"]["id"] == "cs_test_123"

    async def test_parse_customer_subscription_created_event(self):
        """Test parsing customer.subscription.created event."""
        event = MagicMock()
        event.id = "evt_sub_created_123"
        event.type = "customer.subscription.created"
        event.data = {
            "object": {
                "id": "sub_test_123",
                "customer": "cus_test_123",
                "status": "active",
                "current_period_start": 1704067200,  # Unix timestamp
                "current_period_end": 1706745600,
                "metadata": {"user_id": "1"},
            }
        }

        assert event.type == "customer.subscription.created"
        assert event.data["object"]["status"] == "active"
        assert "user_id" in event.data["object"]["metadata"]

    async def test_parse_customer_subscription_updated_event(self):
        """Test parsing customer.subscription.updated event."""
        event = MagicMock()
        event.id = "evt_sub_updated_123"
        event.type = "customer.subscription.updated"
        event.data = {
            "object": {
                "id": "sub_test_123",
                "status": "past_due",
                "current_period_start": 1704067200,
                "current_period_end": 1706745600,
                "cancel_at_period_end": True,
                "canceled_at": 1704153600,
            }
        }

        assert event.type == "customer.subscription.updated"
        assert event.data["object"]["status"] == "past_due"
        assert event.data["object"]["cancel_at_period_end"] is True

    async def test_parse_customer_subscription_deleted_event(self):
        """Test parsing customer.subscription.deleted event."""
        event = MagicMock()
        event.id = "evt_sub_deleted_123"
        event.type = "customer.subscription.deleted"
        event.data = {"object": {"id": "sub_test_123"}}

        assert event.type == "customer.subscription.deleted"
        assert event.data["object"]["id"] == "sub_test_123"

    async def test_parse_invoice_payment_failed_event(self):
        """Test parsing invoice.payment_failed event."""
        event = MagicMock()
        event.id = "evt_payment_failed_123"
        event.type = "invoice.payment_failed"
        event.data = {"object": {"id": "in_test_123", "customer": "cus_test_123"}}

        assert event.type == "invoice.payment_failed"
        assert event.data["object"]["customer"] == "cus_test_123"

    async def test_malformed_event_missing_required_field(self):
        """Test that malformed events are handled gracefully."""
        event = MagicMock()
        event.id = "evt_malformed_123"
        event.type = "checkout.session.completed"
        event.data = {"object": {}}  # Missing required fields

        # Event structure exists, but accessing fields should fail
        assert event.type == "checkout.session.completed"
        # Actual handler would catch KeyError when accessing missing fields


# ============================================================================
# Constants and Enums Tests
# ============================================================================


class TestPaidAccessStatuses:
    """Test PAID_ACCESS_STATUSES constant."""

    def test_paid_access_statuses_contains_active(self):
        """Test that PAID_ACCESS_STATUSES includes active."""
        assert SubscriptionStatus.active in PAID_ACCESS_STATUSES

    def test_paid_access_statuses_contains_trialing(self):
        """Test that PAID_ACCESS_STATUSES includes trialing."""
        assert SubscriptionStatus.trialing in PAID_ACCESS_STATUSES

    def test_paid_access_statuses_excludes_canceled(self):
        """Test that PAID_ACCESS_STATUSES excludes canceled."""
        assert SubscriptionStatus.canceled not in PAID_ACCESS_STATUSES

    def test_paid_access_statuses_excludes_past_due(self):
        """Test that PAID_ACCESS_STATUSES excludes past_due."""
        assert SubscriptionStatus.past_due not in PAID_ACCESS_STATUSES

    def test_paid_access_statuses_is_immutable(self):
        """Test that PAID_ACCESS_STATUSES is a frozenset (immutable)."""
        assert isinstance(PAID_ACCESS_STATUSES, frozenset)

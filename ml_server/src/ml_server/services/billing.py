"""
BillingService: core business logic for subscription and plan management.

Provides read-only methods for plans, subscription details, effective plan
resolution, and pending checkout retrieval. Also provides write methods for
checkout session lifecycle and subscription management.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Optional

import stripe
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import selectinload

from src.ml_server.models.audit_log import EventCategory
from src.ml_server.models.checkout_session import CheckoutSession, CheckoutStatus
from src.ml_server.models.plan import Plan, PlanName
from src.ml_server.models.stripe_event import StripeEvent
from src.ml_server.models.subscription import Subscription, SubscriptionStatus
from src.ml_server.services.audit_log import log_event
from src.ml_server.schemas.billing import (
    PendingCheckoutResponse,
    PlanResponse,
    SubscriptionResponse,
)

if TYPE_CHECKING:
    from src.ml_server.conf.settings import Settings
    from src.ml_server.services.stripe_client import StripeClient
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


# Statuses that grant paid access to subscription features
PAID_ACCESS_STATUSES = frozenset({SubscriptionStatus.active, SubscriptionStatus.trialing})


class BillingService:
    """Business logic for subscription and plan management."""

    @staticmethod
    def _map_subscription_status(status: object) -> SubscriptionStatus | None:
        if status in [s.value for s in SubscriptionStatus]:
            return SubscriptionStatus(status)
        return None

    @staticmethod
    def _stripe_object_value(obj: object, key: str) -> object:
        if key in obj:
            return obj[key]
        return None

    @staticmethod
    def _timestamp(value: object) -> datetime | None:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc)
        return None

    def _apply_subscription_object(
        self,
        subscription: Subscription,
        obj: object,
        *,
        default_plan_id: int | None = None,
    ) -> bool:
        changed = False

        if default_plan_id is not None and subscription.plan_id is None:
            subscription.plan_id = default_plan_id
            changed = True

        stripe_subscription_id = self._stripe_object_value(obj, "id")
        if stripe_subscription_id and subscription.stripe_subscription_id != stripe_subscription_id:
            subscription.stripe_subscription_id = stripe_subscription_id
            changed = True

        stripe_customer_id = self._stripe_object_value(obj, "customer")
        if stripe_customer_id and subscription.stripe_customer_id != stripe_customer_id:
            subscription.stripe_customer_id = stripe_customer_id
            changed = True

        if "status" in obj:
            status = self._map_subscription_status(obj["status"])
            if subscription.status != status:
                subscription.status = status
                changed = True

        for field in ("current_period_start", "current_period_end"):
            value = self._timestamp(self._stripe_object_value(obj, field))
            if value is not None and getattr(subscription, field) != value:
                setattr(subscription, field, value)
                changed = True

        if "cancel_at_period_end" in obj:
            cancel_at_period_end = bool(obj["cancel_at_period_end"])
            if subscription.cancel_at_period_end != cancel_at_period_end:
                subscription.cancel_at_period_end = cancel_at_period_end
                changed = True

        canceled_at = self._timestamp(self._stripe_object_value(obj, "canceled_at"))
        if canceled_at is not None and subscription.canceled_at != canceled_at:
            subscription.canceled_at = canceled_at
            changed = True

        return changed

    async def get_plans(self, session: AsyncSession) -> list[Plan]:
        """
        Retrieve all plans ordered by price_amount (Free first).

        Args:
            session: AsyncSession for database access.

        Returns:
            List of all Plan objects, sorted by price_amount ascending.
        """
        result = await session.execute(select(Plan).order_by(Plan.price_amount))
        return result.scalars().all()

    async def get_subscription(
        self, session: AsyncSession, user_id: int
    ) -> SubscriptionResponse:
        """
        Retrieve the current subscription details for a user.

        Returns subscription details including the plan, effective plan,
        status, billing period dates, cancellation info, and pending checkout.

        If no subscription exists, returns Free plan as effective plan with
        all periods/dates as None.

        Args:
            session: AsyncSession for database access.
            user_id: The user's ID.

        Returns:
            SubscriptionResponse containing plan, effective_plan, status,
            period dates, cancellation info, and pending_checkout.
        """
        # Query subscription with plan relationship loaded
        result = await session.execute(
            select(Subscription)
            .options(selectinload(Subscription.plan))
            .where(Subscription.user_id == user_id)
        )
        subscription = result.scalar_one_or_none()

        # Determine effective plan (Free if no subscription or not paid access)
        if subscription is None or subscription.status not in PAID_ACCESS_STATUSES:
            # No subscription or status is not active/trialing → use Free plan
            free_result = await session.execute(
                select(Plan).where(Plan.name == PlanName.free)
            )
            effective_plan = free_result.scalar_one()
        else:
            effective_plan = subscription.plan

        # Get pending checkout if exists and not expired
        pending_checkout = await self.get_pending_checkout(session, user_id)

        # Build the response
        return SubscriptionResponse(
            plan=PlanResponse.model_validate(
                subscription.plan if subscription else effective_plan
            ),
            effective_plan=PlanResponse.model_validate(effective_plan),
            status=subscription.status.value if subscription and subscription.status else None,
            current_period_start=(
                subscription.current_period_start if subscription else None
            ),
            current_period_end=(
                subscription.current_period_end if subscription else None
            ),
            cancel_at_period_end=subscription.cancel_at_period_end if subscription else False,
            scheduled_cancellation_date=(
                subscription.current_period_end
                if subscription
                and subscription.cancel_at_period_end
                and subscription.current_period_end
                else None
            ),
            pending_checkout=pending_checkout,
        )

    async def get_effective_plan(self, session: AsyncSession, user_id: int) -> Plan:
        """
        Resolve the effective plan for a user based on subscription status.

        Logic:
        - If no subscription exists OR status not in {active, trialing} → Free plan
        - Otherwise → subscribed plan

        Args:
            session: AsyncSession for database access.
            user_id: The user's ID.

        Returns:
            The Plan object representing the effective plan.
            Handles NULL status correctly (falls back to Free).
        """
        result = await session.execute(
            select(Subscription)
            .options(selectinload(Subscription.plan))
            .where(Subscription.user_id == user_id)
        )
        subscription = result.scalar_one_or_none()

        # Check if user has a paid subscription
        if subscription is None or subscription.status not in PAID_ACCESS_STATUSES:
            # No subscription or status not in paid access statuses → Free plan
            # Note: status = NULL is correctly handled here since
            # None not in PAID_ACCESS_STATUSES evaluates to True
            free_result = await session.execute(
                select(Plan).where(Plan.name == PlanName.free)
            )
            return free_result.scalar_one()

        # User has an active or trialing subscription
        return subscription.plan

    async def sync_subscription_from_stripe(
        self,
        session: AsyncSession,
        user_id: int,
        stripe_client: StripeClient,
    ) -> bool:
        """Repair a stale local subscription using Stripe as the source of truth."""
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == user_id)
        )
        subscription = result.scalar_one_or_none()
        if subscription is not None and subscription.status in PAID_ACCESS_STATUSES:
            return False

        checkout_result = await session.execute(
            select(CheckoutSession)
            .where(
                CheckoutSession.user_id == user_id,
                CheckoutSession.status == CheckoutStatus.completed,
            )
            .order_by(CheckoutSession.created_at.desc())
        )
        checkout = checkout_result.scalars().first()
        if checkout is None:
            return False

        stripe_session = await stripe_client.retrieve_checkout_session(
            checkout.stripe_session_id
        )
        subscription_field = self._stripe_object_value(stripe_session, "subscription")
        stripe_subscription_id = None
        if isinstance(subscription_field, str):
            stripe_subscription_id = subscription_field
        elif subscription_field is not None:
            stripe_subscription_id = self._stripe_object_value(
                subscription_field, "id"
            )

        if not stripe_subscription_id:
            return False

        stripe_subscription = await stripe_client.retrieve_subscription(
            str(stripe_subscription_id)
        )

        if subscription is None:
            subscription = Subscription(user_id=user_id)
            session.add(subscription)

        was_paid = subscription.status in PAID_ACCESS_STATUSES
        changed = self._apply_subscription_object(
            subscription,
            stripe_subscription,
            default_plan_id=checkout.plan_id,
        )
        if changed and not was_paid and subscription.status in PAID_ACCESS_STATUSES:
            await log_event(
                session,
                user_id=user_id,
                event=EventCategory.billing_subscription_activated,
                metadata={
                    "stripe_subscription_id": str(stripe_subscription_id),
                    "plan_id": str(checkout.plan_id),
                    "source": "checkout_sync",
                },
            )

        await session.commit()
        return changed

    async def get_pending_checkout(
        self, session: AsyncSession, user_id: int
    ) -> Optional[PendingCheckoutResponse]:
        """
        Retrieve the pending, non-expired checkout session for a user.

        Returns None if no pending checkout exists or if it has expired.

        Args:
            session: AsyncSession for database access.
            user_id: The user's ID.

        Returns:
            PendingCheckoutResponse if a valid pending checkout exists, None otherwise.
        """
        result = await session.execute(
            select(CheckoutSession)
            .options(selectinload(CheckoutSession.plan))
            .where(
                CheckoutSession.user_id == user_id,
                CheckoutSession.status == CheckoutStatus.pending,
            )
        )
        checkout = result.scalar_one_or_none()

        if checkout is None:
            return None

        # Check if the checkout session has expired
        if checkout.expires_at < datetime.now(checkout.expires_at.tzinfo):
            return None

        # Return non-expired pending checkout
        return PendingCheckoutResponse(
            stripe_session_id=checkout.stripe_session_id,
            plan_name=checkout.plan.name,
            created_at=checkout.created_at,
        )

    async def create_checkout_session(
        self,
        session: AsyncSession,
        user_id: int,
        stripe_client: StripeClient,
        settings: Settings,
        customer_email: str = "",
    ) -> str:
        """
        Create or resume a Stripe checkout session for the Pro plan.

        Reuses an existing pending, non-expired CheckoutSession if available.
        If the existing session is expired, marks it as expired and creates a new one.
        On Stripe errors (APIConnectionError, APIError), raises the error
        (caller translates to HTTP 503).

        Args:
            session: AsyncSession for database access.
            user_id: The user's ID.
            stripe_client: StripeClient for Stripe API calls.
            settings: Settings object with frontend_hostname and Stripe config.
            customer_email: Email to prefill in Stripe Checkout.

        Returns:
            Stripe checkout session URL.

        Raises:
            HTTPException: If user is already on Pro/Enterprise plan.
            stripe.APIConnectionError: If unable to connect to Stripe (caller → 503).
            stripe.APIError: On other Stripe API errors (caller → 503).
        """
        from fastapi import HTTPException

        # Check if user is already on Pro or Enterprise plan
        effective_plan = await self.get_effective_plan(session, user_id)
        if effective_plan.name in (PlanName.pro, PlanName.enterprise):
            raise HTTPException(
                status_code=400,
                detail="Already on Pro or Enterprise plan.",
            )

        # Check for existing pending checkout
        existing_checkout = await session.execute(
            select(CheckoutSession).where(
                CheckoutSession.user_id == user_id,
                CheckoutSession.status == CheckoutStatus.pending,
            )
        )
        existing = existing_checkout.scalar_one_or_none()

        # If an existing checkout has a usable URL, resume it; otherwise replace it
        now_tz = datetime.now(timezone.utc)
        if existing is not None:
            if existing.expires_at > now_tz and existing.checkout_url:
                return existing.checkout_url

            existing.status = CheckoutStatus.expired
            await session.commit()

        # Get the Pro plan to retrieve its stripe_price_id
        pro_plan_result = await session.execute(
            select(Plan).where(Plan.name == PlanName.pro)
        )
        pro_plan = pro_plan_result.scalar_one()

        # Build redirect URLs
        success_url = (
            f"{settings.frontend_hostname}/dashboard"
            "?billing_status=success&tab=billing"
        )
        cancel_url = (
            f"{settings.frontend_hostname}/dashboard"
            "?billing_status=cancelled&tab=billing"
        )

        # Plan rows seeded before Stripe configuration may not have the price ID;
        # settings provides the configured fallback.
        price_id = pro_plan.stripe_price_id or settings.stripe.pro_price_id

        # Create new Stripe checkout session
        # This may raise stripe.APIConnectionError or stripe.APIError
        stripe_session = await stripe_client.create_checkout_session(
            price_id=price_id,
            success_url=success_url,
            cancel_url=cancel_url,
            customer_email=customer_email,
            metadata={"user_id": str(user_id)},
            subscription_data={
                "metadata": {
                    "user_id": str(user_id),
                    "plan_id": str(pro_plan.id),
                }
            },
        )

        # Persist CheckoutSession row only after successful Stripe call
        expires_at = now_tz + timedelta(hours=24)
        checkout_session = CheckoutSession(
            user_id=user_id,
            stripe_session_id=stripe_session.id,
            checkout_url=stripe_session.url,
            plan_id=pro_plan.id,
            status=CheckoutStatus.pending,
            expires_at=expires_at,
        )
        session.add(checkout_session)
        await session.commit()

        return stripe_session.url

    async def cancel_pending_checkout(
        self, session: AsyncSession, user_id: int
    ) -> None:
        """
        Delete the pending CheckoutSession for a user.

        User remains on their current plan (usually Free).

        Args:
            session: AsyncSession for database access.
            user_id: The user's ID.
        """
        # Find and delete the pending checkout session
        result = await session.execute(
            select(CheckoutSession).where(
                CheckoutSession.user_id == user_id,
                CheckoutSession.status == CheckoutStatus.pending,
            )
        )
        checkout = result.scalar_one_or_none()

        if checkout is not None:
            await session.delete(checkout)
            await session.commit()

    async def cancel_subscription(
        self,
        session: AsyncSession,
        user_id: int,
        stripe_client: StripeClient,
    ) -> datetime | None:
        """
        Schedule subscription cancellation at the end of the current billing period.

        Updates cancel_at_period_end=True and stores the scheduled cancellation date.

        Args:
            session: AsyncSession for database access.
            user_id: The user's ID.
            stripe_client: StripeClient for Stripe API calls.

        Returns:
            The scheduled cancellation date (current_period_end).

        Raises:
            HTTPException: If no active subscription to cancel.
            stripe.APIConnectionError: If unable to connect to Stripe.
            stripe.APIError: On other Stripe API errors.
        """
        from fastapi import HTTPException

        # Get user's subscription
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == user_id)
        )
        subscription = result.scalar_one_or_none()

        if subscription is None or subscription.status not in PAID_ACCESS_STATUSES:
            raise HTTPException(
                status_code=400,
                detail="No active subscription to cancel.",
            )

        # Call Stripe to cancel at period end
        # This may raise stripe.APIConnectionError or stripe.APIError
        await stripe_client.cancel_subscription_at_period_end(
            subscription.stripe_subscription_id
        )

        # Update local subscription record
        subscription.cancel_at_period_end = True
        subscription.canceled_at = datetime.now(timezone.utc)
        await session.commit()

        return subscription.current_period_end

    async def reactivate_subscription(
        self,
        session: AsyncSession,
        user_id: int,
        stripe_client: StripeClient,
    ) -> None:
        """
        Remove the cancel_at_period_end flag from a subscription.

        Reactivates a subscription that was scheduled to cancel.

        Args:
            session: AsyncSession for database access.
            user_id: The user's ID.
            stripe_client: StripeClient for Stripe API calls.

        Raises:
            HTTPException: If subscription is not in a cancellable-pending state.
            stripe.APIConnectionError: If unable to connect to Stripe.
            stripe.APIError: On other Stripe API errors.
        """
        from fastapi import HTTPException

        # Get user's subscription
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == user_id)
        )
        subscription = result.scalar_one_or_none()

        if (
            subscription is None
            or subscription.status not in PAID_ACCESS_STATUSES
            or not subscription.cancel_at_period_end
        ):
            raise HTTPException(
                status_code=400,
                detail="Subscription is not in a cancellable-pending state.",
            )

        # Call Stripe to reactivate
        # This may raise stripe.APIConnectionError or stripe.APIError
        await stripe_client.reactivate_subscription(
            subscription.stripe_subscription_id
        )

        # Update local subscription record
        subscription.cancel_at_period_end = False
        await session.commit()

    async def handle_webhook_event(
        self,
        session: AsyncSession,
        event: stripe.Event,
        stripe_client: StripeClient | None = None,
    ) -> None:
        """
        Handle a Stripe webhook event with idempotency guard.

        Idempotency: Check if event was already processed via StripeEvent table.
        If already processed, return silently. Otherwise, dispatch to appropriate
        handler based on event.type, then record the event as processed.

        Unknown/missing stripe_subscription_id: Log at WARNING and return 200
        (do not error — avoids Stripe retries).

        Unparseable events: Log at WARNING (payload truncated to 1 KB), do not
        insert StripeEvent row.

        Args:
            session: AsyncSession for database access.
            event: Stripe Event object.
            stripe_client: Optional StripeClient (unused in handlers currently).

        Returns:
            None
        """
        # Idempotency guard: check if event already processed
        existing = await session.execute(
            select(StripeEvent).where(StripeEvent.stripe_event_id == event.id)
        )
        if existing.scalar_one_or_none():
            logger.info(f"Event {event.id} already processed, skipping.")
            return  # Already processed, silently return

        # Dispatch to appropriate handler based on event type
        handlers = {
            "checkout.session.completed": self._handle_checkout_completed,
            "customer.subscription.created": self._handle_subscription_created,
            "customer.subscription.updated": self._handle_subscription_updated,
            "customer.subscription.deleted": self._handle_subscription_deleted,
            "invoice.payment_failed": self._handle_payment_failed,
        }

        handler = handlers.get(event.type)
        if handler:
            try:
                await handler(session, event)
            except Exception as e:
                logger.warning(f"Error handling event {event.id}: {e}")
                raise

        # Record event as processed
        session.add(StripeEvent(stripe_event_id=event.id, event_type=event.type))
        await session.commit()

    async def _handle_checkout_completed(
        self, session: AsyncSession, event: stripe.Event
    ) -> None:
        """
        Handle checkout.session.completed event.

        - Find CheckoutSession by stripe_session_id from event data
        - Mark status = completed
        - Extract stripe_customer_id from event data, store on subscription
          (or create if none exists yet)
        """
        try:
            stripe_session_id = event.data["object"]["id"]
            stripe_customer_id = event.data["object"]["customer"]
            stripe_subscription_id = self._stripe_object_value(
                event.data["object"], "subscription"
            )
            if isinstance(stripe_subscription_id, dict | stripe.StripeObject):
                stripe_subscription_id = self._stripe_object_value(
                    stripe_subscription_id, "id"
                )
        except KeyError as e:
            logger.warning(
                f"Malformed checkout.session.completed event {event.id}: missing key {e}"
            )
            return

        # Find CheckoutSession
        result = await session.execute(
            select(CheckoutSession).where(
                CheckoutSession.stripe_session_id == stripe_session_id
            )
        )
        checkout = result.scalar_one_or_none()

        if checkout is None:
            logger.warning(
                f"Event {event.id}: CheckoutSession {stripe_session_id} not found"
            )
            return

        # Mark checkout as completed
        checkout.status = CheckoutStatus.completed
        await session.commit()

        # Find or create Subscription for this user
        result = await session.execute(
            select(Subscription).where(Subscription.user_id == checkout.user_id)
        )
        subscription = result.scalar_one_or_none()

        if subscription is None:
            # Create a new subscription with the customer ID
            subscription = Subscription(
                user_id=checkout.user_id,
                plan_id=checkout.plan_id,
                status=None,  # Waiting for subscription.created webhook
                stripe_customer_id=stripe_customer_id,
                stripe_subscription_id=(
                    str(stripe_subscription_id) if stripe_subscription_id else None
                ),
            )
            session.add(subscription)
        else:
            # Update existing subscription with customer and subscription IDs
            subscription.stripe_customer_id = stripe_customer_id
            if stripe_subscription_id:
                subscription.stripe_subscription_id = str(stripe_subscription_id)

        await session.commit()

    async def _handle_subscription_created(
        self, session: AsyncSession, event: stripe.Event
    ) -> None:
        """
        Handle customer.subscription.created event.

        Upsert Subscription row with race condition safety using
        insert(...).on_conflict_do_update(...) on user_id index.
        """
        try:
            obj = event.data["object"]
            metadata = obj["metadata"] if "metadata" in obj else {}
            stripe_subscription_id = obj["id"]
            stripe_customer_id = obj["customer"]
            status = self._map_subscription_status(
                obj["status"] if "status" in obj else None
            )
        except (KeyError, ValueError, TypeError) as e:
            logger.warning(
                f"Event {event.id}: Malformed subscription.created event: {e}"
            )
            raise

        user_id = None
        if "user_id" in metadata:
            try:
                user_id = int(metadata["user_id"])
            except (ValueError, TypeError):
                user_id = None

        existing_conditions = [
            Subscription.stripe_subscription_id == stripe_subscription_id
        ]
        if stripe_customer_id:
            existing_conditions.append(
                Subscription.stripe_customer_id == stripe_customer_id
            )
        existing_result = await session.execute(
            select(Subscription).where(or_(*existing_conditions))
        )
        existing = existing_result.scalar_one_or_none()
        if user_id is None and existing is not None:
            user_id = existing.user_id

        if user_id is None:
            raise ValueError(
                f"Event {event.id}: unable to resolve user for subscription "
                f"{stripe_subscription_id}"
            )

        plan_id = None
        if "plan_id" in metadata:
            try:
                plan_id = int(metadata["plan_id"])
            except (ValueError, TypeError):
                plan_id = None
        if plan_id is None and existing is not None:
            plan_id = existing.plan_id

        if plan_id is None:
            pro_result = await session.execute(
                select(Plan).where(Plan.name == PlanName.pro)
            )
            pro_plan = pro_result.scalar_one_or_none()
            if pro_plan is None:
                raise ValueError(f"Event {event.id}: Pro plan not found in database")
            plan_id = pro_plan.id

        values_dict = {
            "stripe_subscription_id": stripe_subscription_id,
            "stripe_customer_id": stripe_customer_id,
            "status": status,
            "current_period_start": self._timestamp(
                self._stripe_object_value(obj, "current_period_start")
            ),
            "current_period_end": self._timestamp(
                self._stripe_object_value(obj, "current_period_end")
            ),
            "plan_id": plan_id,
            "updated_at": datetime.now(timezone.utc),
        }

        stmt = (
            insert(Subscription)
            .values(user_id=user_id, **values_dict)
            .on_conflict_do_update(
                index_elements=[Subscription.user_id],
                set_=values_dict,
            )
        )
        await session.execute(stmt)

        if status in PAID_ACCESS_STATUSES:
            await log_event(
                session,
                user_id=user_id,
                event=EventCategory.billing_subscription_activated,
                metadata={
                    "stripe_subscription_id": str(stripe_subscription_id),
                    "plan_id": str(plan_id),
                },
            )

        await session.commit()

    async def _handle_subscription_updated(
        self, session: AsyncSession, event: stripe.Event
    ) -> None:
        """
        Handle customer.subscription.updated event.

        Look up Subscription by stripe_subscription_id and update:
        - status
        - current_period_start
        - current_period_end
        - cancel_at_period_end
        - canceled_at
        """
        try:
            obj = event.data["object"]
            stripe_subscription_id = obj["id"]
            stripe_customer_id = self._stripe_object_value(obj, "customer")
        except KeyError as e:
            logger.warning(
                f"Event {event.id}: Malformed subscription.updated event: {e}"
            )
            raise

        lookup_conditions = [
            Subscription.stripe_subscription_id == stripe_subscription_id
        ]
        if stripe_customer_id:
            lookup_conditions.append(
                Subscription.stripe_customer_id == stripe_customer_id
            )
        result = await session.execute(
            select(Subscription).where(or_(*lookup_conditions))
        )
        subscription = result.scalar_one_or_none()

        if subscription is None:
            logger.warning(
                f"Event {event.id}: Subscription {stripe_subscription_id} not found"
            )
            return

        changed = self._apply_subscription_object(subscription, obj)
        if changed:
            await log_event(
                session,
                user_id=subscription.user_id,
                event=EventCategory.billing_subscription_updated,
                metadata={"stripe_subscription_id": str(stripe_subscription_id)},
            )

        await session.commit()

    async def _handle_subscription_deleted(
        self, session: AsyncSession, event: stripe.Event
    ) -> None:
        """
        Handle customer.subscription.deleted event.

        Look up Subscription by stripe_subscription_id and set:
        - status = canceled
        - canceled_at = now()
        """
        try:
            obj = event.data["object"]
            stripe_subscription_id = obj["id"]
            stripe_customer_id = self._stripe_object_value(obj, "customer")
        except KeyError as e:
            logger.warning(
                f"Event {event.id}: Malformed subscription.deleted event: missing key {e}"
            )
            raise

        lookup_conditions = [
            Subscription.stripe_subscription_id == stripe_subscription_id
        ]
        if stripe_customer_id:
            lookup_conditions.append(
                Subscription.stripe_customer_id == stripe_customer_id
            )
        result = await session.execute(
            select(Subscription).where(or_(*lookup_conditions))
        )
        subscription = result.scalar_one_or_none()

        if subscription is None:
            logger.warning(
                f"Event {event.id}: Subscription {stripe_subscription_id} not found"
            )
            return

        subscription.status = SubscriptionStatus.canceled
        subscription.canceled_at = datetime.now(timezone.utc)

        await log_event(
            session,
            user_id=subscription.user_id,
            event=EventCategory.billing_subscription_canceled,
            metadata={"stripe_subscription_id": str(stripe_subscription_id)},
        )

        await session.commit()

    async def _handle_payment_failed(
        self, session: AsyncSession, event: stripe.Event
    ) -> None:
        """
        Handle invoice.payment_failed event.

        Look up Subscription by stripe_customer_id (from invoice object)
        and set status = past_due.
        """
        try:
            invoice_obj = event.data["object"]
            stripe_customer_id = invoice_obj["customer"]
        except KeyError as e:
            logger.warning(
                f"Event {event.id}: Malformed invoice.payment_failed event: missing key {e}"
            )
            return

        # Find subscription by customer ID
        result = await session.execute(
            select(Subscription).where(
                Subscription.stripe_customer_id == stripe_customer_id
            )
        )
        subscription = result.scalar_one_or_none()

        if subscription is None:
            logger.warning(
                f"Event {event.id}: Subscription with customer {stripe_customer_id} not found"
            )
            return

        # Set status to past_due
        subscription.status = SubscriptionStatus.past_due

        await log_event(
            session,
            user_id=subscription.user_id,
            event=EventCategory.billing_subscription_updated,
            metadata={
                "stripe_customer_id": stripe_customer_id,
                "status": SubscriptionStatus.past_due.value,
            },
        )

        await session.commit()

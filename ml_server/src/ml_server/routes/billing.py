"""
Billing API endpoints for plan retrieval, subscription management, and checkout.

Provides endpoints for:
- Retrieving available plans (public)
- Viewing subscription details (authenticated)
- Creating/resuming checkout sessions (authenticated)
- Canceling checkout sessions (authenticated)
- Scheduling/reactivating subscription cancellation (authenticated)
- Submitting Enterprise contact-sales inquiries (authenticated)
"""

import logging
from typing import Annotated

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from src.ml_server.conf.settings import Settings
from src.ml_server.dependencies.current_user import get_current_user
from src.ml_server.dependencies.db import get_session
from src.ml_server.dependencies.settings import get_settings
from src.ml_server.models.audit_log import EventCategory
from src.ml_server.models.user import User
from src.ml_server.schemas.billing import (
    CancelResponse,
    CheckoutResponse,
    ContactSalesRequest,
    PlanResponse,
    SubscriptionResponse,
)
from src.ml_server.services.audit_log import log_event
from src.ml_server.services.billing import BillingService
from src.ml_server.services.email import send_sales_inquiry_email
from src.ml_server.services.stripe_client import StripeClient

router = APIRouter(prefix="/api/billing", tags=["billing"])
logger = logging.getLogger(__name__)


@router.get("/plans", status_code=200, response_model=list[PlanResponse])
async def get_plans(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[PlanResponse]:
    """
    Retrieve all available plans.

    No authentication required. Returns a list of all 3 plans (Free, Pro, Enterprise)
    with their quota limits, pricing, and feature information.

    Returns:
        200: List of all available plans.
    """
    billing_service = BillingService()
    plans = await billing_service.get_plans(session)
    return [PlanResponse.model_validate(plan) for plan in plans]


@router.get("/subscription", status_code=200, response_model=SubscriptionResponse)
async def get_subscription(
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SubscriptionResponse:
    """
    Retrieve the current subscription details for the authenticated user.

    Returns subscription state including the current plan, effective plan, billing
    period dates, cancellation status, and any pending checkout session.

    Returns:
        200: SubscriptionResponse with current subscription details.
    """
    billing_service = BillingService()
    if settings.stripe and settings.stripe.secret_key:
        try:
            stripe_client = StripeClient(
                settings.stripe.secret_key.get_secret_value()
            )
            await billing_service.sync_subscription_from_stripe(
                session, user.id, stripe_client
            )
        except Exception as e:
            logger.warning("Unable to sync subscription from Stripe: %s", e)
    return await billing_service.get_subscription(session, user.id)


@router.post("/checkout", status_code=200, response_model=CheckoutResponse)
async def create_checkout(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CheckoutResponse:
    """
    Initiate a Pro plan checkout session or resume an existing one.

    If a pending, non-expired checkout session already exists, returns its URL.
    Otherwise, creates a new Stripe checkout session and stores it server-side.

    Frontend redirects to checkout_url in the browser — no server-side redirect.

    Request body is empty: {}

    Returns:
        200: CheckoutResponse with checkout_url pointing to Stripe checkout.

    Raises:
        400: If user is already on Pro or Enterprise plan.
        503: If Stripe is misconfigured or unreachable.
    """
    # Validate Stripe is configured
    if not settings.stripe or not settings.stripe.secret_key:
        raise HTTPException(
            status_code=503,
            detail="Stripe payment processing is not available. Please contact support.",
        )

    billing_service = BillingService()
    stripe_client = StripeClient(settings.stripe.secret_key.get_secret_value())

    try:
        checkout_url = await billing_service.create_checkout_session(
            session, user.id, stripe_client, settings, customer_email=user.email
        )
        await log_event(
            session,
            user_id=user.id,
            event=EventCategory.billing_checkout_initiated,
            request=request,
            metadata={"plan": "pro"},
        )
    except stripe.error.APIConnectionError as e:
        logger.error("Stripe connection error: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="Unable to connect to payment processor. Please try again later.",
        )
    except stripe.error.StripeError as e:
        logger.error("Stripe API error: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="Payment processor error. Please try again later.",
        )

    await session.commit()
    return CheckoutResponse(checkout_url=checkout_url)


@router.delete("/checkout", status_code=204)
async def cancel_checkout(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
) -> Response:
    """
    Cancel a pending checkout session.

    Deletes the pending CheckoutSession for the user. User remains on their
    current plan (typically Free).

    Returns:
        204: No content on successful cancellation.
    """
    billing_service = BillingService()
    await billing_service.cancel_pending_checkout(session, user.id)
    await log_event(
        session,
        user_id=user.id,
        event=EventCategory.billing_checkout_canceled,
        request=request,
        metadata={"plan": "pro"},
    )
    await session.commit()
    return Response(status_code=204)


@router.post("/cancel", status_code=200, response_model=CancelResponse)
async def cancel_subscription(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CancelResponse:
    """
    Schedule subscription cancellation at the end of the current billing period.

    Sets the cancel_at_period_end flag on the Stripe subscription. The subscription
    remains active until the period end, at which point Stripe will fire a
    customer.subscription.deleted webhook.

    Request body is empty: {}

    Returns:
        200: CancelResponse with the scheduled cancellation date (equals current_period_end).

    Raises:
        400: If user has no active subscription to cancel.
        503: If Stripe is misconfigured or unreachable.
    """
    # Validate Stripe is configured
    if not settings.stripe or not settings.stripe.secret_key:
        raise HTTPException(
            status_code=503,
            detail="Stripe payment processing is not available. Please contact support.",
        )

    billing_service = BillingService()
    stripe_client = StripeClient(settings.stripe.secret_key.get_secret_value())

    try:
        scheduled_date = await billing_service.cancel_subscription(
            session, user.id, stripe_client
        )
    except stripe.error.APIConnectionError as e:
        logger.error("Stripe connection error: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="Unable to connect to payment processor. Please try again later.",
        )
    except stripe.error.StripeError as e:
        logger.error("Stripe API error: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="Payment processor error. Please try again later.",
        )

    await log_event(
        session,
        user_id=user.id,
        event=EventCategory.billing_subscription_canceled,
        request=request,
        metadata={
            "scheduled_cancellation_date": (
                scheduled_date.isoformat() if scheduled_date else "unknown"
            )
        },
    )
    await session.commit()
    return CancelResponse(
        scheduled_cancellation_date=scheduled_date.isoformat() if scheduled_date else ""
    )


@router.post("/reactivate", status_code=204)
async def reactivate_subscription(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    """
    Remove the cancellation schedule from an active subscription.

    Clears the cancel_at_period_end flag, allowing the subscription to continue
    renewing at period end.

    Request body is empty: {}

    Returns:
        204: No content on successful reactivation.

    Raises:
        400: If subscription is not in a cancellable-pending state
             (e.g., already canceled, no subscription, or never scheduled for cancellation).
        503: If Stripe is misconfigured or unreachable.
    """
    # Validate Stripe is configured
    if not settings.stripe or not settings.stripe.secret_key:
        raise HTTPException(
            status_code=503,
            detail="Stripe payment processing is not available. Please contact support.",
        )

    billing_service = BillingService()
    stripe_client = StripeClient(settings.stripe.secret_key.get_secret_value())

    try:
        await billing_service.reactivate_subscription(session, user.id, stripe_client)
    except stripe.error.APIConnectionError as e:
        logger.error("Stripe connection error: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="Unable to connect to payment processor. Please try again later.",
        )
    except stripe.error.StripeError as e:
        logger.error("Stripe API error: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="Payment processor error. Please try again later.",
        )

    await log_event(
        session,
        user_id=user.id,
        event=EventCategory.billing_subscription_reactivated,
        request=request,
        metadata={"source": "billing_dashboard"},
    )
    await session.commit()
    return Response(status_code=204)


@router.post("/contact-sales", status_code=204)
async def contact_sales(
    request: Request,
    body: ContactSalesRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    """
    Submit an Enterprise plan inquiry via contact form.

    Validates all form fields (name, email, company, message) are non-empty,
    then sends an email notification to the sales team.

    Request body:
        {
            "name": "Alice Smith",
            "email": "alice@example.com",
            "company": "Acme Corp",
            "message": "We need custom SLAs..."
        }

    Returns:
        204: No content on successful submission.

    Raises:
        422: If any field is empty (Pydantic validation).
    """
    # Send sales inquiry email
    # In a production system, this would notify sales team and create a CRM ticket
    await send_sales_inquiry_email(
        name=body.name,
        email=body.email,
        company=body.company,
        message=body.message,
        settings=settings,
    )

    logger.info(
        "Sales inquiry submitted by user %d: company=%s, email=%s",
        user.id,
        body.company,
        body.email,
    )

    await log_event(
        session,
        user_id=user.id,
        event=EventCategory.billing_sales_inquiry,
        request=request,
        metadata={"company": body.company, "email": body.email},
    )
    await session.commit()
    return Response(status_code=204)

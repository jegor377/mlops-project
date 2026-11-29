"""
Webhook endpoints for external service integrations.

Currently handles Stripe webhooks for subscription lifecycle events:
- checkout.session.completed
- customer.subscription.created
- customer.subscription.updated
- customer.subscription.deleted
- invoice.payment_failed
"""

import logging
from typing import Annotated

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response

from src.ml_server.conf.settings import Settings
from src.ml_server.dependencies.db import get_session
from src.ml_server.dependencies.settings import get_settings
from src.ml_server.services.billing import BillingService
from src.ml_server.services.stripe_client import StripeClient

router = APIRouter(prefix="", tags=["webhooks"])
logger = logging.getLogger(__name__)


@router.post("/api/webhooks/stripe", status_code=200)
async def stripe_webhook(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    """
    Handle Stripe webhook events for subscription lifecycle.

    Verifies the HMAC signature using the Stripe webhook secret, then dispatches
    to the BillingService for event processing.

    Event types handled:
    - checkout.session.completed: User completed payment
    - customer.subscription.created: Subscription created by Stripe
    - customer.subscription.updated: Subscription details changed
    - customer.subscription.deleted: Subscription canceled
    - invoice.payment_failed: Payment failed

    Returns:
        200: Event accepted or ignored as benign
        400: Request body parse error
        401: Invalid HMAC signature
        500: Internal handler failure so Stripe retries the event

    Raises:
        HTTPException: 400 on JSON parse error, 401 on invalid signature
    """
    # Read raw request body for HMAC verification
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")

    try:
        # Verify HMAC signature using StripeClient
        stripe_client = StripeClient(settings.stripe.secret_key.get_secret_value())
        event = stripe_client.construct_webhook_event(
            payload, sig_header, settings.stripe.webhook_secret.get_secret_value()
        )
    except stripe.SignatureVerificationError:
        raise HTTPException(status_code=401, detail="Invalid signature")
    except Exception as e:
        # JSON parse errors, etc.
        logger.error(f"Webhook parse error: {e}")
        raise HTTPException(status_code=400, detail="Parse error")

    # Handle the webhook event via BillingService
    billing_service = BillingService()
    try:
        await billing_service.handle_webhook_event(session, event)
    except Exception as e:
        logger.exception("Webhook handling failed: %s", e)
        raise HTTPException(status_code=500, detail="Webhook processing failed")

    return Response(status_code=200)

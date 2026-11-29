"""
Thin async wrapper around the Stripe Python SDK for subscription operations.
"""

import logging
import stripe

logger = logging.getLogger(__name__)


class StripeClient:
    """Async wrapper for Stripe SDK operations."""

    def __init__(self, api_key: str):
        """Initialize with Stripe API key.
        
        Args:
            api_key: Stripe secret key
            
        Raises:
            ValueError: If api_key is empty
        """
        if not api_key:
            raise ValueError("Stripe API key cannot be empty")
        
        stripe.api_key = api_key

    async def create_checkout_session(
        self,
        price_id: str,
        success_url: str,
        cancel_url: str,
        customer_email: str,
        metadata: dict[str, str],
        subscription_data: dict[str, dict[str, str]] | None = None,
    ) -> stripe.checkout.Session:
        """Create a Stripe checkout session.
        
        Args:
            price_id: Stripe price ID for the product
            success_url: URL to redirect to on successful checkout
            cancel_url: URL to redirect to if user cancels
            customer_email: Customer email address
            metadata: Additional metadata to attach to the session
            
        Returns:
            Stripe checkout session object
            
        Raises:
            stripe.APIError: If the API call fails
            stripe.APIConnectionError: If unable to connect to Stripe
        """
        session = await stripe.checkout.Session.create_async(
            allowed_payment_method_types=["card"],
            mode="subscription",
            line_items=[
                {
                    "price": price_id,
                    "quantity": 1,
                }
            ],
            success_url=success_url,
            cancel_url=cancel_url,
            customer_email=customer_email,
            metadata=metadata,
            subscription_data=subscription_data or {},
        )
        return session

    async def retrieve_checkout_session(
        self, checkout_session_id: str
    ) -> stripe.checkout.Session:
        """Retrieve a Checkout Session from Stripe."""
        return await stripe.checkout.Session.retrieve_async(checkout_session_id)

    async def retrieve_subscription(
        self, subscription_id: str
    ) -> stripe.Subscription:
        """Retrieve a Subscription from Stripe."""
        return await stripe.Subscription.retrieve_async(subscription_id)

    async def cancel_subscription_at_period_end(
        self, stripe_subscription_id: str
    ) -> stripe.Subscription:
        """Update a subscription to cancel at the end of the current period.
        
        Args:
            stripe_subscription_id: Stripe subscription ID
            
        Returns:
            Updated Stripe subscription object
            
        Raises:
            stripe.APIError: If the API call fails
            stripe.APIConnectionError: If unable to connect to Stripe
        """
        subscription = await stripe.Subscription.modify_async(
            stripe_subscription_id,
            cancel_at_period_end=True,
        )
        return subscription

    async def reactivate_subscription(
        self, stripe_subscription_id: str
    ) -> stripe.Subscription:
        """Remove the cancel_at_period_end flag from a subscription.
        
        Args:
            stripe_subscription_id: Stripe subscription ID
            
        Returns:
            Updated Stripe subscription object
            
        Raises:
            stripe.APIError: If the API call fails
            stripe.APIConnectionError: If unable to connect to Stripe
        """
        subscription = await stripe.Subscription.modify_async(
            stripe_subscription_id,
            cancel_at_period_end=False,
        )
        return subscription

    def construct_webhook_event(
        self, payload: bytes, sig_header: str, secret: str
    ) -> stripe.Event:
        """Verify and construct a Stripe webhook event using HMAC.
        
        Args:
            payload: Raw request body bytes
            sig_header: Stripe-Signature header value
            secret: Webhook signing secret
            
        Returns:
            Verified Stripe event object
            
        Raises:
            stripe.SignatureVerificationError: If signature verification fails
        """
        event = stripe.Webhook.construct_event(
            payload, sig_header, secret
        )
        return event

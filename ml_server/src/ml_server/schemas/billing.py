"""Pydantic schemas for billing API responses and requests."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class PlanResponse(BaseModel):
    """Serialized Plan object for API responses."""

    model_config = ConfigDict(from_attributes=True)

    id: int = Field(..., examples=[1])
    name: str = Field(..., examples=["free", "pro", "enterprise"])
    display_name: str = Field(..., examples=["Free", "Pro", "Enterprise"])
    api_quota: Optional[int] = Field(
        None, examples=[1000, 10000, None], description="Monthly API request quota; None means unlimited"
    )
    pat_limit: Optional[int] = Field(
        None, examples=[2, 10, None], description="Maximum personal access tokens; None means unlimited"
    )
    price_amount: int | None = Field(..., examples=[0, 2900], description="Price in cents (USD)")
    is_self_serve: bool = Field(..., examples=[True, False])
    requires_sales_contact: bool = Field(..., examples=[False, True])


class PendingCheckoutResponse(BaseModel):
    """Details of a pending checkout session."""

    model_config = ConfigDict(from_attributes=True)

    stripe_session_id: str = Field(..., examples=["cs_test_..."])
    plan_name: str = Field(..., examples=["pro"])
    created_at: datetime = Field(..., examples=["2025-01-01T00:00:00Z"])


class SubscriptionResponse(BaseModel):
    """Complete subscription details including plan and billing information."""

    model_config = ConfigDict(from_attributes=True)

    plan: PlanResponse = Field(
        ..., description="Subscription plan; Free when the user has no subscription"
    )
    effective_plan: PlanResponse = Field(
        ..., description="Effective plan (Free or subscribed plan); always present"
    )
    status: Optional[str] = Field(
        None,
        examples=["active", "trialing", "past_due", "canceled", "unpaid", None],
        description="Subscription status from Stripe; None if no subscription",
    )
    current_period_start: Optional[datetime] = Field(
        None, examples=["2025-01-01T00:00:00Z"], description="Billing period start date"
    )
    current_period_end: Optional[datetime] = Field(
        None, examples=["2025-02-01T00:00:00Z"], description="Billing period end date"
    )
    cancel_at_period_end: bool = Field(
        False, examples=[False, True], description="Whether cancellation is scheduled at period end"
    )
    scheduled_cancellation_date: Optional[datetime] = Field(
        None, examples=["2025-02-01T00:00:00Z"], description="When subscription will cancel (same as current_period_end)"
    )
    pending_checkout: Optional[PendingCheckoutResponse] = Field(
        None, description="Pending Stripe checkout session, if any"
    )


class CheckoutResponse(BaseModel):
    """Response after initiating checkout."""

    checkout_url: str = Field(..., examples=["https://checkout.stripe.com/pay/cs_..."])


class CancelResponse(BaseModel):
    """Response after scheduling subscription cancellation."""

    scheduled_cancellation_date: str = Field(
        ..., examples=["2025-02-01T00:00:00Z"], description="ISO 8601 datetime when subscription will cancel"
    )


class ContactSalesRequest(BaseModel):
    """Request to contact sales for Enterprise plan inquiry."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(
        ...,
        min_length=1,
        examples=["Alice Smith"],
        description="Full name of the person making the inquiry",
    )
    email: str = Field(
        ...,
        min_length=1,
        examples=["alice@example.com"],
        description="Email address for follow-up",
    )
    company: str = Field(
        ...,
        min_length=1,
        examples=["Acme Corp"],
        description="Company name",
    )
    message: str = Field(
        ...,
        min_length=1,
        examples=["We need custom SLAs and high throughput..."],
        description="Custom requirements or message",
    )


class CancelSubscriptionRequest(BaseModel):
    """Request to cancel subscription (empty body)."""

    pass


class ReactivateSubscriptionRequest(BaseModel):
    """Request to reactivate subscription (empty body)."""

    pass


class ErrorResponse(BaseModel):
    """Standard error response."""

    detail: str = Field(..., examples=["User not found", "PAT limit exceeded"])

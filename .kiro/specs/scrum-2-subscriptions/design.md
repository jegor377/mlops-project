# Design Document: Subscription Billing Infrastructure

## Overview

This document describes the technical design for end-to-end subscription management in Volta — covering plan definitions, Stripe payment processing, webhook synchronization, plan limit enforcement, and the Billing UI.

The design integrates with the existing FastAPI/SQLAlchemy/Redis/React stack without introducing new infrastructure components. Stripe is the sole payment processor; Free plan access requires no payment; Enterprise plan goes through a contact-sales form rather than Stripe checkout.

### Key Design Decisions

1. **Plans are seeded at migration time, not created via API.** Plan records are static and inserted via Alembic seed migration. Stripe product/price IDs are loaded from environment config and stored in the plan row, keeping them in sync with the manually-created Stripe dashboard entries.

2. **Effective plan is computed at request time, not cached.** The `Plan_Enforcer` resolves effective plan from subscription status on every authorization check, trading a small DB read for correctness and simplicity. Redis caching is deferred to a later optimization sprint.

3. **Monthly quota is tracked in Redis.** The existing `rtm:{user_id}` monthly counter is reused for quota enforcement, extended to compare against the per-plan limit rather than the fixed `daily_request_limit` setting.

4. **Webhook idempotency via Stripe event ID.** A `processed_stripe_event_ids` set in the webhook handler prevents double-processing. A `StripeEvent` table stores processed event IDs.

5. **Checkout sessions stored server-side.** The `CheckoutSession` model holds the Stripe session ID, allowing the backend to redirect returning users to the same session rather than creating a new one.

6. **PAT limit enforcement is driven entirely by the `Plan` row.** The global `pat_count_limit` setting is removed; the `pat_limit` column seeded into each plan row is the single source of truth for PAT limits across all plans, including Free.

---

## Architecture

```mermaid
flowchart TD
    subgraph Frontend
        BT[Billing Tab]
        PP[Plans Page / Upgrade Modal]
        CS[Contact Sales Form]
    end

    subgraph Backend - New
        BR[routes/billing.py]
        BS[services/billing.py]
        SP[services/stripe_client.py]
        WH[routes/webhooks.py]
        PE[dependencies/plan_enforcer.py]
    end

    subgraph Backend - Modified
        RL[dependencies/rate_limit.py]
        PAT[routes/pat.py]
        CFG[conf/settings.py]
    end

    subgraph External
        STRIPE[Stripe API]
        STRIPE_WH[Stripe Webhooks]
    end

    subgraph Database
        PL[(plans)]
        SUB[(subscriptions)]
        CS_DB[(checkout_sessions)]
        EVT[(stripe_events)]
    end

    BT --> BR
    PP --> BR
    CS --> BR
    BR --> BS
    BS --> SP
    SP --> STRIPE
    STRIPE_WH --> WH
    WH --> BS
    BS --> PL & SUB & CS_DB & EVT
    PE --> SUB & PL
    RL --> PE
    PAT --> PE
```

### Request Flow: Inference with Quota Enforcement

```mermaid
sequenceDiagram
    participant Client
    participant FastAPI
    participant "check_rate_limit (modified)"
    participant Redis
    participant DB

    Client->>FastAPI: POST /api/predict (Bearer token)
    FastAPI->>"check_rate_limit (modified)": validate PAT + quota
    "check_rate_limit (modified)"-->>DB: get_effective_plan(user_id)
    DB-->>"check_rate_limit (modified)": plan + monthly_quota
    "check_rate_limit (modified)"-->>Redis: INCR rtm:{user_id}
    Redis-->>"check_rate_limit (modified)": current_count
    alt count > monthly_quota
        "check_rate_limit (modified)"-->>Client: HTTP 429 quota exceeded
    else within quota
        "check_rate_limit (modified)"-->>FastAPI: PAT (authorized)
        FastAPI-->>Client: inference response
    end
```

> **Over-count note:** The counter is incremented before the quota check (INCR then compare). This means a request that pushes the counter over the limit is itself counted even though it is rejected. The counter may therefore exceed the quota by at most 1 per quota-boundary crossing. This is an intentional compromise: it avoids a read-before-write race condition and keeps the pipeline atomic. The over-count self-corrects at the next monthly reset.

### Webhook Flow

```mermaid
sequenceDiagram
    participant Stripe
    participant POST /api/webhooks/stripe
    participant BillingService
    participant DB

    Stripe->>POST /api/webhooks/stripe: event payload + signature
    POST /api/webhooks/stripe->>POST /api/webhooks/stripe: verify HMAC signature
    alt invalid signature
        POST /api/webhooks/stripe-->>Stripe: HTTP 401
    end
    POST /api/webhooks/stripe->>DB: check StripeEvent(event_id)
    alt already processed
        POST /api/webhooks/stripe-->>Stripe: HTTP 200 (idempotent)
    end
    POST /api/webhooks/stripe->>BillingService: dispatch(event_type, data)
    BillingService->>DB: upsert Subscription / CheckoutSession
    BillingService->>DB: insert StripeEvent(event_id)
    POST /api/webhooks/stripe-->>Stripe: HTTP 200
```

---

## Components and Interfaces

### New Backend Files

| File | Responsibility |
|---|---|
| `models/plan.py` | `PlanName` enum + `Plan` ORM model |
| `models/subscription.py` | `Subscription` ORM model |
| `models/checkout_session.py` | `CheckoutSession` ORM model |
| `models/stripe_event.py` | `StripeEvent` idempotency table |
| `schemas/billing.py` | Pydantic request/response schemas |
| `services/billing.py` | `BillingService` — all subscription business logic |
| `services/stripe_client.py` | Thin async wrapper around `stripe` Python SDK |
| `routes/billing.py` | Session-authenticated billing REST endpoints |
| `routes/webhooks.py` | Public Stripe webhook endpoint |
| `dependencies/plan_enforcer.py` | FastAPI dependency resolving effective plan |

### Modified Files

| File | Change |
|---|---|
| `conf/settings.py` | Add Stripe settings (`StripeSettings` nested model); remove `pat_count_limit` setting |
| `dependencies/rate_limit.py` | Replace fixed `daily_request_limit` quota check with per-plan monthly quota |
| `routes/pat.py` | Replace hard-coded `pat_count_limit` check with per-plan PAT limit from effective plan |
| `app.py` | Register `billing_router` and `webhooks_router` |
| `models/audit_log.py` | Add subscription-related `EventCategory` entries |

### Service Interface: `BillingService`

```python
class BillingService:
    async def get_plans(self, session: AsyncSession) -> list[Plan]
    async def get_subscription(self, session: AsyncSession, user_id: int) -> SubscriptionDetail
    async def get_effective_plan(self, session: AsyncSession, user_id: int) -> Plan
    async def create_checkout_session(
        self, session: AsyncSession, user_id: int, stripe: StripeClient
    ) -> str  # returns Stripe checkout URL
    async def cancel_pending_checkout(self, session: AsyncSession, user_id: int) -> None
    async def cancel_subscription(
        self, session: AsyncSession, user_id: int, stripe: StripeClient
    ) -> None
    async def reactivate_subscription(
        self, session: AsyncSession, user_id: int, stripe: StripeClient
    ) -> None
    async def handle_webhook_event(
        self, session: AsyncSession, event: StripeWebhookEvent
    ) -> None
```

### Service Interface: `StripeClient`

```python
class StripeClient:
    async def create_checkout_session(
        self,
        price_id: str,
        success_url: str,
        cancel_url: str,
        customer_email: str,
        metadata: dict,
    ) -> stripe.checkout.Session

    async def cancel_subscription_at_period_end(
        self, stripe_subscription_id: str
    ) -> stripe.Subscription

    async def reactivate_subscription(
        self, stripe_subscription_id: str
    ) -> stripe.Subscription

    def construct_webhook_event(
        self, payload: bytes, sig_header: str, secret: str
    ) -> stripe.Event
```

---

## Data Models

### `Plan`

```python
class PlanName(str, enum.Enum):
    """Canonical plan identifiers — used instead of raw string literals."""
    free = "free"
    pro = "pro"
    enterprise = "enterprise"


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    # PlanName enum value: "free" | "pro" | "enterprise"
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    stripe_price_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # None = unlimited; 0 = no access
    api_quota: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pat_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # cents (USD); 0 for Free
    price_amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    requires_sales_contact: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_self_serve: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
```

**Seed data** (inserted in Alembic migration):

| name | api_quota | pat_limit | price_amount | is_self_serve | requires_sales_contact |
|---|---|---|---|---|---|
| free | 1000 | 2 | 0 | False | False |
| pro | 10000 | 10 | 2900 | True | False |
| enterprise | NULL | NULL | NULL | False | True |

### `Subscription`

```python
class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        unique=True,  # one active subscription per user
    )
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("plans.id"), nullable=False
    )
    status: Mapped[SubscriptionStatus | None] = mapped_column(
        Enum(SubscriptionStatus), nullable=True
    )
    stripe_subscription_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True, index=True
    )
    stripe_customer_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    current_period_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    canceled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    plan: Mapped["Plan"] = relationship("Plan")
    user: Mapped["User"] = relationship("User")
```

**`SubscriptionStatus` enum:**

```python
class SubscriptionStatus(str, enum.Enum):
    active = "active"
    trialing = "trialing"
    past_due = "past_due"
    canceled = "canceled"
    unpaid = "unpaid"
    incomplete = "incomplete"
    incomplete_expired = "incomplete_expired"
```

**Statuses granting paid access:** `{active, trialing}`

> **Null status:** Users who have never subscribed (Free plan, no Stripe interaction) have no `Subscription` row at all. When a `Subscription` row does exist but no Stripe subscription has been created yet (e.g., between checkout initiation and webhook delivery), `status` is `NULL`. `get_effective_plan` handles this correctly: `None not in PAID_ACCESS_STATUSES` evaluates to `True`, so the Free plan is returned.

### `CheckoutSession`

```python
class CheckoutSession(Base):
    __tablename__ = "checkout_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stripe_session_id: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False, index=True
    )
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"), nullable=False)
    status: Mapped[CheckoutStatus] = mapped_column(
        Enum(CheckoutStatus), nullable=False, default=CheckoutStatus.pending
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )  # Stripe session expires in 24 hours; store for cleanup

    plan: Mapped["Plan"] = relationship("Plan")
    user: Mapped["User"] = relationship("User")
```

**`CheckoutStatus` enum:** `pending | completed | canceled | expired`

### `StripeEvent`

```python
class StripeEvent(Base):
    __tablename__ = "stripe_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    stripe_event_id: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
```

### Database Indexes (beyond primary keys)

| Table | Index | Columns |
|---|---|---|
| subscriptions | idx_sub_user_id | user_id |
| subscriptions | idx_sub_stripe_sub_id | stripe_subscription_id |
| subscriptions | idx_sub_stripe_customer_id | stripe_customer_id |
| checkout_sessions | idx_cs_user_id | user_id |
| checkout_sessions | idx_cs_stripe_session_id | stripe_session_id |
| stripe_events | idx_se_stripe_event_id | stripe_event_id |

### Entity Relationship

```mermaid
erDiagram
    users ||--o| subscriptions : "has"
    users ||--o{ checkout_sessions : "initiates"
    plans ||--o{ subscriptions : "defines"
    plans ||--o{ checkout_sessions : "targets"
    stripe_events }o--|| subscriptions : "updates"

    plans {
        int id PK
        string name
        string display_name
        string stripe_price_id
        int api_quota
        int pat_limit
        int price_amount
        bool requires_sales_contact
        bool is_self_serve
    }
    subscriptions {
        int id PK
        int user_id FK
        int plan_id FK
        string status
        string stripe_subscription_id
        string stripe_customer_id
        datetime current_period_start
        datetime current_period_end
        bool cancel_at_period_end
        datetime canceled_at
    }
    checkout_sessions {
        int id PK
        int user_id FK
        int plan_id FK
        string stripe_session_id
        string status
        datetime expires_at
    }
    stripe_events {
        int id PK
        string stripe_event_id
        string event_type
        datetime processed_at
    }
```

---

## Stripe Integration Design

### Stripe SDK Dependency

Add `stripe>=12.0.0` to `ml_server/pyproject.toml`. Use the official `stripe` Python SDK in async mode via `stripe.set_api_key()` and `await stripe.checkout.Session.create_async(...)`.

### Settings Extension

```python
class StripeSettings(BaseModel):
    secret_key: SecretStr
    webhook_secret: SecretStr
    pro_price_id: str
    # optional — set once a Stripe customer is created per user
    # stored in Subscription.stripe_customer_id; not in settings

class Settings(BaseSettings):
    ...
    stripe: StripeSettings  # loaded from /run/secrets/stripe or .env STRIPE__*
```

Validation at startup: if `settings.stripe.secret_key` is empty, `BillingService` raises `ImproperlyConfigured` and billing routes return HTTP 503 (Stripe unavailable).

### Checkout Session Creation

```
POST /api/billing/checkout
  → BillingService.create_checkout_session(user_id)
  → Check for existing pending, non-expired CheckoutSession for user
    → If exists: return stripe_session_url from existing session
    → If not: call StripeClient.create_checkout_session(...)
      success_url = f"{settings.frontend_hostname}/dashboard?billing_status=success"
      cancel_url  = f"{settings.frontend_hostname}/dashboard?billing_status=cancelled"
      metadata    = {"user_id": str(user_id)}
  → Persist CheckoutSession(user_id, stripe_session_id, plan_id=pro_plan_id, status=pending)
  → Return {"checkout_url": session.url}
```

The frontend redirects the browser to `checkout_url` — no server-side redirect, keeping the SPA routing intact.

### Webhook Endpoint

`POST /api/webhooks/stripe` — **no auth dependency** (Stripe cannot send session cookies).

```python
@router.post("/api/webhooks/stripe", status_code=200)
async def stripe_webhook(request: Request, session: AsyncSession = Depends(get_session)):
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature", "")
    settings: Settings = request.app.state.settings

    try:
        event = stripe_client.construct_webhook_event(
            payload, sig_header, settings.stripe.webhook_secret.get_secret_value()
        )
    except stripe.SignatureVerificationError:
        raise HTTPException(status_code=401, detail="Invalid signature")
    except Exception:
        raise HTTPException(status_code=400, detail="Parse error")

    await billing_service.handle_webhook_event(session, event)
    return Response(status_code=200)
```

### Webhook Event Handlers (in `BillingService.handle_webhook_event`)

```python
EVENT_HANDLERS = {
    "checkout.session.completed":      _handle_checkout_completed,
    "customer.subscription.created":   _handle_subscription_created,
    "customer.subscription.updated":   _handle_subscription_updated,
    "customer.subscription.deleted":   _handle_subscription_deleted,
    "invoice.payment_failed":          _handle_payment_failed,
}
```

**Idempotency guard** (runs before any handler):

```python
existing = await session.execute(
    select(StripeEvent).where(StripeEvent.stripe_event_id == event.id)
)
if existing.scalar_one_or_none():
    return  # already processed — return 200 silently
```

After successful processing:
```python
session.add(StripeEvent(stripe_event_id=event.id, event_type=event.type))
await session.commit()
```

**`checkout.session.completed`:**
- Look up `CheckoutSession` by `stripe_session_id`
- Mark `status = completed`
- Extract `stripe_customer_id` from event, store on `Subscription` row (or create it if none exists yet — race guard with `customer.subscription.created`)

**`customer.subscription.created`:**
- Upsert `Subscription` row for `user_id` (from metadata) with `stripe_subscription_id`, `stripe_customer_id`, `status`, `current_period_start`, `current_period_end`, `plan_id=pro`

**`customer.subscription.updated`:**
- Look up `Subscription` by `stripe_subscription_id`
- Update `status`, `current_period_start`, `current_period_end`, `cancel_at_period_end`, `canceled_at`

**`customer.subscription.deleted`:**
- Look up `Subscription` by `stripe_subscription_id`
- Set `status = canceled`, `canceled_at = now()`

**`invoice.payment_failed`:**
- Look up `Subscription` by `stripe_customer_id` (from invoice object)
- Set `status = past_due`

### Effective Plan Resolution

```python
PAID_ACCESS_STATUSES = frozenset({SubscriptionStatus.active, SubscriptionStatus.trialing})

async def get_effective_plan(session: AsyncSession, user_id: int) -> Plan:
    result = await session.execute(
        select(Subscription)
        .options(selectinload(Subscription.plan))
        .where(Subscription.user_id == user_id)
    )
    subscription = result.scalar_one_or_none()

    if subscription is None or subscription.status not in PAID_ACCESS_STATUSES:
        # Also covers status = NULL (pre-Stripe subscription), since
        # `None not in frozenset(...)` is True — fallback to Free is correct.
        # Always fall back to Free plan
        free_plan = await session.execute(
            select(Plan).where(Plan.name == PlanName.free)
        )
        return free_plan.scalar_one()

    return subscription.plan
```

**Key invariant:** `cancel_at_period_end=True` does **not** immediately downgrade the plan. Access continues until `customer.subscription.deleted` fires (at period end), which sets `status = canceled`, triggering fallback to Free.

---

## Plan Limit Enforcement

### Monthly API Quota (modify `dependencies/rate_limit.py`)

Replace the fixed `settings.daily_request_limit` monthly check with the per-plan quota:

```python
async def check_rate_limit(
    pat: Annotated[PersonalAccessToken, Depends(get_pat(scopes=["inference:basic"]))],
    settings: Annotated[Settings, Depends(get_settings)],
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PersonalAccessToken:
    redis: Redis = _redis(request)
    billing_service = BillingService()
    effective_plan = await billing_service.get_effective_plan(session, pat.user_id)

    monthly_quota: int | None = effective_plan.api_quota  # None = unlimited

    requests_this_month_key = f"rtm:{pat.user_id}"
    pipe = redis.pipeline()
    pipe.incr(requests_this_month_key)
    pipe.expireat(requests_this_month_key, first_day_of_next_month())
    count, *_ = await pipe.execute()

    if monthly_quota is not None and count > monthly_quota:
        raise HTTPException(
            status_code=429,
            detail=f"Monthly quota of {monthly_quota} requests exceeded.",
            headers={
                "X-RateLimit-Limit": str(monthly_quota),
                "X-RateLimit-Remaining": "0",
                "Retry-After": str(int((first_day_of_next_month() - datetime.now(timezone.utc)).total_seconds())),
            },
        )

    request.state.rl_count = count
    request.state.rl_remaining = max(0, monthly_quota - count) if monthly_quota else None
    request.state.rl_limit = monthly_quota
    return pat
```

The existing `daily_request_limit` and daily `rt:{user_id}` counter are preserved for the daily stats endpoint but no longer used as the enforcement gate.

### PAT Limit (modify `routes/pat.py`)

The global `pat_count_limit` setting is removed; the seeded `pat_limit` on the effective plan is the single source of truth. Replace `if pat_count >= settings.pat_count_limit:` with:

```python
effective_plan = await BillingService().get_effective_plan(session, locked_user.id)
pat_limit: int | None = effective_plan.pat_limit  # None = unlimited
if pat_limit is not None and pat_count >= pat_limit:
    raise HTTPException(
        status_code=400,
        detail=f"PAT limit reached ({pat_count}/{pat_limit}) for your {effective_plan.display_name} plan.",
    )
```

---

## API Endpoint Definitions

All billing endpoints require a valid session cookie (use `Depends(get_current_user)`). The webhook endpoint has no auth.

### `GET /api/billing/plans`

Returns all plans, no auth required (public endpoint).

**Response 200:**
```json
[
  {
    "id": 1,
    "name": "free",
    "display_name": "Free",
    "api_quota": 1000,
    "pat_limit": 2,
    "price_amount": 0,
    "is_self_serve": false,
    "requires_sales_contact": false
  },
  { "name": "pro", "api_quota": 10000, "pat_limit": 10, "price_amount": 2900, "is_self_serve": true, ... },
  { "name": "enterprise", "api_quota": null, "pat_limit": null, "price_amount": null, "requires_sales_contact": true, ... }
]
```

### `GET /api/billing/subscription`

Returns current user's subscription state plus pending checkout if applicable.

**Response 200:**
```json
{
  "plan": { "name": "free", "display_name": "Free", ... },
  "effective_plan": { "name": "free", ... },
  "status": null,
  "current_period_start": null,
  "current_period_end": null,
  "cancel_at_period_end": false,
  "scheduled_cancellation_date": null,
  "pending_checkout": {
    "stripe_session_id": "cs_...",
    "plan_name": "pro",
    "created_at": "2025-01-01T00:00:00Z"
  }
}
```

`pending_checkout` is `null` if no pending checkout exists.

### `POST /api/billing/checkout`

Initiates or resumes a Pro plan checkout session.

**Request body:** `{}` (empty — plan is always Pro from this endpoint)

**Response 200:**
```json
{ "checkout_url": "https://checkout.stripe.com/pay/cs_..." }
```

**Errors:**
- `400` — user already on Pro/Enterprise plan
- `503` — Stripe misconfigured

### `DELETE /api/billing/checkout`

Cancels the pending checkout for the authenticated user (deletes the `CheckoutSession` row).

**Response 204:** no body

### `POST /api/billing/cancel`

Schedules subscription cancellation at period end (`cancel_at_period_end=True`).

**Response 200:**
```json
{ "scheduled_cancellation_date": "2025-02-01T00:00:00Z" }
```

**Errors:** `400` if no active subscription to cancel.

### `POST /api/billing/reactivate`

Removes `cancel_at_period_end` flag on a subscription that is scheduled to cancel.

**Response 204:** no body

**Errors:** `400` if subscription is not in a cancellable-pending state.

### `POST /api/billing/contact-sales`

Submits an Enterprise inquiry.

**Request body:**
```json
{
  "name": "Alice",
  "email": "alice@example.com",
  "company": "Acme Corp",
  "message": "We need custom SLAs..."
}
```

**Response 204:** no body

**Validation:** All four fields must be non-empty strings.

**Implementation:** calls `send_sales_inquiry_email(...)` via the existing `email.py` service pattern.

### `POST /api/webhooks/stripe`

No auth. Raw body.

**Headers required:** `Stripe-Signature`

**Response 200:** always (after processing); **401** on bad signature; **400** on parse error.

---

## Frontend Pages and Components

### Billing Tab (in `dashboard.tsx`)

The `billing` nav item already exists in the sidebar nav array. The `BillingPage` component is added as a new case in the page-switch inside `Dashboard`.

#### State

```typescript
interface BillingState {
  subscription: SubscriptionDetail | null;
  plans: Plan[];
  loading: boolean;
  error: string | null;
  billingStatus: "success" | "cancelled" | null; // from URL query param
}
```

On mount, `BillingPage` reads `?billing_status=` from the URL (set by Stripe redirect) and displays the appropriate banner, then fetches `/api/billing/subscription` and `/api/billing/plans`.

#### Sub-components

```
BillingPage
├── BillingStatusBanner     (success/cancelled redirect banner, auto-dismiss after 8s)
├── PendingCheckoutBanner   (shown when pending_checkout != null)
│   ├── "Continue Checkout" button → DELETE /api/billing/checkout + redirect to checkout_url
│   └── "Cancel" button    → DELETE /api/billing/checkout
├── CurrentPlanCard
│   ├── Plan name + status pill
│   ├── Billing period dates (if active)
│   ├── Scheduled cancellation notice (if cancel_at_period_end)
│   └── Reactivate button (if cancel_at_period_end)
├── UsageCard
│   └── Requests this month / monthly quota (from /api/requests/stats)
├── UpgradeCard (shown when not on highest available plan)
│   ├── Free → "Upgrade to Pro" button → POST /api/billing/checkout → redirect
│   └── Pro  → "Upgrade to Enterprise" button → navigate to contact-sales form
└── CancelSubscriptionButton (shown when status=active, not cancel_at_period_end)
```

### Contact Sales Route

New route: `frontend/app/routes/contact-sales.tsx` → `/contact-sales`

Registered in `routes.ts` as a standalone route (no nav wrapper needed; dashboard navigates there via React Router).

**Form fields:** Name, Email (pre-populated from auth context), Company, Message.

**On submit:** `POST /api/billing/contact-sales` → show confirmation state within the same page ("We'll be in touch within 2 business days").

### Stripe Redirect Handling

After Stripe checkout, the browser lands on:
- `success`: `/dashboard?billing_status=success&tab=billing`
- `cancel`: `/dashboard?billing_status=cancelled&tab=billing`

`BillingPage` reads `billing_status` from `useSearchParams()`. The `tab=billing` param sets the initial active nav to `billing` so the user lands directly on the right section.

### New TypeScript Types

```typescript
interface Plan {
  id: number;
  name: string;
  display_name: string;
  api_quota: number | null;
  pat_limit: number | null;
  price_amount: number | null;
  is_self_serve: boolean;
  requires_sales_contact: boolean;
}

interface PendingCheckout {
  stripe_session_id: string;
  plan_name: string;
  created_at: string;
}

interface SubscriptionDetail {
  plan: Plan;
  effective_plan: Plan;
  status: "active" | "trialing" | "past_due" | "canceled" | "unpaid" | "incomplete" | "incomplete_expired" | null;
  current_period_start: string | null;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  scheduled_cancellation_date: string | null;
  pending_checkout: PendingCheckout | null;
}
```

---

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Testing with generated inputs is applicable here for the pure logic layers: plan resolution, quota enforcement, webhook event parsing, and form validation. Integration points with Stripe and the actual database writes are tested with example-based integration tests.

The property-based testing library for Python is **Hypothesis** (already compatible with pytest-asyncio). Each property test runs a minimum of 100 iterations.

### Property 1: Plan serialization round-trip

*For any* `Plan` object with valid fields, serializing it to the `PlanResponse` Pydantic schema and back produces an object with identical `name`, `api_quota`, `pat_limit`, `price_amount`, `is_self_serve`, and `requires_sales_contact` values.

**Validates: Requirements 1.2**

### Property 2: Effective plan is Free for any non-paid-access status

*For any* `Subscription` row whose `status` is not in `{active, trialing}`, calling `get_effective_plan` always returns the Free plan, regardless of which plan is stored in `subscription.plan_id`.

**Validates: Requirements 9.1, 9.2, 9.3, 9.4, 9.5, 9.6**

### Property 3: cancel_at_period_end does not downgrade effective plan

*For any* `Subscription` row with `status = active` and `cancel_at_period_end = True`, calling `get_effective_plan` still returns the subscribed (paid) plan, not Free.

**Validates: Requirements 8.4**

### Property 4: Monthly quota enforcement

*For any* plan with a non-null `api_quota` and any user whose monthly Redis counter exceeds that quota, calling `check_rate_limit` raises HTTP 429 with a `Retry-After` header pointing to the first day of next month.

**Validates: Requirements 10.3, 10.4**

### Property 5: PAT limit enforcement

*For any* plan with a non-null `pat_limit` and any user who already has `pat_limit` active PATs, attempting to create another PAT returns HTTP 400 with a limit-exceeded detail message.

**Validates: Requirements 10.5, 10.6**

### Property 6: Webhook idempotency

*For any* valid Stripe event, processing the same event a second time produces the same database state (subscription status, checkout session status) as processing it once and does not insert a duplicate `StripeEvent` row.

**Validates: Requirements 5.9**

### Property 7: Invalid HMAC signature always rejected

*For any* request body and any signature header that does not match the HMAC computed with the configured `webhook_secret`, the webhook endpoint always returns HTTP 401.

**Validates: Requirements 5.2, 5.3**

### Property 8: Webhook event parsing preserves all fields

*For any* valid Stripe webhook event JSON structure, the parsed `StripeWebhookEvent` object contains the same `event_type`, `event_id`, and top-level `data.object` as the original payload.

**Validates: Requirements 13.1, 13.2, 13.3**

### Property 9: Contact sales validation rejects any empty field

*For any* `ContactSalesRequest` where one or more of `name`, `email`, `company`, or `message` is an empty string or whitespace-only string, the endpoint returns a validation error (HTTP 422) and does not send an email.

**Validates: Requirements 11.3**

### Property 10: Checkout URL construction

*For any* `frontend_hostname` configuration value, the `success_url` passed to Stripe checkout always ends with `/dashboard?billing_status=success` and `cancel_url` always ends with `/dashboard?billing_status=cancelled`.

**Validates: Requirements 3.3, 3.5, 3.6**

---

## Error Handling

### Stripe Unavailability

If the Stripe SDK raises a `stripe.APIConnectionError` or `stripe.APIError` during checkout session creation or subscription update:

- Return HTTP 503 to the frontend with `{"detail": "Payment processor temporarily unavailable. Please try again."}`
- Log the full exception at ERROR level
- Do **not** persist a `CheckoutSession` row (the Stripe session was never created)

### Webhook Parse Failure

If the webhook body cannot be parsed as JSON or the Stripe event structure is missing required fields:

- Return HTTP 400
- Log the raw payload at WARNING level (truncated to 1 KB for safety)
- Do **not** persist a `StripeEvent` row

### Subscription Not Found in Webhook

If a webhook references a `stripe_subscription_id` that does not exist in `subscriptions`:

- Log at WARNING level with the event ID and subscription ID
- Return HTTP 200 to Stripe (to avoid retries — Stripe will keep retrying on non-2xx responses)
- This handles events arriving before `customer.subscription.created` is processed (race condition between events)

### Database Constraint Violations

The `subscriptions` table has `unique=True` on `user_id`. Concurrent webhook events for the same user are handled with an `ON CONFLICT DO UPDATE` upsert pattern using SQLAlchemy's `insert(...).on_conflict_do_update(...)`.

### Expired Checkout Sessions

Stripe sessions expire after 24 hours. The `CheckoutSession.expires_at` column is checked before redirecting a user to continue a pending checkout:

```python
if checkout.expires_at < datetime.now(timezone.utc):
    # Mark expired, force a new session creation
    checkout.status = CheckoutStatus.expired
    await session.commit()
    # then create a new one...
```

---

## Testing Strategy

### Unit Tests (`tests/unit/`)

- `test_billing_service.py` — pure logic tests for `get_effective_plan`, `SubscriptionStatus` classification
- `test_stripe_client.py` — mock `stripe` SDK calls; verify parameters passed to `create_checkout_session`
- `test_webhook_parser.py` — parse various Stripe event payloads; verify field extraction

### Integration Tests (`tests/api/`)

- `test_billing_routes.py` — full route tests with real PostgreSQL; mock Stripe SDK using `unittest.mock.AsyncMock`
- `test_webhook_endpoint.py` — post Stripe-signed webhook payloads; verify DB state

### Property-Based Tests (`tests/unit/test_billing_properties.py`)

Using **Hypothesis** with `@given` and `@settings(max_examples=100)`:

```python
# Feature: scrum-2-subscriptions, Property 2: effective plan is Free for non-paid status
@given(
    st.sampled_from([s for s in SubscriptionStatus if s not in PAID_ACCESS_STATUSES])
)
async def test_effective_plan_fallback_to_free(status):
    ...

# Feature: scrum-2-subscriptions, Property 6: webhook idempotency
@given(st.fixed_dictionaries({...stripe event shape...}))
async def test_webhook_idempotency(event_data):
    ...
```

Each test comment references the design property:
```
# Feature: scrum-2-subscriptions, Property N: <property_text>
```

### Frontend Tests

- TypeScript type checks via `npm run typecheck`
- Component-level: snapshot tests for `BillingPage`, `PendingCheckoutBanner`, `CurrentPlanCard`

### Not Covered by Automated Tests

- Stripe Dashboard product/price ID configuration (manual verification)
- End-to-end checkout flow in production Stripe environment (tested manually in staging with Stripe test mode)

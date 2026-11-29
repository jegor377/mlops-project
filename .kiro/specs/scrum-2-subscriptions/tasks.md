# Implementation Plan: Subscription Billing Infrastructure

## Overview

Implement end-to-end subscription management for Volta: seeded plan tiers (Free/Pro/Enterprise), Stripe checkout and webhook synchronization, effective-plan resolution, per-plan quota and PAT limit enforcement, and the frontend Billing tab plus Contact Sales route. Backend work follows the design's Routes → Services → Models pattern in `ml_server/src/ml_server/`; frontend work lives in `frontend/app/`. Implementation language is Python 3.12 (backend, async) and TypeScript/React 19 (frontend).

The build order is: database models and seed migration → Stripe settings → `StripeClient` and `BillingService` → billing routes → webhook endpoint → plan enforcer dependency → rate-limit/PAT enforcement modifications → frontend Billing tab → Contact Sales route → tests (unit, property-based with Hypothesis, integration).

---

## Tasks

- [x] 1. Create subscription data models and Alembic migration
  - [x] 1.1 Create ORM models: `Plan`, `Subscription`, `CheckoutSession`, `StripeEvent`
    - Create `models/plan.py` with the `PlanName` enum (`free`, `pro`, `enterprise`) and the `Plan` model per the design (name unique, nullable `stripe_price_id`, nullable `api_quota`/`pat_limit` where `None` means unlimited, `price_amount` in cents, `requires_sales_contact`, `is_self_serve`)
    - Create `models/subscription.py` with `Subscription` — note `status` is `nullable=True` (no "none" enum value); `user_id` is unique (one subscription row per user); `SubscriptionStatus` enum: active, trialing, past_due, canceled, unpaid, incomplete, incomplete_expired
    - Create `models/checkout_session.py` with `CheckoutSession` and `CheckoutStatus` enum (pending | completed | canceled | expired), including `expires_at`
    - Create `models/stripe_event.py` with the `StripeEvent` idempotency table
    - Add relationships (`Subscription.plan`, `Subscription.user`, etc.) and register all models so Alembic autogenerate sees them
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5_

  - [x] 1.2 Write Alembic migration: tables, indexes, and plan seed data
    - Generate a migration creating `plans`, `subscriptions`, `checkout_sessions`, `stripe_events`
    - Create the indexes from the design: `idx_sub_user_id`, `idx_sub_stripe_sub_id`, `idx_sub_stripe_customer_id`, `idx_cs_user_id`, `idx_cs_stripe_session_id`, `idx_se_stripe_event_id`
    - Enforce the unique constraints: `subscriptions.user_id` unique, `subscriptions.stripe_subscription_id` unique, `checkout_sessions.stripe_session_id` unique
    - Seed the three plan rows exactly per the design table: free (quota 1000, PAT 2, price 0), pro (quota 10000, PAT 10, price 2900, is_self_serve), enterprise (NULL quota, NULL PAT, requires_sales_contact); leave `stripe_price_id` empty in seed (it is patched from env config at runtime/startup)
    - Verify `task ml_server:upgrade-db` applies cleanly against a fresh database
    - _Requirements: 1.1, 1.2, 12.1, 12.2, 12.3, 12.5, 12.6_

  - [x] 1.3 Add subscription audit event categories
    - In `models/audit_log.py`, add a `billing` `AuditCategory` and events such as `billing_checkout_started`, `billing_checkout_cancelled`, `billing_subscription_activated`, `billing_subscription_canceled`, `billing_subscription_reactivated`, `billing_sales_inquiry`; extend `EVENT_CATEGORY` accordingly
    - _Requirements: 12.1 (traceability of subscription state changes)_

- [x] 2. Extend settings for Stripe and remove the global PAT limit
  - [x] 2.1 Add `StripeSettings` and drop `pat_count_limit`
    - In `conf/settings.py`, add the nested `StripeSettings` model (`secret_key: SecretStr`, `webhook_secret: SecretStr`, `pro_price_id: str`) and a `stripe: StripeSettings` field on `Settings`, loaded via the existing `STRIPE__*` env-nested delimiter and `/run/secrets`
    - Remove the `pat_count_limit` setting and remove its use from `routes/pat.py` only in the later PAT task (7.2) — here, just remove the field and update `ml_server/.env.example` with `STRIPE__SECRET_KEY`, `STRIPE__WEBHOOK_SECRET`, `STRIPE__PRO_PRICE_ID` placeholders
    - Add `stripe>=12.0.0` and `hypothesis` (test dep) to `ml_server/pyproject.toml` and run `task lock-deps` / `task sync-server-deps`
    - Add a startup validation helper (e.g., `StripeSettings.validate()` or a check in the billing service constructor): if `secret_key` is empty, raise/log misconfiguration so billing routes return HTTP 503
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 10.2 (PAT limit moves to Plan row)_

- [x] 3. Implement `StripeClient` and `BillingService` core logic
  - [x] 3.1 Create `services/stripe_client.py`
    - Thin async wrapper around the official `stripe` SDK: `create_checkout_session(price_id, success_url, cancel_url, customer_email, metadata)`, `cancel_subscription_at_period_end(stripe_subscription_id)`, `reactivate_subscription(stripe_subscription_id)`, `construct_webhook_event(payload, sig_header, secret)` — using `stripe.checkout.Session.create_async` / `stripe.Subscription.modify_async`
    - Configure the API key from `settings.stripe.secret_key` on initialization; raise a clear misconfiguration error if empty (routes translate this to 503)
    - _Requirements: 2.1, 2.2, 2.4, 2.5, 3.2, 8.2, 8.7_

  - [x] 3.2 Implement `BillingService` read paths: plans, subscription detail, effective plan
    - Create `services/billing.py` with `get_plans`, `get_subscription` (returns plan, effective_plan, status, period dates, `cancel_at_period_end`, `scheduled_cancellation_date`, `pending_checkout`)
    - Implement `get_effective_plan` exactly per the design: query the user's `Subscription` with `selectinload(Subscription.plan)`; if no row or `status not in {active, trialing}` (this covers `status = NULL`), fall back to the Free plan located via `Plan.name == PlanName.free` — use the `PlanName` enum, never string literals
    - Define `PAID_ACCESS_STATUSES = frozenset({SubscriptionStatus.active, SubscriptionStatus.trialing})`
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7_

  - [x] 3.3 Implement checkout session lifecycle and subscription cancel/reactivate
    - `create_checkout_session`: reuse an existing pending, non-expired `CheckoutSession` (check `expires_at`; if expired, mark `CheckoutStatus.expired` and create a new session); build `success_url = f"{settings.frontend_hostname}/dashboard?billing_status=success"` and `cancel_url = ...billing_status=cancelled...`; pass `metadata={"user_id": str(user_id)}`; persist the `CheckoutSession` row only after the Stripe call succeeds (on `stripe.APIConnectionError`/`APIError`, raise for a 503 and persist nothing)
    - `cancel_pending_checkout`: delete the pending `CheckoutSession` row (user stays on Free)
    - `cancel_subscription`: call `StripeClient.cancel_subscription_at_period_end`, set `cancel_at_period_end=True` locally, return `scheduled_cancellation_date` (= `current_period_end`)
    - `reactivate_subscription`: call `StripeClient.reactivate_subscription`, clear `cancel_at_period_end`; 400 if the subscription is not in a cancellable-pending state
    - Reject checkout with 400 when the user is already on Pro/Enterprise effective plan
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 4.3, 4.4, 4.5, 4.6, 4.1, 4.2, 7.3, 7.5, 7.9, 8.1, 8.2, 8.3, 8.6, 8.7_

  - [x] 3.4 Implement webhook event handlers with idempotency
    - In `BillingService.handle_webhook_event`, add the `EVENT_HANDLERS` dispatch: `checkout.session.completed` (mark checkout completed, store `stripe_customer_id`, upsert subscription row with race guard), `customer.subscription.created` (upsert Subscription via `insert(...).on_conflict_do_update(...)` on `user_id`, persisting `stripe_subscription_id`, `stripe_customer_id`, `status`, `current_period_start`, `current_period_end`, `plan_id`), `customer.subscription.updated` (update status/periods/`cancel_at_period_end`/`canceled_at` by `stripe_subscription_id`), `customer.subscription.deleted` (status=canceled, `canceled_at=now()`), `invoice.payment_failed` (status=past_due by `stripe_customer_id`)
    - Idempotency guard before any handler: if a `StripeEvent` row with the event ID exists, return; after processing, insert the `StripeEvent` row
    - Unknown/missing `stripe_subscription_id`: log at WARNING with the event ID and return without error (HTTP 200 to avoid Stripe retries)
    - Log unparseable events (WARNING, payload truncated to 1 KB) without persisting a `StripeEvent` row
    - _Requirements: 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 5.10, 7.7, 7.8, 7.10, 8.5, 13.1, 13.2, 13.3, 13.5_

- [x] 4. Create billing schemas and routes
  - [x] 4.1 Create `schemas/billing.py`
    - Pydantic v2 schemas: `PlanResponse` (id, name, display_name, api_quota, pat_limit, price_amount, is_self_serve, requires_sales_contact), `SubscriptionResponse` (plan, effective_plan, status, period dates, cancel_at_period_end, scheduled_cancellation_date, pending_checkout), `PendingCheckoutResponse`, `CheckoutUrlResponse`, `CancelResponse`, `ContactSalesRequest` (name, email, company, message — all non-empty, whitespace-trimmed, min length 1)
    - _Requirements: 1.3, 6.1–6.5, 11.2, 11.3_

  - [x] 4.2 Create `routes/billing.py` with all billing endpoints
    - `GET /api/billing/plans` (public, no auth) returning all plans
    - `GET /api/billing/subscription` (session auth via `Depends(get_current_user)`) returning the `SubscriptionResponse` shape including `pending_checkout`
    - `POST /api/billing/checkout` (session auth): init/resume Pro checkout, returns `{"checkout_url": ...}`; 400 if already on Pro/Enterprise; 503 if Stripe misconfigured/unavailable
    - `DELETE /api/billing/checkout` (session auth): cancels pending checkout, returns 204 with no body
    - `POST /api/billing/cancel` (session auth): schedules cancellation at period end, returns `scheduled_cancellation_date`; 400 if no active subscription
    - `POST /api/billing/reactivate` (session auth): removes `cancel_at_period_end`; returns 204; 400 if not in cancellable-pending state
    - `POST /api/billing/contact-sales` (session auth): validates fields (422 on empty/whitespace), calls `send_sales_inquiry_email(...)` following the existing `email.py` service pattern, returns 204; never creates a checkout session
    - Wire audit logging for checkout/cancel/reactivate/sales-inquiry events (from task 1.3)
    - _Requirements: 1.3, 1.4, 1.5, 1.6, 3.1, 4.5, 6.6, 6.7, 7.1, 7.3, 7.4, 7.9, 8.1, 8.3, 8.6, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6_

  - [x] 4.3 Register the billing router in `app.py`
    - Import and `app.include_router(billing_router)` alongside the existing routers
    - _Requirements: 6.6, 6.7 (billing endpoints reachable)_

- [x] 5. Create the Stripe webhook endpoint
  - [x] 5.1 Create `routes/webhooks.py` and register it
    - `POST /api/webhooks/stripe` with **no auth dependency**: read the raw body, get the `Stripe-Signature` header, call `StripeClient.construct_webhook_event`; on `stripe.SignatureVerificationError` return 401; on any other parse failure return 400 with parse error (logged, truncated); otherwise dispatch to `BillingService.handle_webhook_event` and return 200
    - Register `webhooks_router` in `app.py`
    - _Requirements: 5.1, 5.2, 5.3, 13.4, 13.5_

- [x] 6. Create the plan enforcer dependency
  - [x] 6.1 Create `dependencies/plan_enforcer.py`
    - A FastAPI dependency (e.g., `get_effective_plan_dep`) that resolves the current user's effective plan via `BillingService.get_effective_plan`, using the `PlanName` enum for the Free fallback; export it for reuse by rate limiting, PAT routes, and future authorization checks
    - _Requirements: 9.7, 10.3 (effective plan checked on every authorized request path)_

- [x] 7. Modify enforcement to use per-plan limits
  - [x] 7.1 Rework `dependencies/rate_limit.py` for per-plan monthly quota
    - Resolve the effective plan via `BillingService().get_effective_plan(session, pat.user_id)`; add the `get_session` dependency to `check_rate_limit`
    - Keep INCR-then-compare semantics (the over-count by at most 1 at the boundary is intentional — do not "fix" it); `api_quota is None` means unlimited and skips the 429 branch
    - On `count > monthly_quota`, raise 429 with `X-RateLimit-Limit`, `X-RateLimit-Remaining: 0`, and `Retry-After` = seconds until `first_day_of_next_month()`
    - Preserve the daily `rt:{user_id}` counter and stats behavior; the monthly `rtm:{user_id}` key remains the enforcement counter, now compared against the plan quota instead of `daily_request_limit`
    - _Requirements: 10.1, 10.3, 10.4, 9.7_

  - [x] 7.2 Rework `routes/pat.py` PAT limit to use `Plan.pat_limit`
    - Remove the `settings.pat_count_limit` reference; resolve `effective_plan = await BillingService().get_effective_plan(session, locked_user.id)` inside `create_pat`
    - `pat_limit is None` means unlimited; otherwise reject with 400 and a detail that names the plan (`PAT limit reached (N/M) for your {display_name} plan.`)
    - _Requirements: 10.2, 10.5, 10.6_

- [x] 8. Checkpoint - Backend integration
  - Ensure all tests pass (`task ml_server:test`), the app starts (`task ml_server:run-dev` smoke), migrations apply, and `task lint` is clean. Ask the user if questions arise.

- [x] 9. Build the frontend Billing tab
  - [x] 9.1 Add billing TypeScript types and API client functions
    - In a new `frontend/app/types/billing.ts` (or existing types location), define `Plan`, `PendingCheckout`, `SubscriptionDetail` per the design (nullable `api_quota`, `pat_limit`, `price_amount`; `status` union including `null`)
    - Add fetch wrappers for `/api/billing/plans`, `/api/billing/subscription`, `/api/billing/checkout` (POST), `/api/billing/checkout` (DELETE), `/api/billing/cancel`, `/api/billing/reactivate`
    - _Requirements: 6.1, 6.2, 6.5, 1.3_

  - [x] 9.2 Implement `BillingPage` and sub-components inside `dashboard.tsx`
    - Add the `billing` case to the Dashboard page-switch; fetch subscription + plans + request stats on mount
    - `BillingStatusBanner`: reads `billing_status=success|cancelled` from `useSearchParams()`, shows green success banner (Pro activation) or cancellation message (Free plan status), auto-dismiss after 8s; `tab=billing` sets the initial active nav item
    - `PendingCheckoutBanner` (when `pending_checkout != null`): "Continue Checkout" redirects to the stored session URL; "Cancel" calls `DELETE /api/billing/checkout` and keeps the user on Free
    - `CurrentPlanCard`: plan name + status pill, billing period dates, scheduled-cancellation notice + Reactivate button (`POST /api/billing/reactivate`)
    - `UsageCard`: requests this month vs monthly quota from `/api/requests/stats`
    - `UpgradeCard`: Free users get "Upgrade to Pro Plan" (POST checkout then redirect to `checkout_url`); Pro users get "Upgrade to Enterprise Plan" navigating to `/contact-sales`
    - `CancelSubscriptionButton` (status=active, not `cancel_at_period_end`): calls `POST /api/billing/cancel` and displays the scheduled cancellation date
    - _Requirements: 3.5, 3.6, 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 6.1–6.7, 7.1, 7.2, 7.4, 7.9, 7.10, 8.3, 8.6, 10.7_

  - [x] 9.3 Wire Stripe redirect landing and verify types
    - Ensure post-checkout redirects land on `/dashboard?billing_status=success&tab=billing` and `cancelled` respectively, with the banner + tab behavior from 9.2
    - Run `npm run typecheck` in `frontend/` and fix any errors
    - _Requirements: 3.5, 3.6, 6.6, 6.7_

- [x] 10. Build the Contact Sales route
  - [x] 10.1 Create `frontend/app/routes/contact-sales.tsx`
    - Register `/contact-sales` in the router config (standalone route, no nav wrapper)
    - Form fields: Name, Email (pre-populated from auth context), Company, Message; client-side validation for non-empty fields
    - On submit: `POST /api/billing/contact-sales`; on success show in-page confirmation ("We'll be in touch within 2 business days"); on 422 show field errors
    - _Requirements: 11.1, 11.2, 11.3, 11.5, 11.6_

- [x] 11. Write backend tests
  - [x] 11.1 Write unit tests for billing service, Stripe client, and webhook parser
    - `tests/unit/test_billing_service.py` (effective-plan resolution incl. NULL status, `PAID_ACCESS_STATUSES` classification), `tests/unit/test_stripe_client.py` (mocked SDK; verify parameters passed to `create_checkout_session`), `tests/unit/test_webhook_parser.py` (event type/ID/data extraction, malformed payloads)
    - _Requirements: 9.1–9.6, 2.2, 13.1–13.5_

  - [x] 11.2 Write property test: plan serialization round-trip
    - **Property 1: Plan serialization round-trip**
    - **Validates: Requirements 1.2**

  - [x] 11.3 Write property test: effective plan is Free for any non-paid-access status
    - **Property 2: Effective plan is Free for any non-paid-access status**
    - **Validates: Requirements 9.1, 9.2, 9.3, 9.4, 9.5, 9.6**

  - [x] 11.4 Write property test: cancel_at_period_end does not downgrade effective plan
    - **Property 3: cancel_at_period_end does not downgrade effective plan**
    - **Validates: Requirements 8.4**

  - [x] 11.5 Write property test: monthly quota enforcement returns 429 with Retry-After
    - **Property 4: Monthly quota enforcement**
    - **Validates: Requirements 10.3, 10.4**

  - [x] 11.6 Write property test: PAT limit enforcement returns 400 at limit
    - **Property 5: PAT limit enforcement**
    - **Validates: Requirements 10.5, 10.6**

  - [x] 11.7 Write property test: webhook idempotency
    - **Property 6: Webhook idempotency**
    - **Validates: Requirements 5.9**

  - [x] 11.8 Write property test: invalid HMAC signature always rejected
    - **Property 7: Invalid HMAC signature always rejected**
    - **Validates: Requirements 5.2, 5.3**

  - [x] 11.9 Write property test: webhook event parsing preserves all fields
    - **Property 8: Webhook event parsing preserves all fields**
    - **Validates: Requirements 13.1, 13.2, 13.3**

  - [x] 11.10 Write property test: contact sales validation rejects any empty field
    - **Property 9: Contact sales validation rejects any empty field**
    - **Validates: Requirements 11.3**

  - [x] 11.11 Write property test: checkout URL construction
    - **Property 10: Checkout URL construction**
    - **Validates: Requirements 3.3, 3.5, 3.6**

  - [x] 11.12 Write integration tests for billing routes and webhook endpoint
    - `tests/api/test_billing_routes.py`: real PostgreSQL, Stripe SDK mocked with `unittest.mock.AsyncMock` — plans list, subscription detail, checkout create (new + resume pending), checkout delete (204), cancel, reactivate (204), contact-sales (204/422), 503 on Stripe misconfiguration
    - `tests/api/test_webhook_endpoint.py`: post Stripe-signed payloads (valid signature, invalid signature → 401, unparseable body → 400); verify subscription/checkout/StripeEvent DB state and replaying the same event ID changes nothing
    - Each property-based test in `tests/unit/test_billing_properties.py` uses Hypothesis `@given` with `@settings(max_examples=100)` and a header comment `# Feature: scrum-2-subscriptions, Property N: <text>`; tests 11.2–11.11 live in that file
    - _Requirements: 5.1–5.10, 3.1–3.6, 10.3–10.6, 11.3_

- [-] 12. Final checkpoint - Ensure all tests pass
  - Ensure `task ml_server:test`, `npm run typecheck`, and `task lint` all pass; ask the user if questions arise.
  - Backend verification: `uv run pytest -q` with `LOAD_MODEL=false` → 228 passed; strict flake8 → 0 errors.
  - Wired the home Pro CTA through signup: `SubscriptionDetail` is sent as `subscriptionPlan`, registration creates a pending Pro `CheckoutSession`, and post-activation login lands on the Billing tab where the pending-checkout banner is shown.
  - `CheckoutSession.checkout_url` stores Stripe's full hosted URL so "Continue Checkout" resumes the exact session; migration `b6c9f2a7d1e4` adds the column.
  - Fixed `GET /api/billing/subscription` for Free-plan users to return a non-null `plan` (Free fallback), matching `SubscriptionDetail` and the design's response example.
  - Checkout now passes `subscription_data.metadata` to Stripe so `customer.subscription.created` can resolve the user, stores `stripe_subscription_id` from `checkout.session.completed`, resolves missing metadata via the local customer/subscription link, and returns HTTP 500 for handler exceptions so Stripe retries instead of losing the event.
  - `GET /api/billing/subscription` repairs stale local rows by retrieving the Stripe Checkout Session and Subscription when a completed checkout exists but no paid local status is present; this restores Pro accounts created before the metadata fix without re-checkout.
  - Billing audit events are now written for checkout start/cancel, subscription activation/update/cancel/reactivation, and sales inquiries; migration `d4e5f6a7b8c9` adds the billing enum values, and the frontend Audit Log has a Billing filter with labels.
  - Pending in this environment: `task` CLI and Node/npm are unavailable, so `task ml_server:test` and `npm run typecheck` could not be executed here.

## Notes

- Property tests 11.2–11.11 each implement exactly one correctness property from `design.md` and must annotate the property number and the requirements clause they validate
- `Subscription.status` is nullable; there is no "none" enum value — no subscription row, or a NULL status, both resolve to the Free plan
- The quota over-count by at most 1 at the boundary is intentional (INCR then compare); do not restructure into read-then-write
- `DELETE /api/billing/checkout` and `POST /api/billing/reactivate` return 204 with no body
- Stripe products/prices are created manually in the Stripe dashboard; the system only references their IDs from configuration

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.3"] },
    { "id": 1, "tasks": ["1.2", "2.1"] },
    { "id": 2, "tasks": ["3.1", "3.2"] },
    { "id": 3, "tasks": ["3.3"] },
    { "id": 4, "tasks": ["3.4", "4.1"] },
    { "id": 5, "tasks": ["4.2"] },
    { "id": 6, "tasks": ["4.3"] },
    { "id": 7, "tasks": ["5.1"] },
    { "id": 8, "tasks": ["6.1", "7.1", "7.2"] },
    { "id": 9, "tasks": ["8"] },
    { "id": 10, "tasks": ["9.1"] },
    { "id": 11, "tasks": ["9.2", "10.1"] },
    { "id": 12, "tasks": ["9.3"] },
    { "id": 13, "tasks": ["11.1", "11.2", "11.3", "11.4", "11.5", "11.6", "11.7", "11.8", "11.9", "11.10", "11.11", "11.12"] },
    { "id": 14, "tasks": ["12"] }
  ]
}
```

# Requirements Document

## Introduction

This document defines the requirements for end-to-end subscription management in the Volta ML inference API platform. The system enables users to subscribe to tiered billing plans (Free, Pro, Enterprise), handles recurring payments via Stripe, and enforces plan-specific entitlements across the API.

## Glossary

- **Volta**: The ML inference API platform
- **Subscription_Manager**: The system component responsible for subscription lifecycle management
- **Payment_Processor**: Stripe integration component handling checkout and webhooks
- **Plan_Enforcer**: Component enforcing plan-specific limits and quotas
- **User**: An authenticated person accessing the Volta platform
- **Plan**: A subscription tier (Free, Pro, or Enterprise) with defined features and limits
- **Checkout_Session**: A Stripe-hosted payment flow for subscribing to a paid plan
- **Webhook**: HTTP callback from Stripe notifying Volta of subscription state changes
- **Effective_Plan**: The plan tier currently granting access to a user (may differ from subscribed plan)
- **PAT**: Personal Access Token used for API authentication
- **Billing_Period**: The recurring time interval for subscription charges

## Requirements

### Requirement 1: Plan Definition and Display

**User Story:** As a user, I want to view available subscription plans, so that I can choose the plan that fits my needs.

#### Acceptance Criteria

1. THE Subscription_Manager SHALL define exactly three plans: Free, Pro, and Enterprise
2. THE Subscription_Manager SHALL store plan metadata including name, features, API quota, and PAT limits
3. WHEN a user requests plan information, THE Subscription_Manager SHALL return all available plans with their features and limits
4. THE Subscription_Manager SHALL mark the Free plan as requiring no payment
5. THE Subscription_Manager SHALL mark the Pro plan as available via self-serve checkout
6. THE Subscription_Manager SHALL mark the Enterprise plan as requiring sales contact

### Requirement 2: Stripe Configuration

**User Story:** As the system, I want to configure Stripe integration, so that I can process payments for paid plans.

#### Acceptance Criteria

1. THE Payment_Processor SHALL initialize with Stripe API credentials from environment configuration
2. THE Payment_Processor SHALL load Stripe product and price IDs for the Pro plan from environment configuration
3. THE Payment_Processor SHALL reference manually created Stripe products and prices (not create them programmatically)
4. THE Payment_Processor SHALL validate Stripe configuration at system startup
5. IF Stripe configuration is invalid, THEN THE Payment_Processor SHALL log the error and prevent subscription operations

### Requirement 3: Self-Serve Checkout for Pro Plan

**User Story:** As a user, I want to subscribe to the Pro plan via Stripe Checkout, so that I can access Pro features.

#### Acceptance Criteria

1. WHEN a user selects the Pro plan, THE Subscription_Manager SHALL create a pending checkout record
2. WHEN a pending checkout exists, THE Subscription_Manager SHALL create a Stripe Checkout Session with the Pro plan price
3. THE Payment_Processor SHALL include success and cancel URLs in the Checkout Session
4. THE Payment_Processor SHALL redirect the user to the Stripe-hosted checkout page
5. WHEN checkout completes successfully, THE Payment_Processor SHALL redirect the user to the Billing tab with a green success banner displaying Pro plan activation
6. WHEN checkout is canceled, THE Payment_Processor SHALL redirect the user to the Billing tab showing Free plan status and cancellation message

### Requirement 4: Pending Checkout Banner

**User Story:** As a user, I want to see a pending checkout banner after account activation, so that I can complete or cancel my checkout.

#### Acceptance Criteria

1. WHEN a user activates their account AND a pending checkout exists, THE Subscription_Manager SHALL display a checkout banner
2. THE Subscription_Manager SHALL provide a "continue checkout" button in the banner
3. THE Subscription_Manager SHALL provide a "cancel checkout" button in the banner
4. WHEN the user clicks "continue checkout", THE Payment_Processor SHALL redirect to the existing Checkout Session
5. WHEN the user clicks "cancel checkout", THE Subscription_Manager SHALL delete the pending checkout record
6. WHEN the user cancels checkout, THE Subscription_Manager SHALL keep the user on the Free plan

### Requirement 5: Webhook Synchronization

**User Story:** As the system, I want to synchronize subscription state with Stripe via webhooks, so that Volta reflects actual billing status.

#### Acceptance Criteria

1. THE Payment_Processor SHALL expose a webhook endpoint for Stripe events
2. WHEN a webhook request is received, THE Payment_Processor SHALL verify the Stripe signature
3. IF the signature is invalid, THEN THE Payment_Processor SHALL reject the request with HTTP 401
4. THE Payment_Processor SHALL handle `checkout.session.completed` events by marking checkout as complete
5. THE Payment_Processor SHALL handle `customer.subscription.created` events by creating subscription records
6. THE Payment_Processor SHALL handle `customer.subscription.updated` events by updating subscription status
7. THE Payment_Processor SHALL handle `customer.subscription.deleted` events by marking subscriptions as canceled
8. THE Payment_Processor SHALL handle `invoice.payment_failed` events by marking subscription payment as failed
9. THE Payment_Processor SHALL make webhook processing idempotent by checking event IDs before processing
10. THE Payment_Processor SHALL persist Stripe subscription ID, status, and billing period dates

### Requirement 6: View Current Subscription

**User Story:** As a user, I want to view my current subscription, so that I know which plan I'm using and its status.

#### Acceptance Criteria

1. WHEN a user requests subscription details, THE Subscription_Manager SHALL return the current plan name
2. THE Subscription_Manager SHALL return subscription status (active, canceled, past_due, trialing, or none)
3. THE Subscription_Manager SHALL return current billing period start and end dates for active subscriptions
4. THE Subscription_Manager SHALL return scheduled cancellation date if cancellation is pending
5. THE Subscription_Manager SHALL return effective plan (the plan currently granting access)
6. THE Subscription_Manager SHALL display subscription details in a dedicated Billing tab within the user dashboard
7. THE Subscription_Manager SHALL use the Billing tab as the central location for all subscription management actions

### Requirement 7: Upgrade Subscription

**User Story:** As a user, I want to upgrade my subscription, so that I can access higher-tier features.

#### Acceptance Criteria

1. WHEN a Free plan user views the Billing tab, THE Subscription_Manager SHALL display an "Upgrade to Pro Plan" button
2. WHEN a Pro plan user views the Billing tab, THE Subscription_Manager SHALL display an "Upgrade to Enterprise Plan" button
3. WHEN a user clicks "Upgrade to Pro Plan", THE Payment_Processor SHALL initiate Stripe checkout for the Pro plan
4. WHEN a user clicks "Upgrade to Enterprise Plan", THE Subscription_Manager SHALL navigate to the contact sales form
5. THE Payment_Processor SHALL update the Stripe subscription with the new plan price
6. THE Payment_Processor SHALL apply proration for the remaining billing period
7. WHEN Stripe confirms the upgrade, THE Payment_Processor SHALL send a webhook event
8. THE Subscription_Manager SHALL update the subscription plan after receiving the webhook
9. THE Subscription_Manager SHALL display the new plan immediately after successful upgrade
10. THE Plan_Enforcer SHALL grant access to upgraded plan limits immediately

### Requirement 8: Cancel Subscription

**User Story:** As a user, I want to cancel my subscription, so that I am no longer charged.

#### Acceptance Criteria

1. WHEN a user requests cancellation, THE Subscription_Manager SHALL schedule cancellation at the end of the billing period
2. THE Payment_Processor SHALL update the Stripe subscription with `cancel_at_period_end` flag
3. THE Subscription_Manager SHALL display the scheduled cancellation date to the user
4. WHILE cancellation is scheduled, THE Plan_Enforcer SHALL continue granting paid plan access until period end
5. WHEN the billing period ends, THE Payment_Processor SHALL send a `customer.subscription.deleted` webhook
6. THE Subscription_Manager SHALL provide an option to reactivate before the period ends
7. WHEN reactivation is requested, THE Payment_Processor SHALL remove the `cancel_at_period_end` flag

### Requirement 9: Automatic Free Plan Fallback

**User Story:** As the system, I want users with inactive paid subscriptions to automatically use the Free plan, so that paid access is never granted after subscription ends.

#### Acceptance Criteria

1. THE Subscription_Manager SHALL define subscription statuses that grant paid access: active, trialing
2. THE Subscription_Manager SHALL resolve effective plan based on subscription status
3. WHEN a user has no active subscription, THE Plan_Enforcer SHALL grant Free plan access
4. WHEN a subscription is canceled, THE Plan_Enforcer SHALL grant Free plan access after period end
5. WHEN a subscription payment fails, THE Plan_Enforcer SHALL grant Free plan access
6. WHEN a subscription expires, THE Plan_Enforcer SHALL grant Free plan access
7. THE Plan_Enforcer SHALL check effective plan on every API request requiring authorization

### Requirement 10: Plan Limit Enforcement

**User Story:** As the system, I want to enforce plan-specific limits, so that users consume only the resources included in their subscription.

#### Acceptance Criteria

1. THE Plan_Enforcer SHALL define API request quota per plan (Free: 1000/month, Pro: 10000/month, Enterprise: unlimited)
2. THE Plan_Enforcer SHALL define PAT limit per plan (Free: 2, Pro: 10, Enterprise: unlimited)
3. WHEN an API request is received, THE Plan_Enforcer SHALL check the effective plan quota
4. IF the user has exceeded their monthly quota, THEN THE Plan_Enforcer SHALL return HTTP 429 with quota error
5. WHEN a user creates a PAT, THE Plan_Enforcer SHALL check the effective plan PAT limit
6. IF the user has reached their PAT limit, THEN THE Plan_Enforcer SHALL reject PAT creation with limit error
7. THE Subscription_Manager SHALL display current usage and limits in the user dashboard

### Requirement 11: Enterprise Contact Sales

**User Story:** As a user, I want to contact sales for Enterprise plan, so that I can request custom pricing.

#### Acceptance Criteria

1. WHEN a user selects the Enterprise plan, THE Subscription_Manager SHALL display a contact sales form
2. THE Subscription_Manager SHALL collect user name, email, company, and message
3. THE Subscription_Manager SHALL validate all form fields are non-empty
4. WHEN the form is submitted, THE Subscription_Manager SHALL send the inquiry to the sales team
5. THE Subscription_Manager SHALL display confirmation that the inquiry was received
6. THE Subscription_Manager SHALL not create a checkout session for Enterprise plan

### Requirement 12: Subscription Database Persistence

**User Story:** As the system, I want to persist subscription state in the database, so that subscription data survives restarts.

#### Acceptance Criteria

1. THE Subscription_Manager SHALL create a subscription table with user_id, plan_id, status, stripe_subscription_id, stripe_customer_id, current_period_start, current_period_end, cancel_at_period_end
2. THE Subscription_Manager SHALL create a plan table with name, display_name, stripe_price_id, api_quota, pat_limit, price_amount
3. THE Subscription_Manager SHALL create a checkout_session table with user_id, stripe_session_id, plan_id, status, created_at
4. THE Subscription_Manager SHALL ensure each user has at most one active subscription
5. THE Subscription_Manager SHALL create database indexes on user_id and stripe_subscription_id
6. THE Subscription_Manager SHALL use Alembic migrations for schema changes

### Requirement 13: Parser Requirements

**User Story:** As the system, I want to parse Stripe webhook events, so that I can process subscription state changes.

#### Acceptance Criteria

1. WHEN a Stripe webhook payload is received, THE Payment_Processor SHALL parse the JSON event structure
2. THE Payment_Processor SHALL extract event type, event ID, and event data object
3. THE Payment_Processor SHALL validate the event structure matches Stripe's schema
4. IF parsing fails, THEN THE Payment_Processor SHALL return HTTP 400 with parse error
5. THE Payment_Processor SHALL log unparseable events for debugging

/**
 * Billing API client types and functions for plan management, subscriptions,
 * and checkout operations.
 *
 * All endpoints are relative to /api/billing
 * - GET /plans: Public, no auth required
 * - GET /subscription, POST /checkout, DELETE /checkout, POST /cancel, POST /reactivate, POST /contact-sales:
 *   Authenticated, session cookies required
 */

/**
 * Plan represents a billing plan with quota limits and pricing.
 */
export interface Plan {
  id: number;
  name: string;
  display_name: string;
  api_quota: number | null;
  pat_limit: number | null;
  price_amount: number | null;
  is_self_serve: boolean;
  requires_sales_contact: boolean;
}

/**
 * PendingCheckout represents an incomplete Stripe checkout session.
 */
export interface PendingCheckout {
  stripe_session_id: string;
  plan_name: string;
  created_at: string;
}

/**
 * Subscription represents the user's subscription state.
 * Includes current plan, Stripe status, billing period, and any pending checkout.
 */
export interface Subscription {
  plan: Plan | null;
  effective_plan: Plan;
  status: "active" | "trialing" | "past_due" | "canceled" | "unpaid" | "incomplete" | "incomplete_expired" | null;
  current_period_start: string | null;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  scheduled_cancellation_date: string | null;
  pending_checkout: PendingCheckout | null;
}

/**
 * Fetch all available billing plans.
 *
 * Public endpoint, no authentication required.
 *
 * @returns Promise<Plan[]> - Array of all available plans
 * @throws Error if the request fails
 */
export async function fetchPlans(): Promise<Plan[]> {
  try {
    const response = await fetch("/api/billing/plans", {
      method: "GET",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
    });

    if (!response.ok) {
      throw new Error(`Failed to fetch plans: ${response.statusText}`);
    }

    return response.json();
  } catch (error) {
    throw new Error(`Error fetching plans: ${error instanceof Error ? error.message : "Unknown error"}`);
  }
}

/**
 * Fetch the current subscription for the authenticated user.
 *
 * Requires session authentication (HttpOnly cookie).
 *
 * @returns Promise<Subscription> - Current subscription details
 * @throws Error if the request fails or user is not authenticated
 */
export async function fetchSubscription(): Promise<Subscription> {
  try {
    const response = await fetch("/api/billing/subscription", {
      method: "GET",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
    });

    if (!response.ok) {
      if (response.status === 401) {
        throw new Error("Not authenticated. Please log in first.");
      }
      throw new Error(`Failed to fetch subscription: ${response.statusText}`);
    }

    return response.json();
  } catch (error) {
    throw new Error(`Error fetching subscription: ${error instanceof Error ? error.message : "Unknown error"}`);
  }
}

/**
 * Initiate a Pro plan checkout session.
 *
 * Returns a Stripe checkout URL. Frontend should redirect the user to this URL
 * to complete payment in the Stripe checkout modal.
 *
 * Requires session authentication (HttpOnly cookie).
 *
 * @returns Promise<{ checkout_url: string }> - Checkout URL
 * @throws Error if the request fails, user is not authenticated, or Stripe is unavailable
 */
export async function initiateCheckout(): Promise<{ checkout_url: string }> {
  try {
    const response = await fetch("/api/billing/checkout", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({}),
    });

    if (!response.ok) {
      if (response.status === 401) {
        throw new Error("Not authenticated. Please log in first.");
      }
      if (response.status === 400) {
        throw new Error("Cannot initiate checkout for your current plan.");
      }
      if (response.status === 503) {
        throw new Error("Payment processing is unavailable. Please try again later.");
      }
      throw new Error(`Failed to initiate checkout: ${response.statusText}`);
    }

    return response.json();
  } catch (error) {
    throw new Error(`Error initiating checkout: ${error instanceof Error ? error.message : "Unknown error"}`);
  }
}

/**
 * Cancel a pending checkout session.
 *
 * Removes the pending checkout, leaving the user on their current plan.
 *
 * Requires session authentication (HttpOnly cookie).
 *
 * @returns Promise<void>
 * @throws Error if the request fails or user is not authenticated
 */
export async function cancelPendingCheckout(): Promise<void> {
  try {
    const response = await fetch("/api/billing/checkout", {
      method: "DELETE",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
    });

    if (!response.ok) {
      if (response.status === 401) {
        throw new Error("Not authenticated. Please log in first.");
      }
      throw new Error(`Failed to cancel checkout: ${response.statusText}`);
    }
  } catch (error) {
    throw new Error(`Error canceling checkout: ${error instanceof Error ? error.message : "Unknown error"}`);
  }
}

/**
 * Schedule subscription cancellation at the end of the current billing period.
 *
 * Sets cancel_at_period_end flag on Stripe subscription. Subscription remains
 * active until the period end, then auto-cancels.
 *
 * Requires session authentication (HttpOnly cookie).
 *
 * @returns Promise<{ scheduled_cancellation_date: string }> - ISO datetime of cancellation date
 * @throws Error if the request fails, user is not authenticated, or no subscription exists
 */
export async function cancelSubscription(): Promise<{ scheduled_cancellation_date: string }> {
  try {
    const response = await fetch("/api/billing/cancel", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({}),
    });

    if (!response.ok) {
      if (response.status === 401) {
        throw new Error("Not authenticated. Please log in first.");
      }
      if (response.status === 400) {
        throw new Error("Cannot cancel subscription. No active subscription found.");
      }
      if (response.status === 503) {
        throw new Error("Payment processing is unavailable. Please try again later.");
      }
      throw new Error(`Failed to cancel subscription: ${response.statusText}`);
    }

    return response.json();
  } catch (error) {
    throw new Error(`Error canceling subscription: ${error instanceof Error ? error.message : "Unknown error"}`);
  }
}

/**
 * Reactivate a subscription scheduled for cancellation.
 *
 * Removes the cancel_at_period_end flag, allowing subscription to continue
 * renewing at period end.
 *
 * Requires session authentication (HttpOnly cookie).
 *
 * @returns Promise<void>
 * @throws Error if the request fails, user is not authenticated, or subscription is not cancellable
 */
export async function reactivateSubscription(): Promise<void> {
  try {
    const response = await fetch("/api/billing/reactivate", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({}),
    });

    if (!response.ok) {
      if (response.status === 401) {
        throw new Error("Not authenticated. Please log in first.");
      }
      if (response.status === 400) {
        throw new Error("Cannot reactivate subscription. Subscription is not scheduled for cancellation.");
      }
      if (response.status === 503) {
        throw new Error("Payment processing is unavailable. Please try again later.");
      }
      throw new Error(`Failed to reactivate subscription: ${response.statusText}`);
    }
  } catch (error) {
    throw new Error(`Error reactivating subscription: ${error instanceof Error ? error.message : "Unknown error"}`);
  }
}

/**
 * Submit an Enterprise plan inquiry to the sales team.
 *
 * Sends contact information and inquiry message to the sales team for custom pricing/features.
 *
 * Requires session authentication (HttpOnly cookie).
 *
 * @param data - Contact form data { name, email, company, message }
 * @returns Promise<void>
 * @throws Error if validation fails, request fails, or user is not authenticated
 */
export async function submitContactSales(data: {
  name: string;
  email: string;
  company: string;
  message: string;
}): Promise<void> {
  try {
    const response = await fetch("/api/billing/contact-sales", {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(data),
    });

    if (!response.ok) {
      if (response.status === 401) {
        throw new Error("Not authenticated. Please log in first.");
      }
      if (response.status === 422) {
        throw new Error("Invalid form data. Please ensure all fields are non-empty.");
      }
      throw new Error(`Failed to submit contact form: ${response.statusText}`);
    }
  } catch (error) {
    throw new Error(`Error submitting contact form: ${error instanceof Error ? error.message : "Unknown error"}`);
  }
}

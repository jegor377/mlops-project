/**
 * Tests for billing API client - type checking and basic validation.
 * These tests verify that the billing types and functions are correctly exported
 * and have proper type signatures.
 */

import {
  type Plan,
  type PendingCheckout,
  type Subscription,
  fetchPlans,
  fetchSubscription,
  initiateCheckout,
  cancelPendingCheckout,
  cancelSubscription,
  reactivateSubscription,
  submitContactSales,
} from "./billing";

describe("Billing API Client", () => {
  describe("Type Validation", () => {
    it("Plan type has all required fields", () => {
      const plan: Plan = {
        id: 1,
        name: "pro",
        display_name: "Pro",
        api_quota: 10000,
        pat_limit: 10,
        price_amount: 2900,
        is_self_serve: true,
        requires_sales_contact: false,
      };

      expect(plan.id).toBe(1);
      expect(plan.name).toBe("pro");
      expect(plan.api_quota).toBe(10000);
    });

    it("Plan allows null values for quotas", () => {
      const plan: Plan = {
        id: 2,
        name: "enterprise",
        display_name: "Enterprise",
        api_quota: null,
        pat_limit: null,
        price_amount: null,
        is_self_serve: false,
        requires_sales_contact: true,
      };

      expect(plan.api_quota).toBeNull();
      expect(plan.pat_limit).toBeNull();
    });

    it("PendingCheckout type has all required fields", () => {
      const checkout: PendingCheckout = {
        stripe_session_id: "cs_test_123",
        plan_name: "pro",
        created_at: "2025-01-01T00:00:00Z",
      };

      expect(checkout.stripe_session_id).toBe("cs_test_123");
      expect(checkout.plan_name).toBe("pro");
    });

    it("Subscription type has all required fields", () => {
      const subscription: Subscription = {
        plan: null,
        effective_plan: {
          id: 1,
          name: "free",
          display_name: "Free",
          api_quota: 1000,
          pat_limit: 2,
          price_amount: 0,
          is_self_serve: true,
          requires_sales_contact: false,
        },
        status: "active",
        current_period_start: "2025-01-01T00:00:00Z",
        current_period_end: "2025-02-01T00:00:00Z",
        cancel_at_period_end: false,
        scheduled_cancellation_date: null,
        pending_checkout: null,
      };

      expect(subscription.plan).toBeNull();
      expect(subscription.effective_plan.id).toBe(1);
      expect(subscription.status).toBe("active");
    });

    it("Subscription status allows all valid values", () => {
      const statuses: Array<Subscription["status"]> = [
        "active",
        "trialing",
        "past_due",
        "canceled",
        "unpaid",
        "incomplete",
        "incomplete_expired",
        null,
      ];

      expect(statuses).toHaveLength(8);
    });
  });

  describe("Function Signatures", () => {
    it("fetchPlans returns Promise<Plan[]>", () => {
      const result = fetchPlans();
      expect(result).toBeInstanceOf(Promise);
    });

    it("fetchSubscription returns Promise<Subscription>", () => {
      const result = fetchSubscription();
      expect(result).toBeInstanceOf(Promise);
    });

    it("initiateCheckout returns Promise<{ checkout_url: string }>", () => {
      const result = initiateCheckout();
      expect(result).toBeInstanceOf(Promise);
    });

    it("cancelPendingCheckout returns Promise<void>", () => {
      const result = cancelPendingCheckout();
      expect(result).toBeInstanceOf(Promise);
    });

    it("cancelSubscription returns Promise<{ scheduled_cancellation_date: string }>", () => {
      const result = cancelSubscription();
      expect(result).toBeInstanceOf(Promise);
    });

    it("reactivateSubscription returns Promise<void>", () => {
      const result = reactivateSubscription();
      expect(result).toBeInstanceOf(Promise);
    });

    it("submitContactSales accepts contact data", () => {
      const data = {
        name: "Alice",
        email: "alice@example.com",
        company: "Acme Corp",
        message: "We need enterprise features",
      };
      const result = submitContactSales(data);
      expect(result).toBeInstanceOf(Promise);
    });
  });

  describe("Error Handling", () => {
    it("fetchPlans throws error on network failure", async () => {
      global.fetch = jest.fn(() => Promise.reject(new Error("Network error")));

      await expect(fetchPlans()).rejects.toThrow("Error fetching plans");
    });

    it("fetchSubscription throws specific auth error on 401", async () => {
      global.fetch = jest.fn(() =>
        Promise.resolve(new Response(null, { status: 401 }))
      );

      await expect(fetchSubscription()).rejects.toThrow(
        "Not authenticated. Please log in first."
      );
    });

    it("initiateCheckout throws specific error on 503", async () => {
      global.fetch = jest.fn(() =>
        Promise.resolve(new Response(null, { status: 503 }))
      );

      await expect(initiateCheckout()).rejects.toThrow(
        "Payment processing is unavailable"
      );
    });
  });
});

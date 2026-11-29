"""Unit tests for the StripeClient SDK wrapper and webhook signature parsing."""

import hashlib
import hmac
import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import stripe

from src.ml_server.services.stripe_client import StripeClient


def signed_payload(payload: bytes, secret: str) -> str:
    timestamp = int(time.time())
    signature = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={signature}"


class TestStripeClientConfiguration:
    def test_api_key_is_applied_to_stripe_sdk(self):
        with patch("stripe.api_key", None):
            StripeClient(api_key="sk_test_configuration")
            assert stripe.api_key == "sk_test_configuration"

    def test_empty_api_key_raises_value_error(self):
        with pytest.raises(ValueError, match="API key cannot be empty"):
            StripeClient(api_key="")


class TestStripeSubscriptionOperations:
    async def test_cancel_subscription_uses_period_end_flag(self):
        client = StripeClient(api_key="sk_test_key")
        with patch(
            "stripe.Subscription.modify_async", new_callable=AsyncMock
        ) as modify:
            modify.return_value = MagicMock(id="sub_123")

            result = await client.cancel_subscription_at_period_end("sub_123")

        assert result.id == "sub_123"
        modify.assert_awaited_once_with("sub_123", cancel_at_period_end=True)

    async def test_reactivate_subscription_clears_period_end_flag(self):
        client = StripeClient(api_key="sk_test_key")
        with patch(
            "stripe.Subscription.modify_async", new_callable=AsyncMock
        ) as modify:
            modify.return_value = MagicMock(id="sub_123")

            result = await client.reactivate_subscription("sub_123")

        assert result.id == "sub_123"
        modify.assert_awaited_once_with("sub_123", cancel_at_period_end=False)

    async def test_api_errors_are_propagated(self):
        client = StripeClient(api_key="sk_test_key")
        with patch(
            "stripe.Subscription.modify_async",
            new_callable=AsyncMock,
            side_effect=stripe.APIError("boom"),
        ):
            with pytest.raises(stripe.APIError):
                await client.cancel_subscription_at_period_end("sub_123")


class TestStripeWebhookParsing:
    def test_valid_signature_returns_parsed_event(self):
        client = StripeClient(api_key="sk_test_key")
        secret = "whsec_unit_test"
        obj = {
            "id": "evt_123",
            "type": "checkout.session.completed",
            "data": {"object": {"id": "cs_123"}},
        }
        payload = json.dumps(obj).encode()

        event = client.construct_webhook_event(
            payload, signed_payload(payload, secret), secret
        )

        assert event.id == obj["id"]
        assert event.type == obj["type"]
        assert event.data["object"].to_dict() == {"id": "cs_123"}

    def test_invalid_signature_raises_verification_error(self):
        client = StripeClient(api_key="sk_test_key")
        payload = b'{"id": "evt_123", "type": "checkout.session.completed"}'

        with pytest.raises(stripe.SignatureVerificationError):
            client.construct_webhook_event(
                payload, signed_payload(payload, "wrong-secret"), "whsec_unit_test"
            )

    def test_malformed_payload_raises_parse_error(self):
        client = StripeClient(api_key="sk_test_key")
        secret = "whsec_unit_test"
        payload = b"not-json"

        with pytest.raises(ValueError):
            client.construct_webhook_event(
                payload, signed_payload(payload, secret), secret
            )

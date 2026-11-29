"""Unit tests for Stripe webhook payload parsing and field extraction."""

import json
import time
import hashlib
import hmac

import pytest
import stripe

from src.ml_server.services.stripe_client import StripeClient


SECRET = "whsec_parser_test"


def sign(payload: bytes, secret: str = SECRET) -> str:
    timestamp = int(time.time())
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={digest}"


@pytest.mark.parametrize(
    ("event_type", "obj"),
    [
        (
            "checkout.session.completed",
            {"id": "cs_123", "customer": "cus_123"},
        ),
        (
            "customer.subscription.created",
            {
                "id": "sub_123",
                "customer": "cus_123",
                "status": "active",
                "metadata": {"user_id": "7"},
            },
        ),
        (
            "customer.subscription.updated",
            {"id": "sub_123", "status": "past_due", "cancel_at_period_end": True},
        ),
        (
            "customer.subscription.deleted",
            {"id": "sub_123"},
        ),
        (
            "invoice.payment_failed",
            {"id": "in_123", "customer": "cus_123"},
        ),
    ],
)
def test_parsed_event_preserves_type_id_and_data(event_type, obj):
    payload = json.dumps(
        {"id": "evt_123", "type": event_type, "data": {"object": obj}}
    ).encode()
    client = StripeClient(api_key="sk_test_key")

    event = client.construct_webhook_event(payload, sign(payload), SECRET)

    assert event.id == "evt_123"
    assert event.type == event_type
    assert event.data["object"].to_dict() == obj


@pytest.mark.parametrize(
    "payload",
    [
        b"not json at all",
        b"{broken json",
        b"[]",
    ],
)
def test_unparseable_payload_raises_parse_error(payload):
    client = StripeClient(api_key="sk_test_key")

    with pytest.raises((ValueError, AttributeError)):
        client.construct_webhook_event(payload, sign(payload), SECRET)


def test_missing_signature_header_raises_verification_error():
    payload = b'{"id": "evt_123", "type": "checkout.session.completed"}'
    client = StripeClient(api_key="sk_test_key")

    with pytest.raises(stripe.SignatureVerificationError):
        client.construct_webhook_event(payload, "", SECRET)


def test_signature_header_with_wrong_secret_raises_verification_error():
    payload = b'{"id": "evt_123", "type": "checkout.session.completed"}'
    client = StripeClient(api_key="sk_test_key")

    with pytest.raises(stripe.SignatureVerificationError):
        client.construct_webhook_event(payload, sign(payload, "other-secret"), SECRET)

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch, ANY
from urllib.parse import urlencode

import stripe
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.ml_server.models.checkout_session import CheckoutSession, CheckoutStatus
from src.ml_server.models.email_verification import EmailVerification
from src.ml_server.models.plan import PlanName
from src.ml_server.models.user import User
from src.ml_server.models.user_auth_method import UserAuthMethod, AuthProvider


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

HOSTNAME = "localhost"
REGISTER_URL = "/auth/register"
VERIFY_URL = "/auth/verify-email"
RESEND_URL = "/auth/resend-verification"
VALID_PAYLOAD = {"email": "igor@example.com", "password": "StrongPass1!"}


# ---------------------------------------------------------------------------
# register
# ---------------------------------------------------------------------------


async def test_register_creates_inactive_user_and_sends_email(client, db_session):
    with patch(
        "src.ml_server.routes.auth.send_verification_email",
        new_callable=AsyncMock,
    ) as mock_send:
        response = await client.post(REGISTER_URL, json=VALID_PAYLOAD)

    assert response.status_code == 201

    # User persisted and inactive
    result = await db_session.execute(select(User).order_by(User.id.desc()).limit(1))
    user = result.scalar_one_or_none()
    assert user is not None
    assert user.is_active is False

    # Classic auth method created
    result = await db_session.execute(
        select(UserAuthMethod).where(
            UserAuthMethod.user_id == user.id,
            UserAuthMethod.provider == AuthProvider.CLASSIC,
        )
    )
    auth_method = result.scalar_one_or_none()
    assert auth_method is not None
    assert auth_method.password_hash is not None

    # Verification token created
    result = await db_session.execute(
        select(EmailVerification).where(EmailVerification.user_id == user.id)
    )
    verification = result.scalar_one_or_none()
    assert verification is not None
    assert verification.expires_at > datetime.now(timezone.utc)

    token_url = HOSTNAME + VERIFY_URL
    token_url += "?" + urlencode({"token": verification.token})

    mock_send.assert_awaited_once_with(VALID_PAYLOAD["email"], token_url, ANY)


async def test_register_with_pro_plan_creates_pending_checkout(
    client, db_session, seed_plans
):
    stripe_client = MagicMock()
    stripe_client.create_checkout_session = AsyncMock(
        return_value=MagicMock(
            id="cs_signup", url="https://checkout.stripe.com/pay/cs_signup"
        )
    )
    payload = {**VALID_PAYLOAD, "email": "pro@example.com", "subscriptionPlan": "pro"}

    with (
        patch(
            "src.ml_server.routes.auth.send_verification_email",
            new_callable=AsyncMock,
        ),
        patch("src.ml_server.routes.auth.StripeClient", return_value=stripe_client),
    ):
        response = await client.post(REGISTER_URL, json=payload)

    assert response.status_code == 201
    user = (
        await db_session.execute(select(User).where(User.email == payload["email"]))
    ).scalar_one()
    checkout = (await db_session.execute(select(CheckoutSession))).scalar_one()
    assert checkout.user_id == user.id
    assert checkout.stripe_session_id == "cs_signup"
    assert checkout.checkout_url == "https://checkout.stripe.com/pay/cs_signup"
    assert checkout.status == CheckoutStatus.pending
    pro_plan = next(plan for plan in seed_plans if plan.name == PlanName.pro)
    assert checkout.plan_id == pro_plan.id

    kwargs = stripe_client.create_checkout_session.await_args.kwargs
    assert kwargs["customer_email"] == payload["email"]
    assert kwargs["metadata"] == {"user_id": str(user.id)}
    assert kwargs["price_id"] == pro_plan.stripe_price_id


async def test_register_without_pro_plan_skips_stripe(client, db_session):
    with (
        patch(
            "src.ml_server.routes.auth.send_verification_email",
            new_callable=AsyncMock,
        ),
        patch("src.ml_server.routes.auth.StripeClient") as mock_stripe_client,
    ):
        response = await client.post(REGISTER_URL, json=VALID_PAYLOAD)

    assert response.status_code == 201
    mock_stripe_client.assert_not_called()
    checkouts = (await db_session.execute(select(CheckoutSession))).scalars().all()
    assert checkouts == []


async def test_register_with_pro_plan_survives_stripe_failure(
    client, db_session, seed_plans
):
    stripe_client = MagicMock()
    stripe_client.create_checkout_session = AsyncMock(
        side_effect=stripe.APIConnectionError("Stripe is down")
    )
    payload = {**VALID_PAYLOAD, "email": "pro-fail@example.com", "subscriptionPlan": "pro"}

    with (
        patch(
            "src.ml_server.routes.auth.send_verification_email",
            new_callable=AsyncMock,
        ),
        patch("src.ml_server.routes.auth.StripeClient", return_value=stripe_client),
    ):
        response = await client.post(REGISTER_URL, json=payload)

    assert response.status_code == 201
    user = (
        await db_session.execute(select(User).where(User.email == payload["email"]))
    ).scalar_one()
    assert user is not None
    checkouts = (await db_session.execute(select(CheckoutSession))).scalars().all()
    assert checkouts == []


async def test_register_duplicate_email_returns_409(client, db_session):
    with patch(
        "src.ml_server.routes.auth.send_verification_email", new_callable=AsyncMock
    ):
        await client.post(REGISTER_URL, json=VALID_PAYLOAD)
        response = await client.post(REGISTER_URL, json=VALID_PAYLOAD)

    assert response.status_code == 409


async def test_register_email_send_failure_still_returns_201(client, db_session):
    """User is saved even when SMTP blows up — caller gets a warning detail."""

    with patch(
        "src.ml_server.routes.auth.send_verification_email",
        new_callable=AsyncMock,
        side_effect=Exception("SMTP down"),
    ):
        response = await client.post(REGISTER_URL, json=VALID_PAYLOAD)

    assert response.status_code == 201


# ---------------------------------------------------------------------------
# resend-verification
# ---------------------------------------------------------------------------


async def _create_inactive_user_with_session(
    client,
    db_session: AsyncSession,
    *,
    email: str = "resend@example.com",
) -> tuple[User, str]:
    """Register a user and return the user row + raw password (no email send)."""
    password = "StrongPass1!"
    with patch("src.ml_server.routes.auth.send_verification_email", new_callable=AsyncMock):
        await client.post(REGISTER_URL, json={"email": email, "password": password})

    result = await db_session.execute(select(User).where(User.email == email))
    user = result.scalar_one()

    # Log in so the client has a session cookie
    response = await client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200

    return user, password


async def test_resend_verification_issues_new_token_when_expired(client, db_session):
    user, _ = await _create_inactive_user_with_session(client, db_session)

    # Expire the existing token
    result = await db_session.execute(
        select(EmailVerification).where(EmailVerification.user_id == user.id)
    )
    verification = result.scalar_one()
    verification.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    await db_session.commit()
    old_token = verification.token

    with patch(
        "src.ml_server.routes.auth.send_verification_email",
        new_callable=AsyncMock,
    ) as mock_send:
        response = await client.post(RESEND_URL)

    assert response.status_code == 200

    # Re-query — the old row was deleted and a new one inserted
    result = await db_session.execute(
        select(EmailVerification).where(EmailVerification.user_id == user.id)
    )
    new_verification = result.scalar_one()
    assert new_verification.token != old_token
    assert new_verification.expires_at > datetime.now(timezone.utc)

    token_url = HOSTNAME + VERIFY_URL
    token_url += "?" + urlencode({"token": new_verification.token})
    mock_send.assert_awaited_once_with(user.email, token_url, ANY)


async def test_resend_verification_silent_noop_when_token_still_valid(client, db_session):
    user, _ = await _create_inactive_user_with_session(client, db_session)

    result = await db_session.execute(
        select(EmailVerification).where(EmailVerification.user_id == user.id)
    )
    original_token = result.scalar_one().token

    with patch(
        "src.ml_server.routes.auth.send_verification_email",
        new_callable=AsyncMock,
    ) as mock_send:
        response = await client.post(RESEND_URL)

    assert response.status_code == 200
    mock_send.assert_not_awaited()

    # Token unchanged
    result = await db_session.execute(
        select(EmailVerification).where(EmailVerification.user_id == user.id)
    )
    assert result.scalar_one().token == original_token


async def test_resend_verification_silent_noop_when_already_active(client, db_session):
    user, _ = await _create_inactive_user_with_session(client, db_session)

    user.is_active = True
    await db_session.commit()

    with patch(
        "src.ml_server.routes.auth.send_verification_email",
        new_callable=AsyncMock,
    ) as mock_send:
        response = await client.post(RESEND_URL)

    assert response.status_code == 200
    mock_send.assert_not_awaited()


async def test_resend_verification_requires_auth(client, db_session):
    # No session cookie — get_current_user should reject with 401
    response = await client.post(RESEND_URL)

    assert response.status_code == 401


async def test_resend_verification_email_failure_still_returns_200(client, db_session):
    user, _ = await _create_inactive_user_with_session(client, db_session)

    # Expire the token so a new one gets issued and email is attempted
    result = await db_session.execute(
        select(EmailVerification).where(EmailVerification.user_id == user.id)
    )
    verification = result.scalar_one()
    verification.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    await db_session.commit()

    with patch(
        "src.ml_server.routes.auth.send_verification_email",
        new_callable=AsyncMock,
        side_effect=Exception("SMTP down"),
    ):
        response = await client.post(RESEND_URL)

    assert response.status_code == 200

    # Token was still persisted despite email failure
    result = await db_session.execute(
        select(EmailVerification).where(EmailVerification.user_id == user.id)
    )
    assert result.scalar_one_or_none() is not None


# ---------------------------------------------------------------------------
# verify-email
# ---------------------------------------------------------------------------


async def _create_user_and_verification_token(
    session: AsyncSession,
    *,
    expired: bool = False,
) -> tuple[User, EmailVerification]:
    user = User(email="verify@example.com", is_active=False)
    session.add(user)
    await session.flush()

    # Also create classic auth method (model no longer has password_hash on User)
    auth_method = UserAuthMethod(
        user_id=user.id,
        provider=AuthProvider.CLASSIC,
        provider_user_id=user.email,
        password_hash="x",
    )
    session.add(auth_method)

    delta = timedelta(hours=-1) if expired else timedelta(hours=24)
    verification = EmailVerification(
        user_id=user.id,
        token="test-token-abc123",
        expires_at=datetime.now(timezone.utc) + delta,
    )
    session.add(verification)
    await session.commit()
    await session.refresh(user)
    await session.refresh(verification)
    return user, verification


async def test_verify_email_activates_user(client, db_session):
    user, verification = await _create_user_and_verification_token(db_session)

    response = await client.get(VERIFY_URL, params={"token": verification.token})

    assert response.status_code == 307  # redirect to login page
    await db_session.refresh(user)
    assert user.is_active is True
    assert user.activated_at is not None

    # Token must be deleted
    result = await db_session.execute(
        select(EmailVerification).where(EmailVerification.id == verification.id)
    )
    assert result.scalar_one_or_none() is None


async def test_verify_email_expired_token_returns_400(client, db_session):
    _, verification = await _create_user_and_verification_token(db_session, expired=True)

    response = await client.get(VERIFY_URL, params={"token": verification.token})

    assert response.status_code == 400


async def test_verify_email_invalid_token_returns_400(client, db_session):
    response = await client.get(VERIFY_URL, params={"token": "does-not-exist"})

    assert response.status_code == 400

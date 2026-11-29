from fastapi_mail import FastMail, MessageSchema, ConnectionConfig, MessageType
from pydantic import EmailStr, NameEmail, SecretStr
from datetime import datetime

from src.ml_server.conf.settings import Settings


def _make_mailer(settings: Settings) -> FastMail:
    if settings.smtp.credentials is not None:
        username = settings.smtp.credentials.username
        password = settings.smtp.credentials.password
    else:
        username = ''
        password = SecretStr('')  # Empty password if no credentials are provided

    mail_config = ConnectionConfig(
        MAIL_USERNAME=username,
        MAIL_PASSWORD=password,
        MAIL_FROM=settings.smtp.from_email_address,
        MAIL_PORT=settings.smtp.port,
        MAIL_SERVER=settings.smtp.host,
        MAIL_STARTTLS=settings.smtp.security == 'starttls',
        MAIL_SSL_TLS=settings.smtp.security == 'tls',
        USE_CREDENTIALS=settings.smtp.credentials is not None,
        VALIDATE_CERTS=settings.smtp.security != 'none',
    )
    return FastMail(mail_config)


async def send_verification_email(
    recipient: EmailStr, verify_url: str, settings: Settings
) -> None:
    message = MessageSchema(
        subject="Verify your email address",
        recipients=[NameEmail(email=str(recipient), name=str(recipient))],
        body=(
            f"<p>Thanks for registering. Click the link below to activate your account:</p>"
            f'<p><a href="{verify_url}">{verify_url}</a></p>'
            f"<p>This link expires in {settings.email_verification_expire_hours} hour(s).</p>"
        ),
        subtype=MessageType.html,
    )
    await _make_mailer(settings).send_message(message)


async def send_password_reset_email(
    recipient: EmailStr, reset_url: str, settings: Settings
) -> None:
    message = MessageSchema(
        subject="Reset your password",
        recipients=[NameEmail(email=str(recipient), name=str(recipient))],
        body=(
            f"<p>We received a request to reset your Volta password.</p>"
            f'<p><a href="{reset_url}">Reset password</a></p>'
            f"<p>This link expires in {settings.password_reset_expire_hours} hour(s).</p>"
            f"<p>If you didn't request this, you can safely ignore this email.</p>"
        ),
        subtype=MessageType.html,
    )
    await _make_mailer(settings).send_message(message)


async def send_pat_creation_email(
    recipient: EmailStr,
    pat_name: str,
    scopes: list[str],
    expires_in_days: int | None,
    expires_at: datetime | None,
    settings: Settings
) -> None:
    message = MessageSchema(
        subject="Your new Personal Access Token",
        recipients=[NameEmail(email=str(recipient), name=str(recipient))],
        body=(
            f"<p>A new Personal Access Token (PAT) has been created for your account.</p>"
            f"<p><strong>Name:</strong> {pat_name}</p>"
            f"<p><strong>Scopes:</strong> {', '.join(scopes)}</p>"
            f"<p><strong>Expires in:</strong> {f'{expires_in_days} days' if expires_in_days is not None else 'Never'}</p>"
            f"<p><strong>Expiration date:</strong> {expires_at if expires_at else 'Never'}</p>"
            f"<p>If you didn't create this token, please revoke it immediately from your account settings.</p>"
        ),
        subtype=MessageType.html,
    )
    await _make_mailer(settings).send_message(message)


async def send_pat_revocation_email(
    recipient: EmailStr, pat_name: str, settings: Settings
) -> None:
    message = MessageSchema(
        subject="Personal Access Token Revoked",
        recipients=[NameEmail(email=str(recipient), name=str(recipient))],
        body=(
            f"<p>Your Personal Access Token (PAT) named '{pat_name}' has been revoked.</p>"
            f"<p>If you didn't revoke this token, please check your account security settings immediately.</p>"
        ),
        subtype=MessageType.html,
    )
    await _make_mailer(settings).send_message(message)


async def send_sales_inquiry_email(
    name: str, email: str, company: str, message: str, settings: Settings
) -> None:
    """
    Send a sales inquiry notification email.

    Sends an email to the sales team notifying them of an Enterprise inquiry
    with the customer's contact information and message.

    Args:
        name: Full name of the person making the inquiry.
        email: Email address for follow-up contact.
        company: Company name.
        message: Custom requirements or message from the inquirer.
        settings: Settings object with SMTP configuration.
    """
    # Build email body for sales team
    body_html = (
        f"<p><strong>New Enterprise Inquiry</strong></p>"
        f"<p><strong>Name:</strong> {name}</p>"
        f"<p><strong>Email:</strong> <a href=\"mailto:{email}\">{email}</a></p>"
        f"<p><strong>Company:</strong> {company}</p>"
        f"<p><strong>Message:</strong></p>"
        f"<p>{message.replace(chr(10), '<br>')}</p>"
    )

    # Send to sales team (use from_email_address as fallback if no sales email configured)
    sales_email = getattr(settings, "sales_email", settings.smtp.from_email_address)

    message_obj = MessageSchema(
        subject=f"New Enterprise Inquiry from {company}",
        recipients=[NameEmail(email=sales_email, name="Sales Team")],
        body=body_html,
        subtype=MessageType.html,
    )
    await _make_mailer(settings).send_message(message_obj)

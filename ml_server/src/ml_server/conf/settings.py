from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
    NestedSecretsSettingsSource,
    PydanticBaseSettingsSource,
)
from pydantic import (
    BaseModel,
    PostgresDsn,
    SecretStr,
    field_validator,
)
from typing import Literal


class SMTPCredentials(BaseModel):
    username: str
    password: SecretStr


class SMTPSettings(BaseModel):
    host: str = 'smtp.example.com'
    port: int = 1025
    from_email_address: str
    credentials: SMTPCredentials | None = None
    security: Literal[
        "none",
        "starttls",
        "tls",
    ] = "none"


class GoogleOAuth2Credentials(BaseModel):
    client_id: str
    client_secret: str


class GitHubOAuthCredentials(BaseModel):
    client_id: str
    client_secret: str


class StripeSettings(BaseModel):
    secret_key: SecretStr
    webhook_secret: SecretStr
    pro_price_id: str


class Settings(BaseSettings):
    env: Literal[
        'development',
        'staging',
        'production'
    ] = 'development'
    hostname: str
    frontend_hostname: str
    oauth_state_session_secret_key: str
    db_uri: PostgresDsn
    app_redis_host: str = '127.0.0.1'
    app_redis_port: int = 6379
    redis_password: str = ''
    load_model: bool
    pool_size: int = 5
    max_overflow: int = 10
    email_verification_expire_hours: int = 24
    smtp: SMTPSettings
    session_expire_hours: int = 24
    password_reset_expire_hours: int = 1
    google_oauth2_creds: GoogleOAuth2Credentials
    github_oauth2_creds: GitHubOAuthCredentials
    stripe: StripeSettings
    daily_request_limit: int = 1000

    model_config = SettingsConfigDict(
        env_file='.env',
        secrets_dir='/run/secrets',
        env_nested_delimiter='__',
        case_sensitive=False,
    )

    @field_validator('stripe')
    @classmethod
    def validate_stripe_config(cls, v: StripeSettings) -> StripeSettings:
        if not v.secret_key.get_secret_value():
            raise ValueError('Stripe secret_key is required and cannot be empty')
        if not v.webhook_secret.get_secret_value():
            raise ValueError('Stripe webhook_secret is required and cannot be empty')
        return v

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ):
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            NestedSecretsSettingsSource(file_secret_settings),
        )

    @property
    def async_db_uri(self) -> str:
        return str(self.db_uri).replace(
            "postgresql://",
            "postgresql+asyncpg://",
            1,
        ).replace(
            "postgres://",
            "postgresql+asyncpg://",
            1,
        )

    @property
    def redis_uri(self) -> str:
        return f"redis://:{self.redis_password}@{self.app_redis_host}:{self.app_redis_port}/0"

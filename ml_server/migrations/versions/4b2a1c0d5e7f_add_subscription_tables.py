"""Add subscription tables, indexes, and plan seed data

Revision ID: 4b2a1c0d5e7f
Revises: c67de29153b8
Create Date: 2026-11-28 15:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "4b2a1c0d5e7f"
down_revision: Union[str, Sequence[str], None] = "c67de29153b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Create plans table
    op.create_table(
        "plans",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("stripe_price_id", sa.String(length=255), nullable=True),
        sa.Column("api_quota", sa.Integer(), nullable=True),
        sa.Column("pat_limit", sa.Integer(), nullable=True),
        sa.Column("price_amount", sa.Integer(), nullable=True),
        sa.Column("requires_sales_contact", sa.Boolean(), nullable=False),
        sa.Column("is_self_serve", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_plans_name"),
    )

    # Create subscriptions table
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("plan_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "trialing",
                "past_due",
                "canceled",
                "unpaid",
                "incomplete",
                "incomplete_expired",
                name="subscriptionstatus",
            ),
            nullable=True,
        ),
        sa.Column("stripe_subscription_id", sa.String(length=255), nullable=True),
        sa.Column("stripe_customer_id", sa.String(length=255), nullable=True),
        sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False),
        sa.Column("canceled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["plans.id"],
            name="fk_subscriptions_plan_id",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_subscriptions_user_id",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_subscriptions_user_id"),
        sa.UniqueConstraint(
            "stripe_subscription_id", name="uq_subscriptions_stripe_subscription_id"
        ),
    )

    # Create checkout_sessions table
    op.create_table(
        "checkout_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("stripe_session_id", sa.String(length=255), nullable=False),
        sa.Column("plan_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "completed",
                "canceled",
                "expired",
                name="checkoutstatus",
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checkout_url", sa.String(length=2048), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["plans.id"],
            name="fk_checkout_sessions_plan_id",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
            name="fk_checkout_sessions_user_id",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "stripe_session_id", name="uq_checkout_sessions_stripe_session_id"
        ),
    )

    # Create stripe_events table
    op.create_table(
        "stripe_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("stripe_event_id", sa.String(length=255), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "stripe_event_id", name="uq_stripe_events_stripe_event_id"
        ),
    )

    # Create indexes
    op.create_index(
        "idx_sub_user_id",
        "subscriptions",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "idx_sub_stripe_sub_id",
        "subscriptions",
        ["stripe_subscription_id"],
        unique=False,
    )
    op.create_index(
        "idx_sub_stripe_customer_id",
        "subscriptions",
        ["stripe_customer_id"],
        unique=False,
    )
    op.create_index(
        "idx_cs_user_id",
        "checkout_sessions",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "idx_cs_stripe_session_id",
        "checkout_sessions",
        ["stripe_session_id"],
        unique=False,
    )
    op.create_index(
        "idx_se_stripe_event_id",
        "stripe_events",
        ["stripe_event_id"],
        unique=False,
    )

    # Seed plans table
    op.execute(
        sa.text(
            """
        INSERT INTO plans (name, display_name, stripe_price_id, api_quota, pat_limit, price_amount, requires_sales_contact, is_self_serve)
        VALUES
            ('free', 'Free', NULL, 1000, 2, 0, false, false),
            ('pro', 'Pro', NULL, 10000, 10, 2900, false, true),
            ('enterprise', 'Enterprise', NULL, NULL, NULL, NULL, true, false);
        """
        )
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Drop indexes
    op.drop_index("idx_se_stripe_event_id", table_name="stripe_events")
    op.drop_index("idx_cs_stripe_session_id", table_name="checkout_sessions")
    op.drop_index("idx_cs_user_id", table_name="checkout_sessions")
    op.drop_index("idx_sub_stripe_customer_id", table_name="subscriptions")
    op.drop_index("idx_sub_stripe_sub_id", table_name="subscriptions")
    op.drop_index("idx_sub_user_id", table_name="subscriptions")

    # Drop tables
    op.drop_table("stripe_events")
    op.drop_table("checkout_sessions")
    op.drop_table("subscriptions")
    op.drop_table("plans")

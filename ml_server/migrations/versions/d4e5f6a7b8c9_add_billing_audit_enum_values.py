"""Add billing audit event enum values

Revision ID: d4e5f6a7b8c9
Revises: 4b2a1c0d5e7f
Create Date: 2026-11-29 23:00:00.000000

"""

from typing import Sequence, Union

from alembic import op


revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, Sequence[str], None] = "4b2a1c0d5e7f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


AUDIT_CATEGORIES = ("billing",)

EVENT_CATEGORIES = (
    "billing_subscription_activated",
    "billing_checkout_initiated",
    "billing_subscription_updated",
    "billing_subscription_canceled",
    "billing_plan_changed",
    "billing_checkout_canceled",
    "billing_subscription_reactivated",
    "billing_sales_inquiry",
)


def upgrade() -> None:
    for value in AUDIT_CATEGORIES:
        op.execute(f"ALTER TYPE auditcategory ADD VALUE IF NOT EXISTS '{value}'")
    for value in EVENT_CATEGORIES:
        op.execute(f"ALTER TYPE eventcategory ADD VALUE IF NOT EXISTS '{value}'")


def downgrade() -> None:
    pass

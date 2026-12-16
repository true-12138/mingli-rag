"""points: 点数购买订单（Stripe Checkout 幂等入账）

Revision ID: b8e4c1d2f6a9
Revises: a3f5d7c9e1b2
Create Date: 2026-12-16 12:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "b8e4c1d2f6a9"
down_revision: Union[str, None] = "a3f5d7c9e1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "point_orders",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("package_id", sa.String(length=32), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("provider_session_id", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider_session_id", name="uq_point_orders_session"),
    )
    op.create_index("ix_point_orders_user_id", "point_orders", ["user_id"])
    op.create_index("ix_point_orders_created_at", "point_orders", ["created_at"])
    op.create_index(
        "idx_point_orders_user_created", "point_orders", ["user_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("idx_point_orders_user_created", table_name="point_orders")
    op.drop_index("ix_point_orders_created_at", table_name="point_orders")
    op.drop_index("ix_point_orders_user_id", table_name="point_orders")
    op.drop_table("point_orders")

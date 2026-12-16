"""points: 点数钱包、点数流水、广告奖励入账

- `point_wallets`：一行一个用户，余额非负；扣点用条件 UPDATE 防并发超扣。
- `point_ledger`：每次加/减点一条流水（signup / chat / reading / fortune / ad_reward）。
- `ad_rewards`：`trans_id` 唯一，字节穿山甲（或模拟）广告回调重试不会重复加点。

Revision ID: a3f5d7c9e1b2
Revises: c1a4d7e9b2f3
Create Date: 2026-12-16 10:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "a3f5d7c9e1b2"
down_revision: Union[str, None] = "c1a4d7e9b2f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "point_wallets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("balance", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("balance >= 0", name="ck_point_wallets_balance_nonneg"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )
    op.create_index("ix_point_wallets_user_id", "point_wallets", ["user_id"])

    op.create_table(
        "point_ledger",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("ref", sa.String(length=128), nullable=True),
        sa.Column("balance_after", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_point_ledger_user_id", "point_ledger", ["user_id"])
    op.create_index("ix_point_ledger_created_at", "point_ledger", ["created_at"])
    op.create_index(
        "idx_point_ledger_user_created", "point_ledger", ["user_id", "created_at"]
    )

    op.create_table(
        "ad_rewards",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("trans_id", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("reward", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("trans_id", name="uq_ad_rewards_trans_id"),
    )
    op.create_index("ix_ad_rewards_user_id", "ad_rewards", ["user_id"])
    op.create_index("ix_ad_rewards_created_at", "ad_rewards", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_ad_rewards_created_at", table_name="ad_rewards")
    op.drop_index("ix_ad_rewards_user_id", table_name="ad_rewards")
    op.drop_table("ad_rewards")

    op.drop_index("idx_point_ledger_user_created", table_name="point_ledger")
    op.drop_index("ix_point_ledger_created_at", table_name="point_ledger")
    op.drop_index("ix_point_ledger_user_id", table_name="point_ledger")
    op.drop_table("point_ledger")

    op.drop_index("ix_point_wallets_user_id", table_name="point_wallets")
    op.drop_table("point_wallets")

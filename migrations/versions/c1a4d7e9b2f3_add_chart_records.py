"""chart_records: 看过的盘（参数 + 摘要）

只存重算一张盘所需的参数与一行认盘摘要，不存整盘、不存解读正文：
- `params_json` 按 kind 白名单取字段（出生年月日时、性别、城市等），
  这是用户自己填过的信息，属于该用户、随会话级联删除；
- `chart_digest` 是给下一轮上下文认指代用的，也用于同会话去重；
- 随用户/会话级联删除。

Revision ID: c1a4d7e9b2f3
Revises: d4e8f1a6c2b7
Create Date: 2026-11-23 10:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "c1a4d7e9b2f3"
down_revision: Union[str, None] = "d4e8f1a6c2b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chart_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.String(length=32), nullable=True),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("params_json", sa.Text(), nullable=True),
        sa.Column("chart_digest", sa.String(length=240), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chart_records_user_id", "chart_records", ["user_id"])
    op.create_index(
        "ix_chart_records_conversation_id", "chart_records", ["conversation_id"]
    )
    op.create_index("ix_chart_records_created_at", "chart_records", ["created_at"])
    op.create_index(
        "idx_chart_records_user_created", "chart_records", ["user_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("idx_chart_records_user_created", table_name="chart_records")
    op.drop_index("ix_chart_records_created_at", table_name="chart_records")
    op.drop_index("ix_chart_records_conversation_id", table_name="chart_records")
    op.drop_index("ix_chart_records_user_id", table_name="chart_records")
    op.drop_table("chart_records")

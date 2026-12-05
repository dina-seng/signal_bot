"""Add the private per-user trade journal.

Revision ID: b8f4c1a7d2e9
Revises: a1b2c3d4e5f6
Create Date: 2026-12-05

Rows are owned by a dashboard user (users.id) and deleted with that user.
"""

from alembic import op
import sqlalchemy as sa


revision: str = "b8f4c1a7d2e9"
down_revision: str | None = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "trade_journal" in inspector.get_table_names():
        return

    op.create_table(
        "trade_journal",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(length=20), nullable=False),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("entry_price", sa.Float(), nullable=False),
        sa.Column("exit_price", sa.Float(), nullable=True),
        sa.Column("stop_loss", sa.Float(), nullable=True),
        sa.Column("take_profit", sa.Float(), nullable=True),
        sa.Column("pnl_percent", sa.Float(), nullable=True),
        sa.Column("strategy", sa.String(length=80), nullable=True),
        sa.Column("emotion", sa.String(length=50), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_trade_journal_user_id", "trade_journal", ["user_id"])
    op.create_index(
        "ix_trade_journal_user_created", "trade_journal", ["user_id", "created_at"]
    )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "trade_journal" not in inspector.get_table_names():
        return
    op.drop_index("ix_trade_journal_user_created", table_name="trade_journal")
    op.drop_index("ix_trade_journal_user_id", table_name="trade_journal")
    op.drop_table("trade_journal")

"""Add isolated orb_shadow_bars and orb_shadow_trades tables.

Revision ID: a1b2c3d4e5f6
Revises: f2a9c4d7e1b6
Create Date: 2026-12-03
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = "f2a9c4d7e1b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "orb_shadow_bars" not in existing_tables:
        op.create_table(
            "orb_shadow_bars",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("epic", sa.String(20), nullable=False, server_default="US100"),
            sa.Column("resolution", sa.String(20), nullable=False, server_default="MINUTE_5"),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
            sa.Column("open_bid", sa.Float(), nullable=False),
            sa.Column("high_bid", sa.Float(), nullable=False),
            sa.Column("low_bid", sa.Float(), nullable=False),
            sa.Column("close_bid", sa.Float(), nullable=False),
            sa.Column("open_ask", sa.Float(), nullable=False),
            sa.Column("high_ask", sa.Float(), nullable=False),
            sa.Column("low_ask", sa.Float(), nullable=False),
            sa.Column("close_ask", sa.Float(), nullable=False),
            sa.Column("open", sa.Float(), nullable=False),
            sa.Column("high", sa.Float(), nullable=False),
            sa.Column("low", sa.Float(), nullable=False),
            sa.Column("close", sa.Float(), nullable=False),
            sa.Column("volume", sa.Float(), nullable=False, server_default="0"),
            sa.Column("capital_env", sa.String(16), nullable=False, server_default="live"),
            sa.Column("data_quality_status", sa.String(32), nullable=False, server_default="VALID"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("epic", "resolution", "timestamp", name="uq_orb_shadow_bar_epic_res_ts"),
        )
        op.create_index("ix_orb_shadow_bar_epic", "orb_shadow_bars", ["epic"])
        op.create_index("ix_orb_shadow_bar_timestamp", "orb_shadow_bars", ["timestamp"])
        op.create_index("ix_orb_shadow_bar_query", "orb_shadow_bars", ["epic", "resolution", "timestamp"])

    if "orb_shadow_trades" not in existing_tables:
        op.create_table(
            "orb_shadow_trades",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("epic", sa.String(20), nullable=False, server_default="US100"),
            sa.Column("strategy", sa.String(50), nullable=False, server_default="US100 5m ORB"),
            sa.Column("timeframe", sa.String(10), nullable=False, server_default="5m"),
            sa.Column("mode", sa.String(20), nullable=False, server_default="SHADOW"),
            sa.Column("session_date", sa.Date(), nullable=False),
            sa.Column("trade_num_in_day", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("direction", sa.String(10), nullable=False),
            sa.Column("signal_time", sa.DateTime(timezone=True), nullable=True),
            sa.Column("entry_time", sa.DateTime(timezone=True), nullable=True),
            sa.Column("exit_time", sa.DateTime(timezone=True), nullable=True),
            sa.Column("entry_price", sa.Float(), nullable=False),
            sa.Column("exit_price", sa.Float(), nullable=False),
            sa.Column("stop_price", sa.Float(), nullable=True),
            sa.Column("target_price", sa.Float(), nullable=True),
            sa.Column("risk_points", sa.Float(), nullable=True),
            sa.Column("pnl_points", sa.Float(), nullable=True),
            sa.Column("r_multiple", sa.Float(), nullable=False),
            sa.Column("exit_reason", sa.String(30), nullable=False),
            sa.Column("entry_spread", sa.Float(), nullable=True),
            sa.Column("or_high", sa.Float(), nullable=True),
            sa.Column("or_low", sa.Float(), nullable=True),
            sa.Column("capital_env", sa.String(16), nullable=False, server_default="live"),
            sa.Column("preregistered_date", sa.Date(), nullable=False),
            sa.Column("telegram_sent", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("epic", "session_date", "trade_num_in_day", name="uq_orb_shadow_trade_session_num"),
        )
        op.create_index("ix_orb_shadow_trade_epic", "orb_shadow_trades", ["epic"])
        op.create_index("ix_orb_shadow_trade_session_date", "orb_shadow_trades", ["session_date"])
        op.create_index("ix_orb_shadow_trade_date", "orb_shadow_trades", ["epic", "session_date"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "orb_shadow_trades" in existing_tables:
        op.drop_table("orb_shadow_trades")
    if "orb_shadow_bars" in existing_tables:
        op.drop_table("orb_shadow_bars")

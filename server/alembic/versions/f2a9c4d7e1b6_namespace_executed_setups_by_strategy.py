"""Namespace executed_signal_setups by strategy.

Revision ID: f2a9c4d7e1b6
Revises: d4e8b1a7c3f2, 7b91c4e8a2f6
Create Date: 2026-11-30

Legacy rows get ``strategy_name = 'SMC'`` via a server default, so existing
history is preserved and still matches legacy SMC signals. The uniqueness
constraint now includes the strategy namespace so SMC and SMC_PRO can both
register an executed setup on the same symbol/timeframe/candle/direction.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f2a9c4d7e1b6"
down_revision: Union[str, Sequence[str], None] = (
    "d4e8b1a7c3f2",
    "7b91c4e8a2f6",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "executed_signal_setups" not in inspector.get_table_names():
        return

    with op.batch_alter_table("executed_signal_setups") as batch_op:
        columns = {c["name"] for c in inspector.get_columns("executed_signal_setups")}
        if "strategy_name" not in columns:
            batch_op.add_column(
                sa.Column(
                    "strategy_name",
                    sa.String(50),
                    nullable=False,
                    server_default="SMC",
                )
            )
        batch_op.drop_constraint("uq_executed_signal_setup", type_="unique")
        batch_op.create_unique_constraint(
            "uq_executed_signal_setup",
            ["symbol", "timeframe", "candle_timestamp", "direction", "strategy_name"],
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "executed_signal_setups" not in inspector.get_table_names():
        return

    with op.batch_alter_table("executed_signal_setups") as batch_op:
        batch_op.drop_constraint("uq_executed_signal_setup", type_="unique")
        batch_op.create_unique_constraint(
            "uq_executed_signal_setup",
            ["symbol", "timeframe", "candle_timestamp", "direction"],
        )
        batch_op.drop_column("strategy_name")

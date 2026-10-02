"""phase3 record the signal candle's close time on every simulated order

P3-03. The Phase 3 schema recorded only the two *open* times and constrained
``execution_bar_open_time > signal_bar_open_time``. That comparison cannot
establish the rule it was standing in for: a stored candle claiming a longer
span than its timeframe (a "1h" candle closing two hours later) still opens
before the bar after it, so an order could fill at a price that existed
before its own signal bar had closed.

This revision stores ``signal_bar_close_time`` and constrains
``execution_bar_open_time >= signal_bar_close_time``, so the guarantee is
checkable from the row itself rather than inferred. It is ``>=`` because on
a consistent series the signal bar closes exactly when the execution bar
opens.

Existing rows: the column is added nullable, backfilled from the next
interval implied by the experiment's timeframe, and only then made NOT NULL -
a backfill from data already in the row, not an invented value.

Revision ID: 9f2c41d7ba85
Revises: 687b325adec0
Create Date: 2026-09-20 15:10:00.000000+00:00
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9f2c41d7ba85"
down_revision: str | None = "687b325adec0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Minutes per supported timeframe, so an existing row can be backfilled from
# its experiment's own timeframe instead of a guess. Mirrors
# app/collectors/timeframes.py; calendar timeframes are excluded there too.
_TIMEFRAME_MINUTES = {
    "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30,
    "1h": 60, "2h": 120, "4h": 240, "6h": 360, "8h": 480, "12h": 720,
    "1d": 1440, "3d": 4320, "1w": 10080,
}


def upgrade() -> None:
    bind = op.get_bind()
    postgresql = bind.dialect.name == "postgresql"

    with op.batch_alter_table("simulated_orders") as batch:
        batch.add_column(
            sa.Column("signal_bar_close_time", sa.DateTime(timezone=True), nullable=True)
        )

    # Backfill: signal open time plus the experiment's timeframe. The
    # immutability trigger fires on UPDATE, so it is dropped for the
    # backfill and recreated immediately afterwards - the table is
    # append-only for the application, not for its own migrations.
    if postgresql:
        op.execute("DROP TRIGGER IF EXISTS simulated_orders_immutable ON simulated_orders")
    for timeframe, minutes in _TIMEFRAME_MINUTES.items():
        if postgresql:
            op.execute(
                sa.text(
                    "UPDATE simulated_orders AS o "
                    "SET signal_bar_close_time = o.signal_bar_open_time "
                    f"+ interval '{minutes} minutes' "
                    "FROM experiments AS e "
                    "WHERE e.id = o.experiment_id AND e.timeframe = :timeframe "
                    "AND o.signal_bar_close_time IS NULL"
                ).bindparams(timeframe=timeframe)
            )
        else:
            op.execute(
                sa.text(
                    "UPDATE simulated_orders SET signal_bar_close_time = "
                    f"datetime(signal_bar_open_time, '+{minutes} minutes') "
                    "WHERE signal_bar_close_time IS NULL AND experiment_id IN "
                    "(SELECT id FROM experiments WHERE timeframe = :timeframe)"
                ).bindparams(timeframe=timeframe)
            )

    with op.batch_alter_table("simulated_orders") as batch:
        batch.alter_column(
            "signal_bar_close_time",
            existing_type=sa.DateTime(timezone=True),
            nullable=False,
        )
        batch.create_check_constraint(
            "fill_after_signal_close",
            "execution_bar_open_time IS NULL "
            "OR execution_bar_open_time >= signal_bar_close_time",
        )
        batch.create_check_constraint(
            "signal_bar_closes_after_open",
            "signal_bar_close_time > signal_bar_open_time",
        )

    if postgresql:
        op.execute(
            "CREATE TRIGGER simulated_orders_immutable "
            "BEFORE UPDATE OR DELETE ON simulated_orders "
            "FOR EACH ROW EXECUTE FUNCTION atlas_reject_experiment_mutation()"
        )


def downgrade() -> None:
    postgresql = op.get_bind().dialect.name == "postgresql"
    if postgresql:
        op.execute("DROP TRIGGER IF EXISTS simulated_orders_immutable ON simulated_orders")

    with op.batch_alter_table("simulated_orders") as batch:
        # Bare names: the metadata naming convention adds the
        # ck_<table>_ prefix, and passing the prefixed name here would ask
        # the server to drop ck_simulated_orders_ck_simulated_orders_...
        batch.drop_constraint("signal_bar_closes_after_open", type_="check")
        batch.drop_constraint("fill_after_signal_close", type_="check")
        batch.drop_column("signal_bar_close_time")

    if postgresql:
        op.execute(
            "CREATE TRIGGER simulated_orders_immutable "
            "BEFORE UPDATE OR DELETE ON simulated_orders "
            "FOR EACH ROW EXECUTE FUNCTION atlas_reject_experiment_mutation()"
        )

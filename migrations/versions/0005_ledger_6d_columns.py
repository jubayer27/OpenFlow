"""Add 6D ledger columns (tool_calls, held_latency_ms) for PostgreSQL and SQLite parity."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "budget_ledgers",
        sa.Column("tool_calls", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "budget_ledgers",
        sa.Column("held_latency_ms", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_column("budget_ledgers", "held_latency_ms")
    op.drop_column("budget_ledgers", "tool_calls")

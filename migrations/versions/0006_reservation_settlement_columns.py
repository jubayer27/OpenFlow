"""Add durable settlement and latency columns on budget_reservations for crash recovery."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "budget_reservations",
        sa.Column("settled_tokens", sa.Integer(), nullable=True),
    )
    op.add_column(
        "budget_reservations",
        sa.Column("settled_micro_usd", sa.Integer(), nullable=True),
    )
    op.add_column(
        "budget_reservations",
        sa.Column("reserved_latency_ms", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_column("budget_reservations", "reserved_latency_ms")
    op.drop_column("budget_reservations", "settled_micro_usd")
    op.drop_column("budget_reservations", "settled_tokens")

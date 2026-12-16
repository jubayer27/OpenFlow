"""CF-162 nested month/day allowance envelopes for the daily companion."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "allowance_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("monthly_cap_micro_usd", sa.Integer(), nullable=False),
        sa.Column("pacing_milli", sa.Integer(), nullable=False),
        sa.Column("wrap_up_ppm", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        if_not_exists=True,
    )
    op.create_table(
        "allowance_scopes",
        sa.Column("scope_id", sa.String(40), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("cap_micro_usd", sa.Integer(), nullable=False),
        sa.Column("wrap_up_ppm", sa.Integer(), nullable=False),
        sa.Column("held_micro_usd", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        if_not_exists=True,
    )
    op.create_table(
        "allowance_reservations",
        sa.Column("action_id", sa.String(80), primary_key=True),
        sa.Column("scope_ids_json", sa.Text(), nullable=False),
        sa.Column("reserved_micro_usd", sa.Integer(), nullable=False),
        sa.Column("wrap_up", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("settled_micro_usd", sa.Integer(), nullable=True),
        sa.Column("label", sa.String(120), nullable=True),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("settled_at", sa.String(40), nullable=True),
        if_not_exists=True,
    )


def downgrade():
    op.drop_table("allowance_reservations")
    op.drop_table("allowance_scopes")
    op.drop_table("allowance_settings")

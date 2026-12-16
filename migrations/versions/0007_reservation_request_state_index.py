"""Index per-workflow reservation inspection and reconciliation."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "ix_budget_reservations_request_state",
        "budget_reservations",
        ["request_id", "state"],
        if_not_exists=True,
    )


def downgrade():
    op.drop_index("ix_budget_reservations_request_state", table_name="budget_reservations")

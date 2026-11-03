"""Local conversation history; no changes to retained accounting."""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("conversations",
                    sa.Column("id", sa.String(36), primary_key=True),
                    sa.Column("revision", sa.Integer(), nullable=False),
                    sa.Column("data_json", sa.Text(), nullable=False),
                    sa.Column("created_at", sa.String(40), nullable=False))


def downgrade():
    op.drop_table("conversations")

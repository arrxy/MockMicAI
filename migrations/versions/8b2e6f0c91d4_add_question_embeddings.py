"""Add pgvector question embeddings."""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import VECTOR

revision = "8b2e6f0c91d4"
down_revision = "44fb93ac2a16"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "question_embeddings",
        sa.Column(
            "question_id",
            sa.Uuid(),
            sa.ForeignKey("questions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("embedding", VECTOR(1536), nullable=False),
    )


def downgrade() -> None:
    # The extension stays because other tables may use it.
    op.drop_table("question_embeddings")

"""Add the question catalog, rubrics, topics, and full-text index."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "44fb93ac2a16"
down_revision = "1f63d730cb80"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "questions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("interview_type", sa.Text(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("difficulty", sa.String(6), nullable=False),
        sa.Column("status", sa.String(9), nullable=False, server_default="draft"),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("topic_search_text", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed(
                """
                setweight(to_tsvector('english', title), 'A') ||
                setweight(to_tsvector('english', topic_search_text), 'B') ||
                setweight(to_tsvector('english', prompt), 'C')
                """,
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("difficulty IN ('easy', 'medium', 'hard')", name="ck_questions_difficulty"),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="ck_questions_status"),
    )
    op.create_index("ix_questions_search_vector", "questions", ["search_vector"], postgresql_using="gin")
    op.create_index("ix_questions_catalog", "questions", ["status", "created_at", "id"])
    op.create_table(
        "question_rubrics",
        sa.Column(
            "question_id",
            sa.Uuid(),
            sa.ForeignKey("questions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("content", postgresql.JSONB(), nullable=False),
    )
    op.create_table("topics", sa.Column("slug", sa.String(64), primary_key=True))
    op.create_table(
        "question_topics",
        sa.Column(
            "question_id",
            sa.Uuid(),
            sa.ForeignKey("questions.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("topic_slug", sa.String(64), sa.ForeignKey("topics.slug"), primary_key=True),
    )
    op.create_index("ix_question_topics_topic_slug", "question_topics", ["topic_slug", "question_id"])


def downgrade() -> None:
    op.drop_table("question_topics")
    op.drop_table("topics")
    op.drop_table("question_rubrics")
    op.drop_table("questions")

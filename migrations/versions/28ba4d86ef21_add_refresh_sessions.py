"""Add the refresh session and rotation history tables."""

import sqlalchemy as sa
from alembic import op

revision = "28ba4d86ef21"
down_revision = "c3dcd9ceaa00"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auth_sessions",
        sa.Column("session_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("session_token_hash", sa.String(255), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "used_refresh_tokens",
        sa.Column(
            "session_id", sa.Uuid(),
            sa.ForeignKey("auth_sessions.session_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("token_hash", sa.String(64), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("used_refresh_tokens")
    op.drop_table("auth_sessions")

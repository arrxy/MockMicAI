from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base
from src.service.user.models import User

class UserAuth(Base):
    __tablename__ = "user_auth"
    __table_args__ = (
        CheckConstraint(
            "google_sub IS NOT NULL OR password_hash IS NOT NULL",
            name="ck_user_auth_has_login_method",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey(User.id, ondelete="CASCADE"),
        primary_key=True
    )
    google_sub: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user: Mapped[User] = relationship()


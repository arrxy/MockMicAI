from sqlalchemy.exc import IntegrityError

from src.db.connection import SessionLocal
from src.service.authentication.errors import DuplicateAccountError
from src.service.authentication.models import UserAuth
from src.service.user.models import User

async def create_user_with_password(
        *,
        username: str,
        email: str,
        password_hash: str,
) -> User:
    user = User(username=username, email=email)
    try:
        async with SessionLocal.begin() as session:
            session.add(UserAuth(user=user, password_hash=password_hash))
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        raise DuplicateAccountError(
            "An account already uses one of those identifiers."
        ) from exc
    return user
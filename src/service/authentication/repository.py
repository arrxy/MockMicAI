from datetime import UTC, datetime
from secrets import compare_digest
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import contains_eager, joinedload

from src.db.connection import SessionLocal
from src.service.authentication.errors import DuplicateAccountError
from src.service.authentication.models import AuthSession, UsedRefreshToken, UserAuth
from src.service.user.models import User, UserRole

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

async def get_login_credentials(
    *,
    username: str | None,
    email: str | None,
) -> UserAuth | None:
    criterion = User.username == username if username is not None else User.email == email
    statement = (
        select(UserAuth)
        .join(UserAuth.user)
        .options(contains_eager(UserAuth.user).load_only(User.role))
        .where(criterion)
    )

    async with SessionLocal() as session:
        return await session.scalar(statement)


async def get_google_user(google_sub: str) -> User | None:
    statement = select(User).join(UserAuth).where(UserAuth.google_sub == google_sub)
    async with SessionLocal() as session:
        return await session.scalar(statement)


async def create_google_user(*, username: str, email: str, google_sub: str) -> User:
    user = User(username=username, email=email, role=UserRole.USER)
    try:
        async with SessionLocal.begin() as session:
            session.add(UserAuth(user=user, google_sub=google_sub))
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        # A concurrent callback may have just created this Google account.
        existing = await get_google_user(google_sub)
        if existing is not None:
            return existing
        raise DuplicateAccountError("An account already uses that email.") from exc
    return user


async def create_auth_session(
    *, session_id: UUID, user_id: UUID, token_hash: str, expires_at: datetime
) -> None:
    async with SessionLocal.begin() as session:
        session.add(
            AuthSession(
                session_id=session_id,
                user_id=user_id,
                session_token_hash=token_hash,
                expires_at=expires_at,
            )
        )


async def rotate_refresh_token(
    *, session_id: UUID, old_hash: str, new_hash: str
) -> AuthSession | None:
    statement = (
        select(AuthSession)
        .options(joinedload(AuthSession.user, innerjoin=True).load_only(User.role))
        .where(AuthSession.session_id == session_id)
        .with_for_update(of=AuthSession)
    )
    async with SessionLocal.begin() as session:
        auth_session = await session.scalar(statement)
        now = datetime.now(UTC)
        if (
            auth_session is None
            or auth_session.revoked_at is not None
            or auth_session.expires_at <= now
        ):
            return None

        if compare_digest(auth_session.session_token_hash, old_hash):
            session.add(UsedRefreshToken(session_id=session_id, token_hash=old_hash))
            auth_session.session_token_hash = new_hash
            return auth_session

        used_token = await session.get(UsedRefreshToken, (session_id, old_hash))
        if used_token is not None:
            # Commit the revocation before the service rejects the refresh.
            auth_session.revoked_at = now

        return None

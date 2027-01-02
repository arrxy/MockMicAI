from asyncio import to_thread
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_hex, token_urlsafe
from uuid import UUID, uuid4

from pwdlib import PasswordHash

from src.config import settings
from src.service.authentication.errors import (
    InvalidPasswordError,
    InvalidCredentialsError,
)
from src.service.authentication.google import exchange_code
from src.service.authentication.repository import (
    create_auth_session,
    create_google_user,
    create_user_with_password,
    get_google_user,
    get_login_credentials,
    rotate_refresh_token,
)
from src.service.user.models import User, UserRole
from src.service.authentication.tokens import issue_access_token

password_hasher = PasswordHash.recommended()

@dataclass(frozen=True)
class LoginResult:
    user_id: UUID
    access_expires_at: datetime
    refresh_expires_at: datetime
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)

dummy_password_hash = password_hasher.hash(token_urlsafe(32))

async def register_user(
        *,
        username: str,
        email: str,
        password: str,
) -> User:
    password_minimum_requirement_validation(password)
    password_hash = await to_thread(password_hasher.hash, password)

    return await create_user_with_password(
        username=username,
        email=email,
        password_hash=password_hash,
    )

async def login_user(
        *,
        username: str | None = None,
        email: str | None = None,
        password: str,
) -> LoginResult:
    if (username is None) == (email is None):
        raise InvalidCredentialsError("Either username or email must be provided.")

    credentials = await get_login_credentials(username=username, email=email)
    stored_hash = credentials.password_hash if credentials else None
    password_matches = await to_thread(
        password_hasher.verify,
        password,
        stored_hash or dummy_password_hash)
    if credentials is None or stored_hash is None or not password_matches:
        raise InvalidCredentialsError("Invalid credentials.")

    return await open_session(credentials.user_id, credentials.user.role)


async def login_with_google(code: str, verifier: str) -> LoginResult:
    identity = await exchange_code(code, verifier)
    user = await get_google_user(identity.sub)
    if user is None:
        # An existing password account with this email is not linked automatically:
        # registration never verified that its owner controls the address.
        user = await create_google_user(
            username=f"{identity.email.partition('@')[0][:37]}-{token_hex(6)}",
            email=identity.email,
            google_sub=identity.sub,
        )
    return await open_session(user.id, user.role)


async def open_session(user_id: UUID, role: UserRole) -> LoginResult:
    session_id = uuid4()
    refresh_token = f"{session_id}.{token_urlsafe(32)}"
    refresh_expires_at = datetime.now(UTC) + settings.refresh_token_ttl
    access_token, access_expires_at = issue_access_token(
        user_id=user_id,
        session_id=session_id,
        role=role,
        refresh_expires_at=refresh_expires_at,
    )

    await create_auth_session(
        session_id=session_id,
        user_id=user_id,
        token_hash=hash_refresh_token(refresh_token),
        expires_at=refresh_expires_at,
    )
    return LoginResult(user_id, access_expires_at, refresh_expires_at, access_token, refresh_token)


def hash_refresh_token(token: str) -> str:
    return sha256(token.encode()).hexdigest()


async def refresh_login(refresh_token: str) -> LoginResult:
    session_part, separator, secret_part = refresh_token.partition(".")
    if not separator or len(secret_part) != 43:
        raise InvalidCredentialsError("Invalid refresh token.")

    try:
        session_id = UUID(session_part)
    except ValueError as exc:
        raise InvalidCredentialsError("Invalid refresh token.") from exc

    replacement = f"{session_id}.{token_urlsafe(32)}"
    auth_session = await rotate_refresh_token(
        session_id=session_id,
        old_hash=hash_refresh_token(refresh_token),
        new_hash=hash_refresh_token(replacement),
    )
    if auth_session is None:
        raise InvalidCredentialsError("Invalid refresh token.")

    access_token, access_expires_at = issue_access_token(
        user_id=auth_session.user_id,
        session_id=auth_session.session_id,
        role=auth_session.user.role,
        refresh_expires_at=auth_session.expires_at,
    )
    return LoginResult(
        user_id=auth_session.user_id,
        access_expires_at=access_expires_at,
        refresh_expires_at=auth_session.expires_at,
        access_token=access_token,
        refresh_token=replacement,
    )

def password_minimum_requirement_validation(password: str) -> None:
    """
    Validate the password against minimum requirements.
    Returns None if the password meets the requirements, raises InvalidPasswordError otherwise.
    """
    # Minimum length requirement
    if len(password) < 8:
        raise InvalidPasswordError("Password must be at least 8 characters long.")

    # At least one uppercase letter
    if not any(char.isupper() for char in password):
        raise InvalidPasswordError("Password must contain at least one uppercase letter.")

    # At least one lowercase letter
    if not any(char.islower() for char in password):
        raise InvalidPasswordError("Password must contain at least one lowercase letter.")

    # At least one digit
    if not any(char.isdigit() for char in password):
        raise InvalidPasswordError("Password must contain at least one digit.")

    # At least one special character (you can customize the set of special characters)
    special_characters = "!@#$%^&*()-_=+[]{}|;:'\",.<>?/`~"
    if not any(char in special_characters for char in password):
        raise InvalidPasswordError("Password must contain at least one special character.")

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

import jwt
from jwt.exceptions import InvalidTokenError

from src.config import settings
from src.service.user.models import UserRole

ALGORITHM = "HS256"
ISSUER = "mockmicai"
AUDIENCE = "mockmicai-api"


@dataclass(frozen=True)
class AuthenticatedUser:
    id: UUID
    role: UserRole
    session_id: UUID | None = None


def signing_key() -> str:
    key = settings.jwt_secret
    if key is None or len(key.encode()) < 32:
        raise RuntimeError("JWT_SECRET must be set to at least 32 bytes.")
    return key


def issue_access_token(
    *,
    user_id: UUID,
    session_id: UUID,
    role: UserRole,
    refresh_expires_at: datetime,
) -> tuple[str, datetime]:
    now = datetime.now(UTC)
    expires_at = min(now + settings.access_token_ttl, refresh_expires_at)
    token = jwt.encode(
        {
            "sub": str(user_id),
            "session_id": str(session_id),
            "role": role.value,
            "iat": now,
            "exp": expires_at,
            "iss": ISSUER,
            "aud": AUDIENCE,
        },
        signing_key(),
        algorithm=ALGORITHM,
    )
    return token, expires_at


def read_access_token(token: str) -> AuthenticatedUser | UUID:
    claims = jwt.decode(
        token,
        signing_key(),
        algorithms=[ALGORITHM],
        issuer=ISSUER,
        audience=AUDIENCE,
        options={"require": ["sub", "iat", "exp", "iss", "aud"], "strict_aud": True},
    )
    user_id = UUID(claims["sub"])
    if "session_id" not in claims and "role" not in claims:
        # Tokens issued before role claims still use the account lookup until expiry.
        return user_id

    session_id = claims.get("session_id")
    if not isinstance(session_id, str):
        raise InvalidTokenError("Invalid session ID.")

    return AuthenticatedUser(
        id=user_id,
        role=UserRole(claims.get("role")),
        session_id=UUID(session_id),
    )

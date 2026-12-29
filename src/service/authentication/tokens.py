from datetime import UTC, datetime
from uuid import UUID

import jwt

from src.config import settings

ALGORITHM = "HS256"
ISSUER = "mockmicai"
AUDIENCE = "mockmicai-api"


def signing_key() -> str:
    key = settings.jwt_secret
    if key is None or len(key.encode()) < 32:
        raise RuntimeError("JWT_SECRET must be set to at least 32 bytes.")
    return key


def issue_access_token(
    user_id: UUID, refresh_expires_at: datetime
) -> tuple[str, datetime]:
    now = datetime.now(UTC)
    expires_at = min(now + settings.access_token_ttl, refresh_expires_at)
    token = jwt.encode(
        {
            "sub": str(user_id),
            "iat": now,
            "exp": expires_at,
            "iss": ISSUER,
            "aud": AUDIENCE,
        },
        signing_key(),
        algorithm=ALGORITHM,
    )
    return token, expires_at


def read_access_token(token: str) -> UUID:
    claims = jwt.decode(
        token,
        signing_key(),
        algorithms=[ALGORITHM],
        issuer=ISSUER,
        audience=AUDIENCE,
        options={"require": ["sub", "iat", "exp", "iss", "aud"], "strict_aud": True},
    )
    return UUID(claims["sub"])

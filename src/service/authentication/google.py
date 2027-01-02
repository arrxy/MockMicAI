from base64 import urlsafe_b64encode
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import urlencode

import httpx
import jwt

from src.config import settings
from src.service.authentication.errors import GoogleSignInError

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ["https://accounts.google.com", "accounts.google.com"]


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str


def google_configured() -> bool:
    return all((settings.google_client_id, settings.google_client_secret, settings.google_redirect_uri))


def authorization_url(state: str, verifier: str) -> str:
    challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return f"{AUTHORIZE_URL}?" + urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": settings.google_redirect_uri,
            "response_type": "code",
            "scope": "openid email",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )


async def exchange_code(code: str, verifier: str) -> GoogleIdentity:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                TOKEN_URL,
                data={
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "redirect_uri": settings.google_redirect_uri,
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": verifier,
                },
            )
        response.raise_for_status()
        return read_id_token(response.json()["id_token"])
    except (httpx.HTTPError, jwt.InvalidTokenError, KeyError, ValueError) as exc:
        raise GoogleSignInError("Google sign-in failed.") from exc


def read_id_token(token: str) -> GoogleIdentity:
    # Google's OIDC guide allows skipping the signature check only because this token
    # comes straight from Google over TLS. Never pass a browser-supplied token here.
    claims = jwt.decode(
        token,
        issuer=ISSUERS,
        audience=settings.google_client_id,
        options={
            "verify_signature": False,
            "verify_exp": True,
            "verify_iss": True,
            "verify_aud": True,
            "require": ["sub", "iss", "aud", "exp"],
        },
    )
    email = claims.get("email")
    if not email or len(email) > 100 or claims.get("email_verified") not in (True, "true"):
        raise GoogleSignInError("A verified Google email is required.")
    return GoogleIdentity(sub=claims["sub"], email=email)

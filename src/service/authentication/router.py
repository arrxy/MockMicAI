from secrets import compare_digest, token_urlsafe
from uuid import UUID

from fastapi import APIRouter, Cookie, Header, HTTPException, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field, SecretStr

from src.config import settings
from src.service.authentication.authorization import CurrentUser
from src.service.authentication.errors import (
    DuplicateAccountError,
    GoogleSignInError,
    InvalidPasswordError,
    InvalidCredentialsError,
)
from src.service.authentication.google import authorization_url, google_configured
from src.service.authentication.middleware import role_checked_route
from src.service.authentication.service import (
    LoginResult,
    login_user,
    login_with_google,
    refresh_login,
    register_user,
)
from src.service.user.models import UserRole

router = APIRouter(prefix="/auth", tags=["authentication"])
signed_in_router = APIRouter(route_class=role_checked_route(UserRole.USER, UserRole.ADMIN))


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    email: EmailStr = Field(max_length=100)
    password: SecretStr


class RegisterResponse(BaseModel):
    user_id: UUID
    username: str
    email: EmailStr

class LoginRequest(BaseModel):
    username: str | None = Field(default=None, min_length=3, max_length=50)
    email: EmailStr | None = Field(default=None, max_length=100)
    password: SecretStr

class LoginResponse(BaseModel):
    user_id: UUID


class MeResponse(LoginResponse):
    role: UserRole


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(request: RegisterRequest) -> RegisterResponse:
    try:
        user = await register_user(
            username=request.username,
            email=request.email,
            password=request.password.get_secret_value(),
        )
    except InvalidPasswordError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except DuplicateAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account already uses that username or email.",
        ) from exc

    return RegisterResponse(
        user_id=user.id,
        username=user.username,
        email=user.email,
    )

@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
)
async def login(request: LoginRequest, response: Response) -> LoginResponse:
    try:
        result = await login_user(
            username=request.username,
            email=request.email,
            password=request.password.get_secret_value(),
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid login credentials.",
        ) from exc
    set_auth_cookies(response, result)
    return LoginResponse(user_id=result.user_id)


@router.post("/refresh", response_model=LoginResponse)
async def refresh(
    response: Response,
    refresh_token: str | None = Cookie(default=None),
    x_csrf_protection: str | None = Header(default=None),
) -> LoginResponse:
    if x_csrf_protection != "1":
        raise HTTPException(status_code=403, detail="Missing CSRF header.")
    if refresh_token is None:
        raise HTTPException(status_code=401, detail="Invalid refresh token.")

    try:
        result = await refresh_login(refresh_token)
    except InvalidCredentialsError as exc:
        raise HTTPException(status_code=401, detail="Invalid refresh token.") from exc

    set_auth_cookies(response, result)
    return LoginResponse(user_id=result.user_id)


@router.get("/google/login", status_code=status.HTTP_303_SEE_OTHER)
async def google_login() -> RedirectResponse:
    if not google_configured():
        raise HTTPException(status_code=503, detail="Google sign-in is not configured.")
    state, verifier = token_urlsafe(32), token_urlsafe(32)
    response = RedirectResponse(authorization_url(state, verifier), status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        key="google_oauth",
        value=f"{state}.{verifier}",
        max_age=600,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/auth/google",
    )
    return response


@router.get("/google/callback", status_code=status.HTTP_303_SEE_OTHER)
async def google_callback(
    code: str | None = None,
    state: str = "",
    google_oauth: str = Cookie(default=""),
) -> RedirectResponse:
    expected_state, _, verifier = google_oauth.partition(".")
    if not expected_state or not compare_digest(state.encode(), expected_state.encode()):
        raise HTTPException(status_code=400, detail="Invalid or expired Google sign-in state.")
    if code is None:
        raise HTTPException(status_code=401, detail="Google sign-in was cancelled.")
    try:
        result = await login_with_google(code, verifier)
    except GoogleSignInError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except DuplicateAccountError as exc:
        raise HTTPException(
            status_code=409, detail="That email already has a password account. Sign in with the password."
        ) from exc

    response = RedirectResponse(settings.frontend_origin or "/docs", status_code=303)
    set_auth_cookies(response, result)
    response.delete_cookie("google_oauth", path="/auth/google")
    return response


@signed_in_router.get("/me", response_model=MeResponse)
async def me(user: CurrentUser) -> MeResponse:
    return MeResponse(user_id=user.id, role=user.role)


router.include_router(signed_in_router)


def set_auth_cookies(response: Response, result: LoginResult) -> None:
    secure = settings.secure_cookies
    response.headers["Cache-Control"] = "no-store"

    response.set_cookie(
        key="access_token",
        value=result.access_token,
        expires=result.access_expires_at,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key="refresh_token",
        value=result.refresh_token,
        expires=result.refresh_expires_at,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/auth/refresh",
    )

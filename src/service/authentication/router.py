from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Cookie, Header, HTTPException, Response, status
from fastapi.params import Depends
from jwt.exceptions import InvalidTokenError
from pydantic import BaseModel, EmailStr, Field, SecretStr

from src.config import settings
from src.service.authentication.errors import (
    DuplicateAccountError,
    InvalidPasswordError,
    InvalidCredentialsError,
)
from src.service.authentication.service import (
    LoginResult,
    login_user,
    refresh_login,
    register_user,
)
from src.service.authentication.middleware import (
    require_user_id
)

router = APIRouter(prefix="/auth", tags=["authentication"])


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


@router.get("/me", response_model=LoginResponse)
async def me(
        user_id: Annotated[UUID, Depends(require_user_id)],
) -> LoginResponse:
    return LoginResponse(user_id=user_id)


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

from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, EmailStr, Field, SecretStr

from src.service.authentication.errors import (
    DuplicateAccountError,
    InvalidPasswordError,
)
from src.service.authentication.service import register_user

router = APIRouter(prefix="/auth", tags=["authentication"])


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    email: EmailStr = Field(max_length=100)
    password: SecretStr


class RegisterResponse(BaseModel):
    user_id: UUID
    username: str
    email: EmailStr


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
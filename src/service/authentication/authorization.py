from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status

from src.service.authentication.tokens import AuthenticatedUser
from src.service.user.models import UserRole
from src.service.user.repository import get_user_by_id


def require_user_id(request: Request) -> UUID:
    user_id = getattr(request.state, "user_id", None)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
        )
    return user_id


async def get_current_user(request: Request) -> AuthenticatedUser:
    current_user = getattr(request.state, "current_user", None)
    if current_user is not None:
        return current_user

    user = await get_user_by_id(require_user_id(request))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account no longer exists.",
        )
    current_user = AuthenticatedUser(id=user.id, role=user.role)
    request.state.current_user = current_user
    return current_user


CurrentUser = Annotated[AuthenticatedUser, Depends(get_current_user)]


def require_roles(*allowed_roles: UserRole) -> Callable[[AuthenticatedUser], AuthenticatedUser]:
    def check_role(user: CurrentUser) -> AuthenticatedUser:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions.",
            )
        return user

    return check_role

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request
from fastapi.routing import APIRoute
from jwt.exceptions import InvalidTokenError
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from src.service.authentication.authorization import get_current_user, require_roles
from src.service.authentication.authorization import require_user_id as require_user_id
from src.service.authentication.tokens import AuthenticatedUser, read_access_token
from src.service.user.models import UserRole


async def resolve_request_user(
        request: Request, call_next: RequestResponseEndpoint
) -> Response:
    request.state.user_id = None
    request.state.current_user = None
    token = request.cookies.get("access_token")

    if token:
        try:
            identity = read_access_token(token)
            if isinstance(identity, AuthenticatedUser):
                request.state.current_user = identity
                request.state.user_id = identity.id
            else:
                request.state.user_id = identity
        except (InvalidTokenError, ValueError):
            pass  # Protected routes will reject this request.

    return await call_next(request)


def role_checked_route(role: UserRole, *other_roles: UserRole) -> type[APIRoute]:
    check_role = require_roles(role, *other_roles)

    class RoleCheckedRoute(APIRoute):
        def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
            handle_request = super().get_route_handler()

            async def authorize_request(request: Request) -> Response:
                check_role(await get_current_user(request))
                return await handle_request(request)

            return authorize_request

    return RoleCheckedRoute

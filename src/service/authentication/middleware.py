from uuid import UUID

from fastapi import HTTPException, Request
from jwt.exceptions import InvalidTokenError
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from src.service.authentication.tokens import read_access_token


async def resolve_request_user(
        request: Request, call_next: RequestResponseEndpoint
) -> Response:
    request.state.user_id = None
    token = request.cookies.get("access_token")

    if token:
        try:
            request.state.user_id = read_access_token(token)
        except (InvalidTokenError, ValueError):
            pass  # Protected routes will reject this request.

    return await call_next(request)


def require_user_id(request: Request) -> UUID:
    user_id = request.state.user_id
    if user_id is None:
        raise HTTPException(status_code=401, detail="Invalid or expired access token.")
    return user_id
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.config import settings
from src.lifespan import lifespan
from src.service.authentication.middleware import resolve_request_user
from src.service.authentication.router import router as auth_router

def create_app() -> FastAPI:
    app = FastAPI(title="MockMicAI API", lifespan=lifespan)
    app.middleware("http")(resolve_request_user)
    frontend_origin = settings.frontend_origin
    if frontend_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[frontend_origin],
            allow_credentials=True,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "X-CSRF-Protection"],
        )
    app.include_router(auth_router)
    return app
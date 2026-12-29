from fastapi import FastAPI

from src.lifespan import lifespan
from src.service.authentication.router import router as auth_router

def create_app() -> FastAPI:
    app = FastAPI(title="MockMicAI API", lifespan=lifespan)
    app.include_router(auth_router)
    return app
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from src.config import settings
from src.db.connection import engine
from src.service.question.search import load_reranker

logger = logging.getLogger("uvicorn.error")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

        logger.info("PostgreSQL connection verified")
        if settings.openai_api_key and settings.rerank_enabled:
            # Search uses the fused order until the model is ready.
            _app.state.reranker_load = asyncio.create_task(asyncio.to_thread(load_reranker))
        yield
    finally:
        await engine.dispose()
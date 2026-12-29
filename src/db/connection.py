import os

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from dotenvy import load_env, read_file
load_env(read_file(".env"))

load_env(read_file(".env"))

database_url = URL.create(
    drivername="postgresql+asyncpg",
    username=os.environ["PGUSER"],
    password=os.getenv("PGPASSWORD"),
    host=os.environ["PGHOST"],
    port=int(os.environ["PGPORT"]),
    database=os.environ["PGDATABASE"],
)

engine = create_async_engine(database_url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
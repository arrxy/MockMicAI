import os
from collections import ChainMap
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from dotenvy import read_file

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


@dataclass(frozen=True)
class Settings:
    pg_host: str
    pg_port: int
    pg_database: str
    pg_user: str
    pg_password: str | None = field(repr=False)
    jwt_secret: str | None = field(repr=False)
    environment: str | None
    frontend_origin: str | None
    access_token_ttl: timedelta
    refresh_token_ttl: timedelta
    openai_api_key: str | None = field(repr=False)
    rerank_enabled: bool
    google_client_id: str | None
    google_client_secret: str | None = field(repr=False)
    google_redirect_uri: str | None

    @property
    def secure_cookies(self) -> bool:
        return self.environment != "development"


def positive_int(value: str, name: str) -> int:
    message = f"{name} must be a positive integer."
    try:
        number = int(value)
    except ValueError as exc:
        raise ValueError(message) from exc
    if number <= 0:
        raise ValueError(message)
    return number


def boolean(value: str, name: str) -> bool:
    if value.lower() not in ("true", "false"):
        raise ValueError(f"{name} must be true or false.")
    return value.lower() == "true"


def load_settings() -> Settings:
    file_values = read_file(str(ENV_FILE)) if ENV_FILE.is_file() else {}
    values = ChainMap(os.environ, file_values)
    return Settings(
        pg_host=values["PGHOST"],
        pg_port=int(values["PGPORT"]),
        pg_database=values["PGDATABASE"],
        pg_user=values["PGUSER"],
        pg_password=values.get("PGPASSWORD"),
        jwt_secret=values.get("JWT_SECRET"),
        environment=values.get("ENVIRONMENT"),
        frontend_origin=values.get("FRONTEND_ORIGIN"),
        access_token_ttl=timedelta(
            minutes=positive_int(
                values.get("ACCESS_TOKEN_TTL_MINUTES", "5"), "ACCESS_TOKEN_TTL_MINUTES"
            )
        ),
        refresh_token_ttl=timedelta(
            days=positive_int(
                values.get("REFRESH_TOKEN_TTL_DAYS", "7"), "REFRESH_TOKEN_TTL_DAYS"
            )
        ),
        openai_api_key=values.get("OPENAI_API_KEY") or None,
        rerank_enabled=boolean(values.get("RERANK_ENABLED", "true"), "RERANK_ENABLED"),
        google_client_id=values.get("GOOGLE_CLIENT_ID") or None,
        google_client_secret=values.get("GOOGLE_CLIENT_SECRET") or None,
        google_redirect_uri=values.get("GOOGLE_REDIRECT_URI") or None,
    )


settings = load_settings()

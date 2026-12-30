"""Environment configuration shared by the application and deployment scripts."""
from dataclasses import dataclass
import ipaddress
import os
import re
from urllib.parse import urlsplit

DEFAULTS: dict[str, str] = {
    "SERVER_ADDRESS": "127.0.0.1", "SERVER_PORT": "8080", "AGENTIC_API_KEY": "",
    "DB_URL": "jdbc:postgresql://192.168.6.162:30433/agentic", "DB_USERNAME": "postgres",
    "DB_PASSWORD": "123456", "DB_POOL_SIZE": "10", "DB_MIGRATE": "true",
    "EMBEDDING_BASE_URL": "https://api.openai.com/v1", "EMBEDDING_PROFILE_BASE_URL": "",
    "EMBEDDING_API_KEY": "", "EMBEDDING_MODEL": "text-embedding-3-small", "EMBEDDING_DIMENSIONS": "1536",
    "EMBEDDING_BATCH_SIZE": "32", "EMBEDDING_TIMEOUT_SECONDS": "60", "EMBEDDING_SEND_DIMENSIONS": "true",
    "CHUNK_SIZE": "1600", "CHUNK_OVERLAP": "200",
    "PROFILE_BASE_URL": "", "PROFILE_API_KEY": "", "PROFILE_MODEL": "",
    "PROFILE_TIMEOUT_SECONDS": "180", "PROFILE_POLL_SECONDS": "10",
}


def http_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return url.scheme in ("http", "https") and bool(url.hostname)
    except ValueError:
        return False


@dataclass(frozen=True, repr=False)
class AppConfig:
    host: str
    port: int
    api_key: str
    db_url: str
    db_username: str
    db_password: str
    pool_size: int
    migrate: bool
    embedding_url: str
    profile_url: str
    embedding_key: str
    model: str
    dimensions: int
    batch_size: int
    timeout: int
    send_dimensions: bool
    chunk_size: int
    chunk_overlap: int

    profile_base_url: str = ""
    profile_key: str = ""
    profile_model: str = ""
    profile_timeout: int = 180
    profile_poll: int = 10

    @classmethod
    def load(cls, env: dict[str, str] | None = None) -> "AppConfig":
        env = dict(os.environ if env is None else env)
        values = DEFAULTS | env

        def integer(key: str, minimum: int, maximum: int) -> int:
            try:
                value = int(values[key])
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be an integer") from None
            if not minimum <= value <= maximum:
                raise ValueError(f"{key} must be {minimum}..{maximum}")
            return value

        def boolean(key: str) -> bool:
            value = values[key].lower()
            if value not in ("true", "false"):
                raise ValueError(f"{key} must be true or false")
            return value == "true"

        host = values["SERVER_ADDRESS"]
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?", host):
                raise ValueError("Invalid SERVER_ADDRESS") from None
        if not values["DB_URL"].startswith(("jdbc:postgresql://", "postgresql://", "postgres://")):
            raise ValueError("DB_URL must be a PostgreSQL URL")
        if (not http_url(values["EMBEDDING_BASE_URL"]) or
                (values["EMBEDDING_PROFILE_BASE_URL"] and not http_url(values["EMBEDDING_PROFILE_BASE_URL"])) or
                not 1 <= len(values["EMBEDDING_MODEL"]) <= 256):
            raise ValueError("Invalid embedding configuration: HTTP(S) URL and model required")
        if bool(values["PROFILE_BASE_URL"]) != bool(values["PROFILE_MODEL"]) or (
                values["PROFILE_BASE_URL"] and not http_url(values["PROFILE_BASE_URL"])):
            raise ValueError("PROFILE_BASE_URL and PROFILE_MODEL must be configured together")
        size = integer("CHUNK_SIZE", 128, 8000)
        overlap = integer("CHUNK_OVERLAP", 0, size - 1)
        return cls(
            host, integer("SERVER_PORT", 1, 65535),
            env.get("AGENTIC_API_KEY", env.get("SELFAWARE_API_KEY", env.get("TUAI_API_KEY", ""))),
            values["DB_URL"].removeprefix("jdbc:"), values["DB_USERNAME"], values["DB_PASSWORD"],
            integer("DB_POOL_SIZE", 1, 100), boolean("DB_MIGRATE"), values["EMBEDDING_BASE_URL"],
            values["EMBEDDING_PROFILE_BASE_URL"], values["EMBEDDING_API_KEY"], values["EMBEDDING_MODEL"],
            integer("EMBEDDING_DIMENSIONS", 1, 2000), integer("EMBEDDING_BATCH_SIZE", 1, 128),
            integer("EMBEDDING_TIMEOUT_SECONDS", 1, 2147483647), boolean("EMBEDDING_SEND_DIMENSIONS"), size, overlap,
            values["PROFILE_BASE_URL"], values["PROFILE_API_KEY"], values["PROFILE_MODEL"],
            integer("PROFILE_TIMEOUT_SECONDS", 5, 1800), integer("PROFILE_POLL_SECONDS", 1, 300),
        )

import uvicorn
from .config import AppConfig


def main() -> None:
    config = AppConfig.load()
    uvicorn.run("agentic.app:create_app", factory=True, host=config.host, port=config.port,
                timeout_graceful_shutdown=30, server_header=False)


if __name__ == "__main__":
    main()

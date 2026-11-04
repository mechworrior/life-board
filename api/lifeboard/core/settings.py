"""Environment-driven settings."""

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def _data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR", "./data")).resolve()


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=_data_dir)
    public_url: str = field(
        default_factory=lambda: os.environ.get("PUBLIC_URL", "https://localhost")
    )
    # TODO(M2): refuse to start when SESSION_SECRET or MCP_TOKEN is unset.
    session_secret: str = field(default_factory=lambda: os.environ.get("SESSION_SECRET", ""))
    mcp_token: str = field(default_factory=lambda: os.environ.get("MCP_TOKEN", ""))
    github_token: str = field(default_factory=lambda: os.environ.get("GITHUB_TOKEN", ""))
    backup_s3_endpoint: str = field(
        default_factory=lambda: os.environ.get("BACKUP_S3_ENDPOINT", "")
    )
    backup_s3_bucket: str = field(default_factory=lambda: os.environ.get("BACKUP_S3_BUCKET", ""))
    log_level: str = field(
        default_factory=lambda: os.environ.get("LOG_LEVEL", "").strip() or "INFO"
    )

    def __post_init__(self) -> None:
        if self.log_level.upper() not in LOG_LEVELS:
            raise ValueError(
                f"LOG_LEVEL={self.log_level!r} is not a log level; use one of "
                + ", ".join(LOG_LEVELS)
            )

    @property
    def database_url(self) -> str:
        return f"sqlite:///{(self.data_dir / 'lifeboard.db').as_posix()}"


@lru_cache
def get_settings() -> Settings:
    return Settings()

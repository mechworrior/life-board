"""Environment-driven settings."""

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

MIN_SECRET_LENGTH = 32
MIN_DISTINCT_CHARS = 16
_GENERATE = 'python -c "import secrets; print(secrets.token_urlsafe(32))"'


class ConfigError(RuntimeError):
    """Raised at startup when required configuration is missing or unsafe."""


def _data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR", "./data")).resolve()


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=_data_dir)
    public_url: str = field(
        default_factory=lambda: os.environ.get("PUBLIC_URL", "https://localhost")
    )
    session_secret: str = field(default_factory=lambda: os.environ.get("SESSION_SECRET", ""))
    mcp_token: str = field(default_factory=lambda: os.environ.get("MCP_TOKEN", ""))
    github_token: str = field(default_factory=lambda: os.environ.get("GITHUB_TOKEN", ""))
    backup_s3_endpoint: str = field(
        default_factory=lambda: os.environ.get("BACKUP_S3_ENDPOINT", "")
    )
    backup_s3_bucket: str = field(default_factory=lambda: os.environ.get("BACKUP_S3_BUCKET", ""))

    def __post_init__(self) -> None:
        # Stray whitespace from .env files must not count toward, or differ between, secrets.
        object.__setattr__(self, "session_secret", self.session_secret.strip())
        object.__setattr__(self, "mcp_token", self.mcp_token.strip())

    @property
    def database_url(self) -> str:
        return f"sqlite:///{(self.data_dir / 'lifeboard.db').as_posix()}"

    @property
    def rp_id(self) -> str:
        return urlsplit(self.public_url).hostname or ""

    @property
    def origin(self) -> str:
        url = urlsplit(self.public_url)
        return f"{url.scheme}://{url.netloc.rsplit('@', 1)[-1]}"


def require_secrets(settings: Settings) -> None:
    """Refuse to start without strong, distinct SESSION_SECRET and MCP_TOKEN."""
    for name, value in (
        ("SESSION_SECRET", settings.session_secret),
        ("MCP_TOKEN", settings.mcp_token),
    ):
        value = value.strip()
        if len(value) < MIN_SECRET_LENGTH or len(set(value)) < MIN_DISTINCT_CHARS:
            raise ConfigError(
                f"{name} must be set to at least {MIN_SECRET_LENGTH} characters with at least "
                f"{MIN_DISTINCT_CHARS} distinct ones. Generate one with: {_GENERATE}"
            )
        # Anything else (e.g. unicode) could never be sent back in an HTTP header.
        if not all("!" <= c <= "~" for c in value):
            raise ConfigError(f"{name} must be printable ASCII without spaces.")
    secret, token = settings.session_secret.strip().lower(), settings.mcp_token.strip().lower()
    if secret == token:
        raise ConfigError("SESSION_SECRET and MCP_TOKEN must differ.")
    if secret in token or token in secret:
        raise ConfigError("Neither SESSION_SECRET nor MCP_TOKEN may contain the other.")


@lru_cache
def get_settings() -> Settings:
    return Settings()

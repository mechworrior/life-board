"""Environment-driven settings."""

import os
from dataclasses import dataclass, field
from functools import lru_cache
from os.path import commonprefix
from pathlib import Path
from urllib.parse import urlsplit

MIN_SECRET_LENGTH = 32
MIN_DISTINCT_CHARS = 16
_GENERATE = 'python -c "import secrets; print(secrets.token_urlsafe(32))"'


class ConfigError(RuntimeError):
    """Raised at startup when required configuration is missing or unsafe."""


_DEFAULT_PORTS = {"https": 443, "http": 80}
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _parse_public_url(public_url: str) -> tuple[str, str, int | None]:
    """(scheme, IDNA host, non-default port) of PUBLIC_URL; userinfo, path, query and fragment
    are ignored. Browsers send the origin in exactly this form, and WebAuthn compares it exactly.
    """
    url = urlsplit(public_url.strip())
    scheme = url.scheme.lower()
    try:
        host = (url.hostname or "").encode("idna").decode("ascii").lower()
        port = url.port
    except (UnicodeError, ValueError) as e:
        raise ConfigError(f"PUBLIC_URL {public_url!r} has an invalid host or port.") from e
    if not ((scheme == "https" and host) or (scheme == "http" and host in _LOOPBACK_HOSTS)):
        raise ConfigError(
            f"PUBLIC_URL {public_url!r} must be https://<host>, or http:// only for localhost, "
            "127.0.0.1 or [::1]."
        )
    return scheme, host, None if port == _DEFAULT_PORTS[scheme] else port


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
        return _parse_public_url(self.public_url)[1]

    @property
    def origin(self) -> str:
        scheme, host, port = _parse_public_url(self.public_url)
        netloc = f"[{host}]" if ":" in host else host
        return f"{scheme}://{netloc}" if port is None else f"{scheme}://{netloc}:{port}"


def require_config(settings: Settings) -> None:
    """Refuse to start with a PUBLIC_URL that passkeys could never match."""
    _parse_public_url(settings.public_url)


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
    shared = max(len(commonprefix([secret, token])), len(commonprefix([secret[::-1], token[::-1]])))
    if shared * 2 > min(len(secret), len(token)):
        raise ConfigError(
            "SESSION_SECRET and MCP_TOKEN are too similar; generate each one separately."
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()

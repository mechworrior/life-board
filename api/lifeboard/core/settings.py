"""Environment-driven settings."""

import ipaddress
import math
import os
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from os.path import commonprefix
from pathlib import Path
from string import hexdigits
from urllib.parse import urlsplit

MIN_SECRET_LENGTH = 32
MAX_SECRET_LENGTH = 1024  # the similarity check in require_secrets is quadratic
MIN_SECRET_BITS = 128
# Distinct characters needed: hex and digits draw from at most 16, larger alphabets from more.
MIN_DISTINCT_CHARS = 8
MIN_DISTINCT_CHARS_WIDE = 16
_MIN_DIGITS = math.ceil(MIN_SECRET_BITS / math.log2(10))  # 39
_GENERATE = 'python -c "import secrets; print(secrets.token_urlsafe(32))" or openssl rand -hex 32'


class ConfigError(RuntimeError):
    """Raised at startup when required configuration is missing or unsafe."""


_DEFAULT_PORTS = {"https": 443, "http": 80}


def redact_url(url: str) -> str:
    """Only scheme://host of the URL, for messages and logs, with everything up to its last '@'
    masked as ***@ (userinfo may itself contain '/', '?' or '#'), else '<PUBLIC_URL>'. Never the
    rest: after a look-alike '@' (%40, U+FF20, U+FE6B) a password can sit in the port or path."""
    # With a look-alike '@' or a non-numeric port, urlsplit may read userinfo as the host.
    if re.search("%40|[\uff20\ufe6b]", url, flags=re.IGNORECASE):
        return "<PUBLIC_URL>"
    masked = re.sub(r"^([^:/?#]*://)?.*@", r"\1***@", url, flags=re.DOTALL)
    try:
        parts = urlsplit(masked)
        host = parts.hostname or ""
        hostport = parts.netloc.rpartition("@")[2]
        port = (
            hostport.rpartition("]")[2].lstrip(":")
            if "]" in hostport
            else hostport.partition(":")[2]
        )
        if not port.isascii() or not port.isdigit() and port:
            return "<PUBLIC_URL>"
    except ValueError:
        return "<PUBLIC_URL>"
    if not parts.scheme or not host or not all(c.isalnum() or c in ".-_:" for c in host):
        return "<PUBLIC_URL>"
    userinfo = "***@" if "@" in parts.netloc else ""
    return f"{parts.scheme}://{userinfo}{f'[{host}]' if ':' in host else host}"


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    # Browsers parse a host whose last label is a number as IPv4 (2130706433, 127.1, 0x7f.0.0.1).
    last = host.removesuffix(".").rpartition(".")[2]
    return last.isdigit() or (last.startswith("0x") and all(c in hexdigits for c in last[2:]))


_HOST_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


def _parse_public_url(public_url: str) -> tuple[str, str, int | None]:
    """(scheme, host, non-default port) of PUBLIC_URL; a path, query, fragment or userinfo is
    refused. Browsers send the origin in exactly this form, and WebAuthn
    compares it exactly. Anything that browsers (WHATWG URL, UTS-46) could parse differently
    from urlsplit and the stdlib IDNA2003 codec is refused.
    """
    raw = public_url.strip()
    shown = redact_url(raw)
    # urlsplit drops tabs and newlines and keeps backslashes; browsers read a backslash as "/".
    if "\\" in raw or any(c.isspace() or c < " " or c == "\x7f" for c in raw):
        raise ConfigError(
            f"PUBLIC_URL {shown!r} must not contain backslashes, whitespace or control characters."
        )
    try:
        url = urlsplit(raw)
        hostname = url.hostname or ""
        port = url.port
        # urlsplit also accepts IPvFuture ([v1.x]), which browsers refuse.
        if "[" in url.netloc:
            ipaddress.IPv6Address(hostname)
    except ValueError:  # its message can echo part of the userinfo
        raise ConfigError(f"PUBLIC_URL {shown!r} has an invalid host or port.") from None
    # Never needed, and urlsplit and browsers can disagree on where it ends.
    if "@" in raw:
        raise ConfigError(f"PUBLIC_URL {shown!r} must not contain '@': userinfo is not allowed.")
    scheme = url.scheme.lower()
    if not hostname.isascii():
        raise ConfigError(
            f"PUBLIC_URL {shown!r} has a non-ASCII host: give it in its punycode (xn--...) form, "
            "e.g. https://xn--bcher-kva.example for bücher.example."
        )
    if "%" in hostname:
        raise ConfigError(f"PUBLIC_URL {shown!r} must not percent-encode the host.")
    try:
        host = hostname.encode("idna").decode("ascii").lower()
    except UnicodeError as e:
        raise ConfigError(f"PUBLIC_URL {shown!r} has an invalid host or port.") from e
    if _is_ip(host):
        raise ConfigError(
            f"PUBLIC_URL {shown!r} must use a domain name; WebAuthn forbids an IP address as the "
            "relying party, loopback included. For local development use localhost, e.g. "
            "http://localhost:8000."
        )
    if host.endswith("."):
        # Browsers keep the dot in the origin, and the rp id would then never match it.
        raise ConfigError(f"PUBLIC_URL {shown!r} must not end its host with a trailing dot.")
    # urlsplit keeps any character in the host (";" for ":", "{", "_"); Caddy refuses them later.
    if not all(_HOST_LABEL.fullmatch(label) for label in host.split(".")):
        raise ConfigError(
            f"PUBLIC_URL {shown!r} has an invalid host: each dot-separated part must be letters, "
            "digits and inner hyphens (1 to 63 characters), and the port follows a ':'."
        )
    if not ((scheme == "https" and host) or (scheme == "http" and host == "localhost")):
        raise ConfigError(
            f"PUBLIC_URL {shown!r} must be https://<host>, or http:// only for localhost."
        )
    # Caddy uses PUBLIC_URL as its site address, where a path (even "/") becomes a path matcher.
    # The parts are named, never shown: `shown` drops them, and a secret could sit in any of them.
    extra = [
        name
        for name, present in (
            ("a path (even a trailing '/')", bool(url.path)),
            ("a query", "?" in raw),
            ("a fragment", "#" in raw),
        )
        if present
    ]
    if extra:
        raise ConfigError(
            f"PUBLIC_URL has {' and '.join(extra)}; it must be just scheme://host[:port] "
            f"(Caddy uses it as the site address). Shown without them: {shown!r}."
        )
    return scheme, host, None if port == _DEFAULT_PORTS[scheme] else port


LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


def _data_dir() -> Path:
    return Path(os.environ.get("DATA_DIR", "./data")).resolve()


# Where the built SPA ships: the Docker build copies web/shell/dist here (gitignored).
PACKAGED_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _static_dir_override() -> Path | None:
    value = os.environ.get("STATIC_DIR", "").strip()
    return Path(value).resolve() if value else None


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=_data_dir)
    public_url: str = field(
        default_factory=lambda: os.environ.get("PUBLIC_URL", "https://localhost")
    )
    session_secret: str = field(default_factory=lambda: os.environ.get("SESSION_SECRET", ""))
    mcp_token: str = field(default_factory=lambda: os.environ.get("MCP_TOKEN", ""))
    # Optional: without it the GitHub plugin says it is not set up. Kept out of repr().
    github_token: str = field(
        default_factory=lambda: os.environ.get("GITHUB_TOKEN", ""), repr=False
    )
    backup_s3_endpoint: str = field(
        default_factory=lambda: os.environ.get("BACKUP_S3_ENDPOINT", "")
    )
    backup_s3_bucket: str = field(default_factory=lambda: os.environ.get("BACKUP_S3_BUCKET", ""))
    log_level: str = field(
        default_factory=lambda: os.environ.get("LOG_LEVEL", "").strip() or "INFO"
    )
    # Test/dev override (the E2E harness builds the SPA into its own temp folder); unset in
    # production. Empty counts as unset.
    static_dir_override: Path | None = field(default_factory=_static_dir_override)

    def __post_init__(self) -> None:
        if self.log_level.upper() not in LOG_LEVELS:
            raise ValueError(
                f"LOG_LEVEL={self.log_level!r} is not a log level; use one of "
                + ", ".join(LOG_LEVELS)
            )
        # Stray whitespace from .env files must not count toward, or differ between, secrets.
        object.__setattr__(self, "session_secret", self.session_secret.strip())
        object.__setattr__(self, "mcp_token", self.mcp_token.strip())
        object.__setattr__(self, "github_token", self.github_token.strip())

    @property
    def static_dir(self) -> Path:
        """The SPA build to serve: STATIC_DIR if set, else the packaged lifeboard/static."""
        return self.static_dir_override or PACKAGED_STATIC_DIR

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


def _real(path: Path) -> str:
    """The resolved real path, case-folded where the file system ignores case (Windows)."""
    return os.path.normcase(os.path.realpath(path))


def require_static_dir(settings: Settings) -> None:
    """Refuse a STATIC_DIR without an index.html. Only an explicit STATIC_DIR is checked: a
    missing packaged folder just means no SPA (development, where Vite serves it).

    Also refuse a served folder that is DATA_DIR or one of its ancestors: the SPA is served
    anonymously, lifeboard.db with it. A folder inside DATA_DIR is fine (the E2E harness uses
    <DATA_DIR>/static): only files under it are served, never the database beside it."""
    override = settings.static_dir_override
    if override is not None and not (override / "index.html").is_file():
        raise ConfigError(
            f"STATIC_DIR={str(override)!r} has no index.html: build the SPA into it, or unset "
            "STATIC_DIR to serve the packaged lifeboard/static."
        )
    static, data = _real(settings.static_dir), _real(settings.data_dir)
    try:
        exposes_data = os.path.commonpath([static, data]) == static
    except ValueError:  # different drives
        exposes_data = False
    if settings.static_dir.is_dir() and exposes_data:
        raise ConfigError(
            f"The SPA folder {str(settings.static_dir)!r} is DATA_DIR or contains it, so "
            "lifeboard.db would be served to anyone: point STATIC_DIR (or DATA_DIR) elsewhere."
        )


def _alphabet_size(value: str) -> int:
    """The size of the character classes a printable ASCII secret draws from."""
    chars = set(value)
    if chars <= set("0123456789"):
        return 10
    if chars <= set("0123456789abcdef") or chars <= set("0123456789ABCDEF"):
        return 16
    if all(c.islower() for c in chars) or all(c.isupper() for c in chars):
        return 26
    if all(c.isalnum() for c in chars):
        return 62
    if all(c.isalnum() or c in "-_" for c in chars):
        return 64
    return 94


def _estimated_bits(value: str) -> float:
    return len(value) * math.log2(_alphabet_size(value))


def _looks_weak(value: str) -> bool:
    """Too few bits for its length and classes (only binds for digits), too few distinct
    characters, or one block repeated (abcdabcd...)."""
    distinct = MIN_DISTINCT_CHARS_WIDE if _alphabet_size(value) > 16 else MIN_DISTINCT_CHARS
    return (
        _estimated_bits(value) < MIN_SECRET_BITS
        or len(set(value)) < distinct
        or any(value[i:] == value[:-i] for i in range(1, len(value) // 2 + 1))
    )


def require_secrets(settings: Settings) -> None:
    """Refuse to start without strong, distinct SESSION_SECRET and MCP_TOKEN."""
    for name, value in (
        ("SESSION_SECRET", settings.session_secret),
        ("MCP_TOKEN", settings.mcp_token),
    ):
        value = value.strip()
        if len(value) < MIN_SECRET_LENGTH:
            raise ConfigError(
                f"{name} must be set to at least {MIN_SECRET_LENGTH} characters. "
                f"Generate one with: {_GENERATE}"
            )
        if len(value) > MAX_SECRET_LENGTH:
            raise ConfigError(f"{name} must be at most {MAX_SECRET_LENGTH} characters.")
        # Anything else (e.g. unicode) could never be sent back in an HTTP header.
        if not all("!" <= c <= "~" for c in value):
            raise ConfigError(f"{name} must be printable ASCII without spaces.")
        if _looks_weak(value):
            raise ConfigError(
                f"{name} looks too weak: it needs {MIN_DISTINCT_CHARS_WIDE} distinct characters "
                f"({MIN_DISTINCT_CHARS} if hex or digits only, and {_MIN_DIGITS} digits if digits "
                f"only) and no repeated block. Generate one with: {_GENERATE}"
            )
    secret, token = settings.session_secret.strip().lower(), settings.mcp_token.strip().lower()
    if secret == token:
        raise ConfigError("SESSION_SECRET and MCP_TOKEN must differ.")
    if secret in token or token in secret:
        raise ConfigError("Neither SESSION_SECRET nor MCP_TOKEN may contain the other.")
    shared = len(commonprefix([secret, token])) + len(commonprefix([secret[::-1], token[::-1]]))
    # Any one shared block counts too (e.g. a rotation). A reversal shares none: not caught.
    block = SequenceMatcher(None, secret, token, autojunk=False).find_longest_match().size
    if max(shared, block) * 2 > min(len(secret), len(token)):
        raise ConfigError(
            "SESSION_SECRET and MCP_TOKEN are too similar; generate each one separately."
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
